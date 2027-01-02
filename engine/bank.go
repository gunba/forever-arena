package main

import (
	"cmp"
	"encoding/json"
	"flag"
	"fmt"
	"hash/fnv"
	"math"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
	goproto "google.golang.org/protobuf/proto"
)

// BankScenario is one part of a fight bank: Fights fights against Targets copies of the request's first
// target, each lasting Duration ± Variation seconds (uniform, drawn per fight by the simulator), on seeds
// Seed, Seed+1, ... Each fight's DPS is multiplied by Scale before it enters the bank's values.
type BankScenario struct {
	Targets   int     `json:"targets"`
	Duration  float64 `json:"duration"`
	Variation float64 `json:"variation"`
	Fights    int32   `json:"fights"`
	Seed      int64   `json:"seed"`
	Scale     float64 `json:"scale"`
	// Target, when set, replaces the encounter's target in this scenario's fights (a Target in protojson): a
	// bank that faces several opponents gives each its own scenarios.
	Target json.RawMessage `json:"target,omitempty"`
	// StartingRage, when set, is the warrior's rage when the fight begins in this scenario's fights.
	StartingRage *float64 `json:"starting_rage,omitempty"`
	// HealingHPS, when set, replaces the first player's healing model's healing per second in this scenario's
	// fights (its other settings stay): a bank whose opponents stand for different groups heals each its own way.
	HealingHPS *float64 `json:"healing_hps,omitempty"`
	// Bare leaves the raid's armor debuffs off every target but the first (bareEnemyID).
	Bare bool `json:"bare,omitempty"`
	// Adds are enemies beside the Targets that come and go (loggedAddID), one list for each place: every stay's start and
	// end as shares of the fight's length, and 1 for an enemy with the raid's debuffs or 0 for one without.
	Adds [][][3]float64 `json:"adds,omitempty"`
	// Name names the scenario's fight in the output, such as the boss whose adds it has.
	Name string `json:"name,omitempty"`
}

// enemies is the most enemies the scenario can have at once.
func (s BankScenario) enemies() int {
	return s.Targets + len(s.Adds)
}

// cost is how long one of the scenario's fights takes to simulate, compared with others: it grows with the fight's length,
// and about half as fast as the number of enemies.
func (s BankScenario) cost() float64 {
	return s.Duration * (2 + float64(s.enemies()))
}

// BankSpec lists the scenarios of a bank. With Ablate, every APL entry is also removed in turn to find the
// entries that never change a fight; ScreenFights is how many fights of each scenario screen an entry
// before the whole bank is run without it.
type BankSpec struct {
	Scenarios    []BankScenario `json:"scenarios"`
	Ablate       bool           `json:"ablate"`
	ScreenFights int32          `json:"screen_fights"`
	// Metric is what a fight scores: "dps" (the default), "tps" (the first player's threat per second over all
	// targets), "tps_min" (its threat per second on the least-threatened target, for a tank holding a pack),
	// "tps_alive" (tps_min in a fight the player survives, 0 in one where its health reaches 0: a tank's death
	// taken as a wipe, under the request's healing model) or
	// "dtps" (damage it takes per second), "exchange" (its damage per second over the damage it takes per
	// second, times 1000, fight by fight: who wins a duel between two players of like health) or "pvp" (its
	// damage per second times the seconds its health lasts at the damage it takes per second, fight by fight:
	// the damage it deals before it would die, which counts health that exchange leaves out) or "clear" (a pull
	// of farmed mobs, farm.go: the damage into their health over the time to clear them and eat back the health
	// lost, 0 for a pull in which the player's health reaches 0; clearValues).
	Metric string `json:"metric"`
	// RestHPS is the health a second the player wins back between pulls (eating), for the clear metric.
	RestHPS float64 `json:"rest_hps"`
	// EatLowPoint makes the clear metric's eating time count the most health a pull ever had missing, not what
	// was missing at its end (clearValues).
	EatLowPoint bool `json:"eat_low_point"`
	// DefenseFloor, when above zero, is the defense skill every gear set the first player can wear must reach
	// (tankSheets); a build below it is refused as not legal.
	DefenseFloor float64 `json:"defense_floor"`
	// EffectiveHealth multiplies each fight's score by the first player's effective health (the least of its
	// gear sets', tankSheets) divided by EffectiveHealthReference, so that a tank's threat and its effective
	// health count alike: one percent more of either raises the score one percent. Without a reference the
	// factor is 1 and the output reports the effective health, for a calibration to take as its reference.
	EffectiveHealth          bool    `json:"effective_health"`
	EffectiveHealthReference float64 `json:"effective_health_reference"`
}

