package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"hash/fnv"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"sync"
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/core/stats"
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
	// StartingRage, when set, is the warrior's rage when the fight begins in this scenario's fights.
	StartingRage *float64 `json:"starting_rage,omitempty"`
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
	// "dtps" (damage it takes per second) or "levelling" (see Levelling).
	Metric string `json:"metric"`
	// Levelling sets the "levelling" metric's pace of play. A levelling fight runs until the targets' pooled health
	// H is gone (the request's encounter uses health). Its length T runs from the first pre-pull action, as a pull
	// starts with the first thing done for it, to the kill. Each pull also takes TravelSeconds to reach and, after
	// it, the damage taken eaten back at RestHPS health per second; the fight scores the health removed per second
	// of all that, H / (T + TravelSeconds + DTPS·T / RestHPS), with DTPS over the fight from 0.
	Levelling *Levelling `json:"levelling,omitempty"`
}

type Levelling struct {
	TravelSeconds float64 `json:"travel_seconds"`
	RestHPS       float64 `json:"rest_hps"`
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
		if s.Targets < 1 || s.Targets > 20 || s.Fights < 1 || s.Duration <= 0 || s.Variation < 0 || s.Variation >= s.Duration || s.Scale <= 0 {
			fail(fmt.Sprintf("invalid scenario %+v", s))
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
	switch spec.Metric {
	case "", "dps", "tps", "dtps":
	case "tps_min":
		if request.GetRaid().GetParties()[0].GetPlayers()[0].GetProtectionWarrior() == nil {
			fail("the tps_min metric needs a protection warrior, the spec that records threat by target")
		}
	case "levelling":
		if request.GetRaid().GetParties()[0].GetPlayers()[0].GetProtectionWarrior() == nil {
			fail("the levelling metric needs a protection warrior, the spec that records each fight's length")
		}
		if spec.Levelling == nil || spec.Levelling.TravelSeconds < 0 || spec.Levelling.RestHPS <= 0 {
			fail("the levelling metric needs levelling.travel_seconds >= 0 and levelling.rest_hps > 0")
		}
		if !request.GetEncounter().GetUseHealth() || targetHealth(request) <= 0 {
			fail("the levelling metric needs an encounter that uses its targets' health")
		}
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
	most := mostTargets(spec)
	if request.GetEncounter().GetUseHealth() {
		guardHealthFights(request, most, *threads, *outputPath)
	}
	lead := 0.0
	if spec.Metric == "levelling" {
		var err error
		if lead, err = prepullLead(request); err != nil {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": err.Error()}})
			fail(err.Error())
		}
	}
	started := time.Now()
	scenarioOut := []map[string]any{}
	values := []float64{}
	base := make([][]float64, len(spec.Scenarios))
	warnings := map[string]bool{}
	casts := map[string]*actionCasts{}
	castOrder := []string{}
	for i, s := range spec.Scenarios {
		input := scenarioRequest(request, s, s.Seed, s.Fights)
		result, seeds := runSplit(input, *threads)
		records := takeFights(seeds)
		if result.Error != nil {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": result.Error.Message}})
			fail(result.Error.Message)
		}
		if problems := CastProblems(result, policy); len(problems) > 0 {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
			fail(problems[0])
		}
		if (spec.Metric == "tps_min" || spec.Metric == "levelling") && int32(len(records)) != s.Fights {
			fail("a scenario recorded the wrong number of fights")
		}
		fights := scoreValues(result, spec, float64(s.Targets)*targetHealth(request), lead, records)
		durations := fightDurations(s)
		if spec.Metric == "levelling" {
			// A fight on the targets' health ends when it is gone, not at the drawn length.
			for i, record := range records {
				durations[i] = lead + record.Seconds
			}
		}
		if int32(len(fights)) != s.Fights {
			fail("a scenario returned the wrong number of fights")
		}
		base[i] = fingerprint(result)
		sum := 0.0
		for _, v := range fights {
			values = append(values, v*s.Scale)
			sum += v
		}
		row := map[string]any{"metric": metricName(spec.Metric), "targets": s.Targets, "duration": s.Duration, "variation": s.Variation, "fights": s.Fights,
			"seed": s.Seed, "scale": s.Scale, "mean_dps": sum / float64(len(fights)), "dps_values": fights,
			"durations": durations}
		if s.StartingRage != nil {
			row["starting_rage"] = *s.StartingRage
		}
		if *resultsDir != "" {
			name := fmt.Sprintf("scenario-%02d-targets-%d.json", i+1, s.Targets)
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
		if s.Targets == most {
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
	input.Encounter.Targets = make([]*proto.Target, s.Targets)
	for i := range input.Encounter.Targets {
		input.Encounter.Targets[i] = goproto.Clone(target).(*proto.Target)
	}
	input.Encounter.Duration = s.Duration
	input.Encounter.DurationVariation = s.Variation
	if s.StartingRage != nil {
		warriorClassOptions(input.Raid.Parties[0].Players[0]).StartingRage = *s.StartingRage
	}
	input.SimOptions = &proto.SimOptions{Iterations: fights, RandomSeed: seed, SaveAllValues: true, UseLabeledRands: true}
	return input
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

// runSplit simulates the request across threads; fight i keeps seed RandomSeed+i.
// runSplit runs the request's fights across threads. It also returns each part's starting seed, in the order
// the combined result lists the parts' fights.
func runSplit(request *proto.RaidSimRequest, threads int) (*proto.RaidSimResult, []int64) {
	parts := core.SplitSimRequestForConcurrency(request, int32(threads))
	if parts.ErrorResult != "" {
		return &proto.RaidSimResult{Error: &proto.ErrorOutcome{Message: parts.ErrorResult}}, nil
	}
	seeds := make([]int64, len(parts.Requests))
	for i, part := range parts.Requests {
		seeds[i] = part.SimOptions.RandomSeed
	}
	results := make([]*proto.RaidSimResult, len(parts.Requests))
	var workers sync.WaitGroup
	for i, part := range parts.Requests {
		workers.Add(1)
		go func(index int, input *proto.RaidSimRequest) {
			defer workers.Done()
			results[index] = core.RunRaidSim(input)
		}(i, part)
	}
	workers.Wait()
	for _, result := range results {
		if result == nil {
			return &proto.RaidSimResult{Error: &proto.ErrorOutcome{Message: "simulation returned no result"}}, seeds
		}
		if result.Error != nil {
			return result, seeds
		}
	}
	return core.CombineConcurrentSimResults(results, false), seeds
}

func metricName(metric string) string {
	if metric == "" {
		return "dps"
	}
	return metric
}

// healthFightTimeout bounds a simulation whose fights end on their targets' health.
const healthFightTimeout = 30 * time.Minute

// guardHealthFights keeps a simulation of fights that end on their targets' health from running forever. Such a
// fight ends only when its targets' pooled health is gone, so a build that never reaches them, such as one at
// range that neither charges nor moves in, would never finish. It fails unless the build damages the request's
// first target, copied targets times, in every one of a few 60-second fights, and ends the process with an
// error if the simulation still runs after healthFightTimeout.
func guardHealthFights(request *proto.RaidSimRequest, targets int, threads int, outputPath string) {
	time.AfterFunc(healthFightTimeout, func() {
		message := fmt.Sprintf("the simulation ran past %v; some fight never killed its targets", healthFightTimeout)
		writeJSON(outputPath, map[string]any{"error": map[string]any{"message": message}})
		fail(message)
	})
	if message := reachProblem(request, targets, threads); message != "" {
		writeJSON(outputPath, map[string]any{"error": map[string]any{"message": message}})
		fail(message)
	}
}

// reachProblem is why the build fails to damage the request's first target, copied targets times, in one of
// threads 60-second fights, or "" when it damages them in all.
func reachProblem(request *proto.RaidSimRequest, targets int, threads int) string {
	input := scenarioRequest(request, BankScenario{Targets: targets, Duration: 60}, 1, int32(threads))
	input.Encounter.UseHealth = false
	result, seeds := runSplit(input, threads)
	takeFights(seeds)
	if result.Error != nil {
		return result.Error.Message
	}
	if slices.Min(result.GetRaidMetrics().GetDps().GetAllValues()) <= 0 {
		return "the build dealt no damage in a 60-second pull; it must reach its targets, by Charge or by moving in"
	}
	return ""
}

// mostTargets is the largest target count of the bank's scenarios.
func mostTargets(spec BankSpec) int {
	most := 0
	for _, s := range spec.Scenarios {
		most = max(most, s.Targets)
	}
	return most
}

// targetHealth is the health of the request's first target, which every target of a scenario copies.
func targetHealth(request *proto.RaidSimRequest) float64 {
	values := request.GetEncounter().GetTargets()[0].GetStats()
	if len(values) <= int(stats.Health) {
		return 0
	}
	return values[stats.Health]
}

// prepullLead is how many seconds before the fight's start the first player's first pre-pull action happens, or 0
// without one. It needs constant pre-pull times, such as "-1.5s".
func prepullLead(request *proto.RaidSimRequest) (float64, error) {
	lead := 0.0
	for _, action := range request.GetRaid().GetParties()[0].GetPlayers()[0].GetRotation().GetPrepullActions() {
		value := action.GetDoAtValue().GetConst().GetVal()
		at, err := time.ParseDuration(value)
		if err != nil {
			return 0, fmt.Errorf("a levelling pull needs constant pre-pull times such as \"-1.5s\", not %q", value)
		}
		lead = max(lead, -at.Seconds())
	}
	return lead, nil
}

// scoreValues is each fight's score under the bank's metric. health is the scenario's pooled target health, lead
// the seconds of the pull before the fight's start, and records the fights' records in the result's fight order;
// tps_min and levelling read them.
func scoreValues(result *proto.RaidSimResult, spec BankSpec, health float64, lead float64, records []fightRecord) []float64 {
	player := result.GetRaidMetrics().GetParties()[0].GetPlayers()[0]
	switch spec.Metric {
	case "levelling":
		// The fight's own length, not health over DPS: the killing blow's overkill is damage that kills nothing.
		dtps := player.GetDtps().GetAllValues()
		values := make([]float64, len(records))
		for i, record := range records {
			taken := dtps[i] * record.Seconds
			values[i] = health / (lead + record.Seconds + spec.Levelling.TravelSeconds + taken/spec.Levelling.RestHPS)
		}
		return values
	case "tps":
		return player.GetThreat().GetAllValues()
	case "dtps":
		return player.GetDtps().GetAllValues()
	case "tps_min":
		values := make([]float64, len(records))
		for i, record := range records {
			values[i] = slices.Min(record.Threat)
		}
		return values
	}
	return result.GetRaidMetrics().GetDps().GetAllValues()
}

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
	// Without an entry the build may never reach its targets, and a fight on their health would never end.
	if request.GetEncounter().GetUseHealth() && reachProblem(request, mostTargets(spec), 1) != "" {
		return false
	}
	for i, s := range spec.Scenarios {
		count := min(fights, s.Fights)
		result := core.RunRaidSim(scenarioRequest(request, s, s.Seed, count))
		takeFights([]int64{s.Seed})
		if result.Error != nil || !equalFights(fingerprint(result), prefixFingerprint(base[i], s.Fights, count)) {
			return false
		}
	}
	return true
}

func sameFightsSplit(request *proto.RaidSimRequest, spec BankSpec, base [][]float64, threads int) bool {
	if request.GetEncounter().GetUseHealth() && reachProblem(request, mostTargets(spec), threads) != "" {
		return false
	}
	for i, s := range spec.Scenarios {
		result, seeds := runSplit(scenarioRequest(request, s, s.Seed, s.Fights), threads)
		takeFights(seeds)
		if result.Error != nil || !equalFights(fingerprint(result), base[i]) {
			return false
		}
	}
	return true
}

// prefixFingerprint is the part of a fingerprint of all fights that covers the first count of them.
func prefixFingerprint(full []float64, fights int32, count int32) []float64 {
	out := []float64{}
	for part := int32(0); part < 3; part++ {
		out = append(out, full[part*fights:part*fights+count]...)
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
