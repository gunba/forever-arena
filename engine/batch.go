package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"flag"
	"os"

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
	// A group's builds share the queue of fights; the next group's are built once it is done, which bounds the memory.
	group := 8 * *threads
	for first := 0; first < len(lines); first += group {
		for _, score := range scoreGroup(lines[first:min(first+group, len(lines))], spec, policy, *policyPath != "", *values, *threads) {
			encoded, err := json.Marshal(score)
			if err != nil {
				fail(err.Error())
			}
			output.Write(append(encoded, '\n'))
		}
		if err := output.Flush(); err != nil {
			fail(err.Error())
		}
	}
	if err := file.Close(); err != nil {
		fail(err.Error())
	}
}

func scoreGroup(lines [][]byte, spec BankSpec, policy Policy, check, values bool, threads int) []batchScore {
	scores := make([]batchScore, len(lines))
	inputs := []*proto.RaidSimRequest{}
	owners := []int{} // the build of each run of len(spec.Scenarios) inputs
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
		inputs = append(inputs, scenarioRequests(request, spec)...)
		owners = append(owners, i)
	}
	if len(inputs) == 0 {
		return scores
	}
	results, _ := runScenarios(inputs, threads, nil)
	for n, i := range owners {
		score, fights := &scores[i], 0
		for j, s := range spec.Scenarios {
			result := results[n*len(spec.Scenarios)+j]
			if result == nil || result.Error != nil {
				*score = batchScore{Error: "simulation failed: " + result.GetError().GetMessage()}
				break
			}
			if problems := CastProblems(result, policy); len(problems) > 0 {
				*score = batchScore{Error: "not legal: " + problems[0]}
				break
			}
			sum := 0.0
			dps := result.GetRaidMetrics().GetDps().GetAllValues()
			for _, v := range dps {
				sum += v
			}
			row := batchScenario{Targets: s.Targets, Scale: s.Scale, MeanDPS: sum / float64(len(dps))}
			if values {
				row.Values = dps
			}
			score.Scenarios = append(score.Scenarios, row)
			score.DPS += sum * s.Scale
			fights += len(dps)
		}
		if score.Error == "" {
			score.DPS /= float64(fights)
		}
	}
	return scores
}