// entryRef locates one APL entry: a pre-pull action, a priority list item, a group's item, or an action
// inside a sequence or strict sequence below one of those (Sub, one index per level).
type entryRef struct {
	Kind  string `json:"kind"` // prepull, priority, group
	Group int    `json:"group"`
	Index int    `json:"index"`
	Sub   []int  `json:"sub"`
}

type unusedEntry struct {
	Ref    entryRef        `json:"ref"`
	Path   string          `json:"path"`
	Hidden bool            `json:"hidden"`
	Action json.RawMessage `json:"action"`
}

func runBank(args []string) {
	flags := flag.NewFlagSet("bank", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file")
	bankPath := flags.String("bank", "", "BankSpec JSON file")
	outputPath := flags.String("output", "", "bank result JSON file")
	resultsDir := flags.String("results", "", "directory for each scenario's full RaidSimResult (optional)")
	policyPath := flags.String("policy", "", "gear policy JSON; when set, the player is checked before simulating")
	threads := flags.Int("threads", 20, "concurrent simulations")
	flags.Parse(args)
	if *requestPath == "" || *bankPath == "" || *outputPath == "" || *threads < 1 || *threads > 64 {
		fail("bank needs --request, --bank, --output and 1-64 threads")
	}
	request, _ := readRequest(*requestPath)
	data, err := os.ReadFile(*bankPath)
	if err != nil {
		fail(err.Error())
	}
	spec := BankSpec{}
	if err := json.Unmarshal(data, &spec); err != nil {
		fail("bank: " + err.Error())
	}
	if len(spec.Scenarios) == 0 || len(request.GetEncounter().GetTargets()) == 0 {
		fail("bank needs scenarios and a request with a target")
	}
	total := int32(0)
	for _, s := range spec.Scenarios {
		if len(s.Target) > 0 {
			if err := protojson.Unmarshal(s.Target, &proto.Target{}); err != nil {
				fail("a scenario's target: " + err.Error())
			}
		}
		if s.Targets < 1 || s.enemies() > 20 || s.Fights < 1 || s.Duration <= 0 || s.Variation < 0 || s.Variation >= s.Duration || s.Scale <= 0 {
			fail(fmt.Sprintf("invalid scenario %+v", s))
		}
		if debuffs := request.GetRaid().GetDebuffs(); s.Bare && (debuffs.GetSunderArmor() && !debuffs.GetExposeArmor() ||
			debuffs.GetArmorShatter() && !debuffs.GetFaerieFire()) {
			fail("bare targets need a raid with Expose Armor and Faerie Fire: its Sunder Armor and Armor Shatter stack up during " +
				"the fight, on the bare targets too")
		}
		if s.StartingRage != nil && (*s.StartingRage < 0 || *s.StartingRage > 100 ||
			warriorClassOptions(request.GetRaid().GetParties()[0].GetPlayers()[0]) == nil) {
			fail("a scenario's starting rage is 0-100 and needs a warrior")
		}
		total += s.Fights
	}
	if total > 100000 {
		fail("a bank holds at most 100000 fights")
	}
	if spec.EatLowPoint && spec.Metric != "clear" {
		fail("eat_low_point weighs a pull's health: it needs the clear metric")
	}
	switch spec.Metric {
	case "", "dps", "tps", "dtps", "exchange", "pvp":
	case "clear":
		if spec.RestHPS <= 0 {
			fail("the clear metric needs rest_hps, the health a second won back between pulls")
		}
	case "tps_min", "tps_alive":
		player := request.GetRaid().GetParties()[0].GetPlayers()[0]
		if player.GetProtectionWarrior() == nil && player.GetProtectionPaladin() == nil {
			fail(fmt.Sprintf("the %s metric needs a protection warrior or paladin, the specs that record threat by target",
				spec.Metric))
		}
		if spec.Metric == "tps_alive" {
			for _, s := range spec.Scenarios {
				if hps := player.GetHealingModel().GetHps(); (s.HealingHPS == nil && hps <= 0) ||
					(s.HealingHPS != nil && *s.HealingHPS <= 0) {
					fail("the tps_alive metric needs healing per second in every scenario, or every long fight ends in death")
				}
			}
		}
	case "levelling":
		fail("the levelling metric needs fights that end on their targets' health, which WoWSims dropped (7b667d65ca)")
	default:
		fail(fmt.Sprintf("unknown metric %q", spec.Metric))
	}
	policy := Policy{}
	if *policyPath != "" {
		policy = readPolicy(*policyPath)
		if problems := CheckRequest(request, policy); len(problems) > 0 {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
			fail(problems[0])
		}
	}
	factor := 1.0
	var sheets []tankSheet
	if spec.DefenseFloor > 0 || spec.EffectiveHealth || spec.Metric == "pvp" || spec.Metric == "clear" {
		var err error
		if sheets, err = tankSheets(request); err != nil {
			fail(err.Error())
		}
		if problems := tankProblems(sheets, spec.DefenseFloor); len(problems) > 0 {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
			fail(problems[0])
		}
		if spec.EffectiveHealth && spec.EffectiveHealthReference > 0 {
			factor = weakestHealth(sheets) / spec.EffectiveHealthReference
		}
		if spec.Metric == "pvp" {
			factor = leastHealth(sheets)
		}
	}
	most := 0
	for _, s := range spec.Scenarios {
		most = max(most, s.enemies())
	}
	started := time.Now()
	scenarioOut := []map[string]any{}
	values := []float64{}
	base := make([][]float64, len(spec.Scenarios))
	warnings := map[string]bool{}
	casts := map[string]*actionCasts{}
	castOrder := []string{}
	inputs := scenarioRequests(request, spec)
	results, partSeeds := runScenarios(inputs, *threads, nil)
	for i, s := range spec.Scenarios {
		input, result, seeds := inputs[i], results[i], partSeeds[i]
		pulls := takeClears(seeds)
		records := takeFights(seeds)
		if result.Error != nil {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": result.Error.Message}})
			fail(result.Error.Message)
		}
		if problems := CastProblems(result, policy); len(problems) > 0 {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
			fail(problems[0])
		}
		if (spec.Metric == "tps_min" || spec.Metric == "tps_alive") && int32(len(records)) != s.Fights {
			fail("a scenario recorded the wrong number of fights")
		}
		fights := scoreValues(result, spec.Metric, records)
		if spec.Metric == "clear" {
			if int32(len(pulls)) != s.Fights {
				fail("a scenario's targets are not farmed mobs, or it recorded the wrong number of pulls")
			}
			fights = clearValues(pulls, spec.RestHPS, spec.EatLowPoint)
		}
		if int32(len(fights)) != s.Fights {
			fail("a scenario returned the wrong number of fights")
		}
		for j := range fights {
			fights[j] *= factor
		}
		base[i] = fingerprint(result)
		sum := 0.0
		for _, v := range fights {
			values = append(values, v*s.Scale)
			sum += v
		}
		row := map[string]any{"opponent": opponentName(s), "metric": metricName(spec.Metric), "targets": s.Targets, "duration": s.Duration, "variation": s.Variation, "fights": s.Fights,
			"seed": s.Seed, "scale": s.Scale, "mean_dps": sum / float64(len(fights)), "dps_values": fights,
			"durations": fightDurations(s)}
		if s.StartingRage != nil {
			row["starting_rage"] = *s.StartingRage
		}
		if s.Bare {
			row["bare"] = true
		}
		if s.Name != "" {
			row["name"] = s.Name
		}
		if spec.Metric == "clear" {
			row["pulls"] = pullSummary(result, pulls, fightDurations(s), leastHealth(sheets))
		}
		if *resultsDir != "" {
			name := fmt.Sprintf("scenario-%02d-targets-%d.json", i+1, s.Targets)
			if s.Bare {
				name = fmt.Sprintf("scenario-%02d-targets-%d-bare-adds.json", i+1, s.Targets)
			}
			encoded, err := protojson.Marshal(result)
			if err != nil {
				fail(err.Error())
			}
			if err := os.MkdirAll(*resultsDir, 0o700); err != nil {
				fail(err.Error())
			}
			if err := os.WriteFile(filepath.Join(*resultsDir, name), encoded, 0o600); err != nil {
				fail(err.Error())
			}
			row["result"] = name
		}
		scenarioOut = append(scenarioOut, row)
		// The rotation's warnings come from the scenarios with the most targets. With fewer targets a rotation
		// written for any number of them meets notes that are not faults: a multidot capped at the targets
		// present, a reference to a third target that is not there.
		if s.enemies() == most {
			encounterData, _ := protojson.Marshal(input)
			for _, w := range rotationWarnings(encounterData) {
				warnings[w] = true
			}
		}
		mergeCasts(result, casts, &castOrder)
	}
	sum := 0.0
	for _, v := range values {
		sum += v
	}
	output := map[string]any{
		"raidMetrics": map[string]any{
			"dps":     map[string]any{"avg": sum / float64(len(values)), "allValues": values},
			"parties": []any{map[string]any{"players": []any{map[string]any{"actions": castList(casts, castOrder)}}}},
		},
		"scenarios":     scenarioOut,
		"rotationStats": map[string]any{"warnings": sortedKeys(warnings)},
	}
	if sheets != nil {
		output["tank"] = map[string]any{"sets": sheets, "effective_health": weakestHealth(sheets), "factor": factor}
	}
	if spec.Ablate {
		unused, stats := ablate(request, spec, base, *threads)
		output["unused"] = unused
		output["ablation"] = stats
	}
	output["seconds"] = time.Since(started).Seconds()
	writeJSON(*outputPath, output)
}

// scenarioRequest is the request with the scenario's encounter and fights [seed, seed+fights).
func scenarioRequest(request *proto.RaidSimRequest, s BankScenario, seed int64, fights int32) *proto.RaidSimRequest {
	input := goproto.Clone(request).(*proto.RaidSimRequest)
	target := input.Encounter.Targets[0]
	if len(s.Target) > 0 {
		// main checks every scenario's target before any runs.
		target = &proto.Target{}
		_ = protojson.Unmarshal(s.Target, target)
	}
	input.Encounter.Targets = make([]*proto.Target, s.Targets)
	for i := range input.Encounter.Targets {
		input.Encounter.Targets[i] = goproto.Clone(target).(*proto.Target)
		if i > 0 && s.Bare {
			input.Encounter.Targets[i].Id = bareEnemyID
		}
	}
	for _, stays := range s.Adds {
		add := goproto.Clone(target).(*proto.Target)
		add.Id, add.TargetInputs = loggedAddID, stayInputs(stays)
		input.Encounter.Targets = append(input.Encounter.Targets, add)
	}
	if s.Bare && input.Raid.GetDebuffs() != nil {
		// Under Expose Armor and Faerie Fire these do nothing to the first target. On the others they would stack up.
		input.Raid.Debuffs.SunderArmor, input.Raid.Debuffs.ArmorShatter = false, false
	}
	input.Encounter.Duration = s.Duration
	input.Encounter.DurationVariation = s.Variation
	if s.StartingRage != nil {
		warriorClassOptions(input.Raid.Parties[0].Players[0]).StartingRage = *s.StartingRage
	}
	if s.HealingHPS != nil {
		player := input.Raid.Parties[0].Players[0]
		if player.HealingModel == nil {
			player.HealingModel = &proto.HealingModel{}
		}
		player.HealingModel.Hps = *s.HealingHPS
	}
	input.SimOptions = &proto.SimOptions{Iterations: fights, RandomSeed: seed, SaveAllValues: true, UseLabeledRands: true}
	return input
}

// opponentName is the name of the scenario's own target, or "" when it fights the encounter's.
func opponentName(s BankScenario) string {
	if len(s.Target) == 0 {
		return ""
	}
	target := &proto.Target{}
	_ = protojson.Unmarshal(s.Target, target)
	return target.GetName()
}

// fightDurations returns each fight's length in seconds as the simulator draws it with labeled random
// numbers: fight i reseeds the "sim duration" stream with the FNV-1a hash of the label and its seed in hex,
// and the stream's first number sets the length (sim.reset).
func fightDurations(s BankScenario) []float64 {
	out := make([]float64, s.Fights)
	base := core.DurationFromSeconds(s.Duration)
	variation := core.DurationFromSeconds(s.Variation)
	for i := range out {
		if variation == 0 {
			out[i] = base.Seconds()
			continue
		}
		h := fnv.New32a()
		h.Write([]byte("sim duration" + strconv.FormatInt(s.Seed+int64(i), 16)))
		r := core.NewSplitMix(uint64(int64(h.Sum32())))
		d := base + time.Duration(r.NextFloat64()*float64(variation*2)) - variation
		out[i] = d.Seconds()
	}
	return out
}

// scenarioRequests is the request of every scenario, each with all its fights.
func scenarioRequests(request *proto.RaidSimRequest, spec BankSpec) []*proto.RaidSimRequest {
	inputs := make([]*proto.RaidSimRequest, len(spec.Scenarios))
	for i, s := range spec.Scenarios {
		inputs[i] = scenarioRequest(request, s, s.Seed, s.Fights)
	}
	return inputs
}

// partsPerThread is how many parts a thread runs on average: enough that the slowest core's last part is a small
// share of the whole, few enough that building a simulation for each part costs little.
const partsPerThread = 6

// runScenarios runs the fights of every input, fight i of each on seed RandomSeed+i, and returns each input's combined
// result and its parts' starting seeds in the order the result lists their fights. The threads take parts of all
// inputs from one queue, the slowest first, so that no core waits for another until the last part. The inputs' seeds
// must not overlap, because the recorded fights are kept by seed.
//
// When done is not nil it sees every part as it ends, from any thread: the input's index, the part's first fight and
// its result. Once it returns false, the parts not yet started are skipped and the results are not usable.
func runScenarios(inputs []*proto.RaidSimRequest, threads int, done func(input int, first int32, result *proto.RaidSimResult) bool) ([]*proto.RaidSimResult, [][]int64) {
	type part struct {
		input, index int
		first        int32
		cost         float64
		request      *proto.RaidSimRequest
	}
	results := make([]*proto.RaidSimResult, len(inputs))
	seeds := make([][]int64, len(inputs))
	cost := func(input *proto.RaidSimRequest) float64 { // as BankScenario.cost
		return float64(input.SimOptions.Iterations) * input.Encounter.Duration * (2 + float64(len(input.Encounter.Targets)))
	}
	total := 0.0
	for _, input := range inputs {
		total += cost(input)
	}
	parts := []part{}
	partResults := make([][]*proto.RaidSimResult, len(inputs))
	for i, input := range inputs {
		count := int32(math.Ceil(cost(input) / total * float64(threads*partsPerThread)))
		split, err := splitRequest(settleEnemies(input), count)
		if err != nil {
			results[i] = &proto.RaidSimResult{Error: &proto.ErrorOutcome{Message: err.Error()}}
			return results, seeds
		}
		partResults[i] = make([]*proto.RaidSimResult, len(split))
		first := int32(0)
		for j, request := range split {
			seeds[i] = append(seeds[i], request.SimOptions.RandomSeed)
			parts = append(parts, part{i, j, first, cost(request), request})
			first += request.SimOptions.Iterations
		}
	}
	slices.SortStableFunc(parts, func(a, b part) int { return cmp.Compare(b.cost, a.cost) })
	var next atomic.Int64
	var stopped atomic.Bool
	var workers sync.WaitGroup
	for range min(threads, len(parts)) {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for {
				n := int(next.Add(1)) - 1
				if n >= len(parts) || stopped.Load() {
					return
				}
				p := parts[n]
				result := core.RunRaidSim(p.request)
				partResults[p.input][p.index] = result
				if done != nil && (result == nil || result.Error != nil || !done(p.input, p.first, result)) {
					stopped.Store(true)
				}
			}
		}()
	}
	workers.Wait()
	if stopped.Load() {
		return results, seeds
	}
	for i := range inputs {
		results[i] = combine(partResults[i])
	}
	return results, seeds
}

