package main

import (
	"bufio"
	"bytes"
	"cmp"
	"encoding/json"
	"flag"
	"math"
	"os"
	"slices"
	"sync"
	"sync/atomic"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// batchScore is one build's score on a batch's bank: what the bank command reports for it, without the casts, the
// rotation's warnings and the unused entries.
type batchScore struct {
	Error     string          `json:"error,omitempty"`
	DPS       float64         `json:"dps"` // mean over the fights, each times its scenario's scale
	Scenarios []batchScenario `json:"scenarios,omitempty"`
}

type batchScenario struct {
	Targets int       `json:"targets"`
	Scale   float64   `json:"scale"`
	MeanDPS float64   `json:"mean_dps"`
	Values  []float64 `json:"dps_values,omitempty"`
}

// runBatch scores many builds on one bank in one process, every build on the same fights. Starting the engine takes as
// long as a few hundred fights, so a search over many small scores runs them here. It reads one RaidSimRequest in JSON
// a line, with or without waits, and writes one batchScore a line in the same order. A build that fails has its error
// in its own line and does not stop the others.
func runBatch(args []string) {
	flags := flag.NewFlagSet("batch", flag.ExitOnError)
	requestsPath := flags.String("requests", "", "file with one RaidSimRequest in JSON a line")
	bankPath := flags.String("bank", "", "BankSpec JSON file; only the dps metric")
	outputPath := flags.String("output", "", "file for one score in JSON a line")
	policyPath := flags.String("policy", "", "gear policy JSON; when set, builds it refuses are not simulated")
	values := flags.Bool("values", false, "write every fight's DPS too, for paired comparisons")
	threads := flags.Int("threads", 20, "concurrent simulations")
	flags.Parse(args)
	if *requestsPath == "" || *bankPath == "" || *outputPath == "" || *threads < 1 || *threads > 64 {
		fail("batch needs --requests, --bank, --output and 1-64 threads")
	}
	spec := BankSpec{}
	if data, err := os.ReadFile(*bankPath); err != nil {
		fail(err.Error())
	} else if err := json.Unmarshal(data, &spec); err != nil {
		fail("bank: " + err.Error())
	}
	if len(spec.Scenarios) == 0 || metricName(spec.Metric) != "dps" {
		fail("batch needs a bank with scenarios and the dps metric")
	}
	policy := Policy{}
	if *policyPath != "" {
		policy = readPolicy(*policyPath)
	}
	data, err := os.ReadFile(*requestsPath)
	if err != nil {
		fail(err.Error())
	}
	lines := bytes.Split(bytes.TrimSpace(data), []byte("\n"))
	file, err := os.Create(*outputPath)
	if err != nil {
		fail(err.Error())
	}
	output := bufio.NewWriter(file)
	for _, score := range scoreBuilds(lines, spec, policy, *policyPath != "", *values, *threads) {
		encoded, err := json.Marshal(score)
		if err != nil {
			fail(err.Error())
		}
		output.Write(append(encoded, '\n'))
	}
	if err := output.Flush(); err != nil {
		fail(err.Error())
	}
	if err := file.Close(); err != nil {
		fail(err.Error())
	}
}

// scoreBuilds scores every line's build. The threads take parts of all builds' scenarios from one queue, the slowest first,
// and make a part's request just before its fights and keep only its DPS, so the memory does not grow with the number of
// builds and scenarios. Each fight has the seed it has in the bank command.
func scoreBuilds(lines [][]byte, spec BankSpec, policy Policy, check, values bool, threads int) []batchScore {
	type part struct {
		build, scenario int
		first, fights   int32
		cost            float64
	}
	scores := make([]batchScore, len(lines))
	requests := make([]*proto.RaidSimRequest, len(lines))
	sound := 0
	for i, line := range lines {
		request, _, err := parseRequest(line)
		if err != nil {
			scores[i].Error = err.Error()
			continue
		}
		if len(request.GetEncounter().GetTargets()) == 0 {
			scores[i].Error = "the request has no target"
			continue
		}
		if check {
			if problems := CheckRequest(request, policy); len(problems) > 0 {
				scores[i].Error = "not legal: " + problems[0]
				continue
			}
		}
		requests[i] = request
		sound++
	}
	total := 0.0
	for _, s := range spec.Scenarios {
		total += s.cost() * float64(s.Fights)
	}
	parts := []part{}
	dps := make([][][]float64, len(lines))
	for i, request := range requests {
		if request == nil {
			continue
		}
		dps[i] = make([][]float64, len(spec.Scenarios))
		for j, s := range spec.Scenarios {
			dps[i][j] = make([]float64, s.Fights)
			count := int32(math.Ceil(s.cost() * float64(s.Fights) / (total * float64(sound)) * float64(threads*partsPerThread)))
			count = min(count, s.Fights)
			for k := range count {
				first, next := s.Fights*k/count, s.Fights*(k+1)/count
				parts = append(parts, part{i, j, first, next - first, s.cost() * float64(next-first)})
			}
		}
	}
	slices.SortStableFunc(parts, func(a, b part) int { return cmp.Compare(b.cost, a.cost) })
	var next atomic.Int64
	var failures sync.Mutex
	var workers sync.WaitGroup
	failed := func(build int) bool {
		failures.Lock()
		defer failures.Unlock()
		return scores[build].Error != ""
	}
	for range min(threads, len(parts)) {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for {
				n := int(next.Add(1)) - 1
				if n >= len(parts) {
					return
				}
				p := parts[n]
				if failed(p.build) {
					continue
				}
				s := spec.Scenarios[p.scenario]
				result := core.RunRaidSim(settleEnemies(scenarioRequest(requests[p.build], s, s.Seed+int64(p.first), p.fights)))
				problem := ""
				if result == nil || result.Error != nil {
					problem = "simulation failed: " + result.GetError().GetMessage()
				} else if problems := CastProblems(result, policy); len(problems) > 0 {
					problem = "not legal: " + problems[0]
				}
				if problem != "" {
					failures.Lock()
					scores[p.build].Error = problem
					failures.Unlock()
					continue
				}
				copy(dps[p.build][p.scenario][p.first:], result.GetRaidMetrics().GetDps().GetAllValues())
			}
		}()
	}
	workers.Wait()
	for i := range scores {
		score, fights := &scores[i], 0
		if score.Error != "" {
			continue
		}
		for j, s := range spec.Scenarios {
			sum := 0.0
			for _, v := range dps[i][j] {
				sum += v
			}
			row := batchScenario{Targets: s.Targets, Scale: s.Scale, MeanDPS: sum / float64(s.Fights)}
			if values {
				row.Values = dps[i][j]
			}
			score.Scenarios = append(score.Scenarios, row)
			score.DPS += sum * s.Scale
			fights += int(s.Fights)
		}
		score.DPS /= float64(fights)
	}
	return scores
}