// combine is one result for all the fights of the parts, or the first part's error.
func combine(parts []*proto.RaidSimResult) *proto.RaidSimResult {
	for _, result := range parts {
		if result == nil {
			return &proto.RaidSimResult{Error: &proto.ErrorOutcome{Message: "simulation returned no result"}}
		}
		if result.Error != nil {
			return result
		}
	}
	return core.CombineConcurrentSimResults(parts, false)
}

func metricName(metric string) string {
	if metric == "" {
		return "dps"
	}
	return metric
}

// scoreValues is each fight's score under the metric. records holds the fights' records in the result's fight
// order; only tps_min and tps_alive read them.
func scoreValues(result *proto.RaidSimResult, metric string, records []fightRecord) []float64 {
	player := result.GetRaidMetrics().GetParties()[0].GetPlayers()[0]
	switch metric {
	case "tps":
		return player.GetThreat().GetAllValues()
	case "dtps":
		return player.GetDtps().GetAllValues()
	case "exchange", "pvp":
		// pvp's values are multiplied by the player's health afterwards.
		scale := 1000.0
		if metric == "pvp" {
			scale = 1
		}
		dps, dtps := result.GetRaidMetrics().GetDps().GetAllValues(), player.GetDtps().GetAllValues()
		values := make([]float64, len(dps))
		for i := range dps {
			// A fight in which every hit was avoided would divide by zero; one damage a second stands in.
			values[i] = scale * dps[i] / max(dtps[i], 1)
		}
		return values
	case "tps_min", "tps_alive":
		values := make([]float64, len(records))
		for i, record := range records {
			if metric == "tps_min" || !record.Died {
				values[i] = slices.Min(record.Threat)
			}
		}
		return values
	}
	return result.GetRaidMetrics().GetDps().GetAllValues()
}

// fingerprintValues is how many values a fingerprint holds for each fight.
const fingerprintValues = 3

// fingerprint is what must stay the same, fight by fight, for an APL entry to count as unused: the first
// player's damage, threat and damage taken. A tank's defensive cooldowns can change only the damage it takes.
func fingerprint(result *proto.RaidSimResult) []float64 {
	player := result.GetRaidMetrics().GetParties()[0].GetPlayers()[0]
	values := slices.Clone(result.GetRaidMetrics().GetDps().GetAllValues())
	values = append(values, player.GetThreat().GetAllValues()...)
	return append(values, player.GetDtps().GetAllValues()...)
}

// warriorClassOptions is the first player's warrior options, created if missing, or nil for another class.
func warriorClassOptions(player *proto.Player) *proto.WarriorOptions {
	var options **proto.WarriorOptions
	switch {
	case player.GetDpsWarrior() != nil:
		spec := player.GetDpsWarrior()
		if spec.Options == nil {
			spec.Options = &proto.DpsWarrior_Options{}
		}
		options = &spec.Options.ClassOptions
	case player.GetProtectionWarrior() != nil:
		spec := player.GetProtectionWarrior()
		if spec.Options == nil {
			spec.Options = &proto.ProtectionWarrior_Options{}
		}
		options = &spec.Options.ClassOptions
	default:
		return nil
	}
	if *options == nil {
		*options = &proto.WarriorOptions{}
	}
	return *options
}

type actionCasts struct {
	ID    *proto.ActionID
	Casts int64
}

// mergeCasts adds the first player's casts per action across all targets, for the arena's checks of
// forbidden actions.
func mergeCasts(result *proto.RaidSimResult, casts map[string]*actionCasts, order *[]string) {
	parties := result.GetRaidMetrics().GetParties()
	if len(parties) == 0 || len(parties[0].GetPlayers()) == 0 {
		return
	}
	for _, action := range parties[0].GetPlayers()[0].GetActions() {
		key := action.GetId().String()
		entry, ok := casts[key]
		if !ok {
			entry = &actionCasts{ID: action.GetId()}
			casts[key] = entry
			*order = append(*order, key)
		}
		for _, target := range action.GetTargets() {
			entry.Casts += int64(target.GetCasts())
		}
	}
}

func castList(casts map[string]*actionCasts, order []string) []any {
	out := []any{}
	for _, key := range order {
		id, _ := protojson.Marshal(casts[key].ID)
		out = append(out, map[string]any{"id": json.RawMessage(id), "targets": []any{map[string]any{"casts": casts[key].Casts}}})
	}
	return out
}

func sortedKeys(set map[string]bool) []string {
	out := make([]string, 0, len(set))
	for key := range set {
		out = append(out, key)
	}
	sort.Strings(out)
	return out
}

// ablate finds the APL entries whose removal leaves every fight of the bank unchanged. An entry is first
// removed alone and screened on each scenario's first fights; one that changes none of them is run on the
// whole bank together with the entries already found, in list order, so of two entries that stand in
// for each other only one is reported. Hidden entries never run and are always reported.
func ablate(request *proto.RaidSimRequest, spec BankSpec, base [][]float64, threads int) ([]unusedEntry, map[string]any) {
	rotation := request.Raid.Parties[0].Players[0].Rotation
	refs := enumerate(rotation)
	hidden := []entryRef{}
	visible := []entryRef{}
	for _, ref := range refs {
		if refHidden(rotation, ref) {
			hidden = append(hidden, ref)
		} else {
			visible = append(visible, ref)
		}
	}
	screen := spec.ScreenFights
	if screen < 1 {
		screen = 20
	}
	// Screen every visible entry alone, in parallel, each simulation on one thread.
	passed := make([]bool, len(visible))
	jobs := make(chan int)
	var workers sync.WaitGroup
	for w := 0; w < threads; w++ {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for i := range jobs {
				passed[i] = sameFights(withoutEntries(request, []entryRef{visible[i]}), spec, base, screen)
			}
		}()
	}
	for i := range visible {
		jobs <- i
	}
	close(jobs)
	workers.Wait()
	// Hidden entries never run, so removing them first changes nothing.
	removed := append([]entryRef{}, hidden...)
	screened := 0
	for i, ref := range visible {
		// Removing an item removes the sequence steps inside it, so they are not reported again.
		if !passed[i] || within(removed, ref) {
			continue
		}
		screened++
		trial := append(append([]entryRef{}, removed...), ref)
		if sameFightsSplit(withoutEntries(request, trial), spec, base, threads) {
			removed = trial
		}
	}
	out := []unusedEntry{}
	for _, ref := range removed {
		action, _ := protojson.Marshal(refAction(rotation, ref))
		out = append(out, unusedEntry{Ref: ref, Path: refPath(rotation, ref), Hidden: refHidden(rotation, ref), Action: action})
	}
	return out, map[string]any{"entries": len(refs), "hidden": len(hidden), "passed_screen": screened, "unused": len(out)}
}

// within reports whether one of the removed entries holds the entry: the same item, at a shorter sequence path
// that begins the entry's.
func within(removed []entryRef, ref entryRef) bool {
	for _, outer := range removed {
		if outer.Kind != ref.Kind || outer.Group != ref.Group || outer.Index != ref.Index || len(outer.Sub) >= len(ref.Sub) {
			continue
		}
		if slices.Equal(outer.Sub, ref.Sub[:len(outer.Sub)]) {
			return true
		}
	}
	return false
}

// sameFights runs the first fights of every scenario on one thread and reports whether every fight's DPS
// equals the base bank's.
func sameFights(request *proto.RaidSimRequest, spec BankSpec, base [][]float64, fights int32) bool {
	for i, s := range spec.Scenarios {
		count := min(fights, s.Fights)
		result := core.RunRaidSim(settleEnemies(scenarioRequest(request, s, s.Seed, count)))
		takeFights([]int64{s.Seed})
		if result.Error != nil || !equalFights(fingerprint(result), fingerprintPart(base[i], s.Fights, 0, count)) {
			return false
		}
	}
	return true
}

// sameFightsSplit runs the whole bank across the threads and reports whether every fight equals the base bank's,
// stopping at the first part with one that does not.
func sameFightsSplit(request *proto.RaidSimRequest, spec BankSpec, base [][]float64, threads int) bool {
	var differs atomic.Bool
	_, seeds := runScenarios(scenarioRequests(request, spec), threads, func(input int, first int32, result *proto.RaidSimResult) bool {
		values := fingerprint(result)
		count := int32(len(values) / fingerprintValues)
		if !equalFights(values, fingerprintPart(base[input], spec.Scenarios[input].Fights, first, count)) {
			differs.Store(true)
		}
		return !differs.Load()
	})
	for _, s := range seeds {
		takeFights(s)
	}
	return !differs.Load()
}

// fingerprintPart is the part of a fingerprint of all fights that covers count of them from the first given.
func fingerprintPart(full []float64, fights int32, first int32, count int32) []float64 {
	out := []float64{}
	for value := int32(0); value < fingerprintValues; value++ {
		out = append(out, full[value*fights+first:value*fights+first+count]...)
	}
	return out
}

func equalFights(a []float64, b []float64) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// enumerate lists every entry of the rotation, each before the sequence actions inside it.
func enumerate(rotation *proto.APLRotation) []entryRef {
	refs := []entryRef{}
	var nested func(ref entryRef, action *proto.APLAction)
	nested = func(ref entryRef, action *proto.APLAction) {
		children := sequenceActions(action)
		if len(children) < 2 {
			return
		}
		for j, child := range children {
			sub := entryRef{Kind: ref.Kind, Group: ref.Group, Index: ref.Index, Sub: append(append([]int{}, ref.Sub...), j)}
			refs = append(refs, sub)
			nested(sub, child)
		}
	}
	// A hidden item is one entry: the actions inside it never run either.
	add := func(ref entryRef, hidden bool, action *proto.APLAction) {
		refs = append(refs, ref)
		if !hidden {
			nested(ref, action)
		}
	}
	for i, item := range rotation.GetPrepullActions() {
		add(entryRef{Kind: "prepull", Index: i}, item.GetHide(), item.GetAction())
	}
	for i, item := range rotation.GetPriorityList() {
		add(entryRef{Kind: "priority", Index: i}, item.GetHide(), item.GetAction())
	}
	for g, group := range rotation.GetGroups() {
		for i, item := range group.GetActions() {
			add(entryRef{Kind: "group", Group: g, Index: i}, item.GetHide(), item.GetAction())
		}
	}
	return refs
}

func sequenceActions(action *proto.APLAction) []*proto.APLAction {
	if s := action.GetSequence(); s != nil {
		return s.GetActions()
	}
	if s := action.GetStrictSequence(); s != nil {
		return s.GetActions()
	}
	return nil
}

func topAction(rotation *proto.APLRotation, ref entryRef) *proto.APLAction {
	switch ref.Kind {
	case "prepull":
		return rotation.PrepullActions[ref.Index].GetAction()
	case "priority":
		return rotation.PriorityList[ref.Index].GetAction()
	default:
		return rotation.Groups[ref.Group].Actions[ref.Index].GetAction()
	}
}

func refAction(rotation *proto.APLRotation, ref entryRef) *proto.APLAction {
	action := topAction(rotation, ref)
	for _, j := range ref.Sub {
		action = sequenceActions(action)[j]
	}
	return action
}

// refHidden reports whether the entry, or the item holding it, is switched off.
func refHidden(rotation *proto.APLRotation, ref entryRef) bool {
	switch ref.Kind {
	case "prepull":
		return rotation.PrepullActions[ref.Index].GetHide()
	case "priority":
		return rotation.PriorityList[ref.Index].GetHide()
	default:
		return rotation.Groups[ref.Group].Actions[ref.Index].GetHide()
	}
}

func refPath(rotation *proto.APLRotation, ref entryRef) string {
	var path string
	switch ref.Kind {
	case "prepull":
		path = fmt.Sprintf("prepullActions[%d]", ref.Index)
	case "priority":
		path = fmt.Sprintf("priorityList[%d]", ref.Index)
	default:
		path = fmt.Sprintf("groups[%d] (%s).actions[%d]", ref.Group, rotation.Groups[ref.Group].GetName(), ref.Index)
	}
	action := topAction(rotation, ref)
	for _, j := range ref.Sub {
		if action.GetSequence() != nil {
			path += fmt.Sprintf(".sequence.actions[%d]", j)
		} else {
			path += fmt.Sprintf(".strictSequence.actions[%d]", j)
		}
		action = sequenceActions(action)[j]
	}
	return path
}

// withoutEntries copies the request and removes the given entries from its first player's rotation.
func withoutEntries(request *proto.RaidSimRequest, refs []entryRef) *proto.RaidSimRequest {
	out := goproto.Clone(request).(*proto.RaidSimRequest)
	rotation := out.Raid.Parties[0].Players[0].Rotation
	drop := map[any]bool{}
	for _, ref := range refs {
		if len(ref.Sub) == 0 {
			switch ref.Kind {
			case "prepull":
				drop[rotation.PrepullActions[ref.Index]] = true
			case "priority":
				drop[rotation.PriorityList[ref.Index]] = true
			default:
				drop[rotation.Groups[ref.Group].Actions[ref.Index]] = true
			}
		} else {
			drop[refAction(rotation, ref)] = true
		}
	}
	var prune func(action *proto.APLAction)
	prune = func(action *proto.APLAction) {
		var list *[]*proto.APLAction
		if s := action.GetSequence(); s != nil {
			list = &s.Actions
		} else if s := action.GetStrictSequence(); s != nil {
			list = &s.Actions
		} else {
			return
		}
		kept := (*list)[:0]
		for _, child := range *list {
			if !drop[child] {
				prune(child)
				kept = append(kept, child)
			}
		}
		*list = kept
	}
	prepull := rotation.PrepullActions[:0]
	for _, item := range rotation.PrepullActions {
		if !drop[item] {
			prune(item.GetAction())
			prepull = append(prepull, item)
		}
	}
	rotation.PrepullActions = prepull
	priority := rotation.PriorityList[:0]
	for _, item := range rotation.PriorityList {
		if !drop[item] {
			prune(item.GetAction())
			priority = append(priority, item)
		}
	}
	rotation.PriorityList = priority
	for _, group := range rotation.Groups {
		kept := group.Actions[:0]
		for _, item := range group.Actions {
			if !drop[item] {
				prune(item.GetAction())
				kept = append(kept, item)
			}
		}
		group.Actions = kept
	}
	return out
}
