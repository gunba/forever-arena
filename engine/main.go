// Command arena-sim runs the upstream WoWSims Forever simulator for the arena: it simulates a request with
// per-fight seeds, checks a candidate's player for legality, lists what a class may equip and consume, and
// exports a build in the form the WoWSims web sim imports.
package main

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"
	"sync"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
	goproto "google.golang.org/protobuf/proto"
)

func main() {
	if len(os.Args) < 2 {
		fail("usage: arena-sim sim|bank|batch|check|stats|catalog|export|import|compile [flags]")
	}
	registerAll()
	switch os.Args[1] {
	case "sim":
		runSim(os.Args[2:])
	case "bank":
		runBank(os.Args[2:])
	case "batch":
		runBatch(os.Args[2:])
	case "check":
		runCheck(os.Args[2:])
	case "stats":
		runStats(os.Args[2:])
	case "catalog":
		runCatalog(os.Args[2:])
	case "export":
		runExport(os.Args[2:])
	case "import":
		runImport(os.Args[2:])
	case "compile":
		runCompile(os.Args[2:])
	default:
		fail("unknown command " + os.Args[1])
	}
}

func fail(message string) {
	fmt.Fprintln(os.Stderr, message)
	os.Exit(2)
}

// readRequest reads a RaidSimRequest, with the arena's waits (WaitsKey) compiled into its rotation, and returns
// it with its JSON as compiled.
func readRequest(path string) (*proto.RaidSimRequest, []byte) {
	data, err := os.ReadFile(path)
	if err != nil {
		fail(err.Error())
	}
	request, compiled, err := parseRequest(data)
	if err != nil {
		fail("request: " + err.Error())
	}
	return request, compiled
}

// parseRequest is readRequest on the JSON itself.
func parseRequest(data []byte) (*proto.RaidSimRequest, []byte, error) {
	data, waits, err := splitWaits(data)
	if err != nil {
		return nil, nil, err
	}
	request := &proto.RaidSimRequest{}
	if err := protojson.Unmarshal(data, request); err != nil {
		return nil, nil, err
	}
	if len(waits) == 0 {
		return request, data, nil
	}
	if err := CompileWaits(request, waits); err != nil {
		return nil, nil, err
	}
	data, err = protojson.Marshal(request)
	return request, data, err
}

// runCompile writes the request with its waits compiled into the rotation: a standard RaidSimRequest, as
// the web sim and SecretProbe's exporter read it.
func runCompile(args []string) {
	flags := flag.NewFlagSet("compile", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file, with or without waits")
	outputPath := flags.String("output", "-", "compiled RaidSimRequest JSON file")
	flags.Parse(args)
	_, data := readRequest(*requestPath)
	if *outputPath == "-" {
		os.Stdout.Write(append(data, '\n'))
		return
	}
	if err := os.WriteFile(*outputPath, data, 0o644); err != nil {
		fail(err.Error())
	}
}

func readPolicy(path string) Policy {
	policy := Policy{}
	if path == "" {
		return policy
	}
	data, err := os.ReadFile(path)
	if err != nil {
		fail(err.Error())
	}
	if err := json.Unmarshal(data, &policy); err != nil {
		fail("policy: " + err.Error())
	}
	return policy
}

func writeJSON(path string, value any) {
	encoded, err := json.Marshal(value)
	if err != nil {
		fail(err.Error())
	}
	if path == "" || path == "-" {
		os.Stdout.Write(append(encoded, '\n'))
		return
	}
	if err := os.WriteFile(path, encoded, 0o600); err != nil {
		fail(err.Error())
	}
}

// runSim simulates the request split across threads. Fight i always uses seed RandomSeed+i, whatever the
// thread count, so two candidates scored on the same seeds are paired fight by fight.
func runSim(args []string) {
	flags := flag.NewFlagSet("sim", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file")
	outputPath := flags.String("output", "", "RaidSimResult JSON file")
	policyPath := flags.String("policy", "", "gear policy JSON; when set, the player is checked before simulating")
	threads := flags.Int("threads", 20, "concurrent simulation partitions")
	flags.Parse(args)
	if *requestPath == "" || *outputPath == "" || *threads < 1 || *threads > 64 {
		fail("sim needs --request, --output and 1-64 threads")
	}
	request, data := readRequest(*requestPath)
	if request.GetSimOptions().GetIterations() < 1 || request.GetSimOptions().GetIterations() > 100000 {
		fail("iterations must be in [1, 100000]")
	}
	policy := Policy{}
	if *policyPath != "" {
		policy = readPolicy(*policyPath)
		if problems := CheckRequest(request, policy); len(problems) > 0 {
			writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
			fail(problems[0])
		}
	}
	parts, err := splitRequest(request, int32(*threads))
	if err != nil {
		fail(err.Error())
	}
	results := make([]*proto.RaidSimResult, len(parts))
	var workers sync.WaitGroup
	for i, part := range parts {
		workers.Add(1)
		go func(index int, input *proto.RaidSimRequest) {
			defer workers.Done()
			results[index] = core.RunRaidSim(input)
		}(i, part)
	}
	workers.Wait()
	for _, result := range results {
		if result == nil {
			fail("simulation returned no result")
		}
		if result.Error != nil {
			encoded, _ := protojson.Marshal(result)
			_ = os.WriteFile(*outputPath, encoded, 0o600)
			fail(result.Error.Message)
		}
	}
	result := core.CombineConcurrentSimResults(results, false)
	if problems := CastProblems(result, policy); len(problems) > 0 {
		writeJSON(*outputPath, map[string]any{"error": map[string]any{"message": problems[0]}, "legality": problems})
		fail(problems[0])
	}
	encoded, err := protojson.Marshal(result)
	if err != nil {
		fail(err.Error())
	}
	// RaidSimResult carries no APL warnings (unknown spells, unresolved conditions, refused pre-pull casts);
	// ComputeStats reports them. The arena reads every "warnings" list in the output.
	output := map[string]any{}
	if err := json.Unmarshal(encoded, &output); err != nil {
		fail(err.Error())
	}
	output["rotationStats"] = map[string]any{"warnings": rotationWarnings(data)}
	writeJSON(*outputPath, output)
}

// rotationWarnings returns the warnings the UI shows for each player's rotation, from a fresh copy of the
// request, since building the environment changes it.
func rotationWarnings(data []byte) []string {
	request := &proto.RaidSimRequest{}
	if err := protojson.Unmarshal(data, request); err != nil {
		fail(err.Error())
	}
	next := 0
	giveValuesUUIDs(request.ProtoReflect(), &next)
	stats := core.ComputeStats(&proto.ComputeStatsRequest{Raid: request.Raid, Encounter: request.Encounter})
	warnings := []string{}
	for _, party := range stats.GetRaidStats().GetParties() {
		for _, player := range party.GetPlayers() {
			rs := player.GetRotationStats()
			for _, action := range append(rs.GetPrepullActions(), rs.GetPriorityList()...) {
				for _, validation := range action.GetValidations() {
					if validation.GetLogLevel() != proto.LogLevel_Information {
						warnings = append(warnings, validation.GetValidation())
					}
				}
			}
			for _, group := range rs.GetUuidValidations() {
				for _, validation := range group.GetValidations() {
					if validation.GetLogLevel() != proto.LogLevel_Information {
						warnings = append(warnings, validation.GetValidation())
					}
				}
			}
		}
	}
	return warnings
}

func runCheck(args []string) {
	flags := flag.NewFlagSet("check", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file")
	requestsPath := flags.String("requests", "", "or a file with one RaidSimRequest in JSON a line: writes a result a line and exits 0")
	policyPath := flags.String("policy", "", "gear policy JSON")
	flags.Parse(args)
	policy := readPolicy(*policyPath)
	verdict := func(problems []string) map[string]any {
		return map[string]any{"legal": len(problems) == 0, "problems": problems}
	}
	if *requestsPath != "" {
		data, err := os.ReadFile(*requestsPath)
		if err != nil {
			fail(err.Error())
		}
		lines := json.NewEncoder(os.Stdout)
		for _, line := range bytes.Split(bytes.TrimSpace(data), []byte("\n")) {
			problems := []string{}
			if request, _, err := parseRequest(line); err != nil {
				problems = []string{"request: " + err.Error()}
			} else {
				problems = append(problems, CheckRequest(request, policy)...)
			}
			lines.Encode(verdict(problems))
		}
		return
	}
	request, _ := readRequest(*requestPath)
	problems := CheckRequest(request, policy)
	writeJSON("-", verdict(problems))
	if len(problems) > 0 {
		os.Exit(1)
	}
}

// runStats writes the first player's character sheet before combat (upstream's ComputeStats): its final stats
// and the parts they come from, as protojson PlayerStats.
func runStats(args []string) {
	flags := flag.NewFlagSet("stats", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file")
	flags.Parse(args)
	request, _ := readRequest(*requestPath)
	result := core.ComputeStats(&proto.ComputeStatsRequest{Raid: request.Raid, Encounter: request.Encounter})
	if result.ErrorResult != "" {
		fail(result.ErrorResult)
	}
	encoded, err := protojson.Marshal(result.RaidStats.Parties[0].Players[0])
	if err != nil {
		fail(err.Error())
	}
	fmt.Println(string(encoded))
}

func runCatalog(args []string) {
	flags := flag.NewFlagSet("catalog", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file whose first player sets the class and spec")
	policyPath := flags.String("policy", "", "gear policy JSON")
	outputPath := flags.String("output", "-", "catalog JSON file")
	flags.Parse(args)
	request, _ := readRequest(*requestPath)
	writeJSON(*outputPath, BuildCatalog(request.Raid.Parties[0].Players[0], readPolicy(*policyPath)))
}

// runExport writes the request's first player, with its buffs, debuffs and encounter, as the
// IndividualSimSettings the WoWSims web sim imports: JSON for Import > JSON, and the URL hash its share
// links carry (base64 of the zlib-deflated binary message).
func runExport(args []string) {
	flags := flag.NewFlagSet("export", flag.ExitOnError)
	requestPath := flags.String("request", "", "RaidSimRequest JSON file whose first player is exported")
	jsonPath := flags.String("json", "", "file for the IndividualSimSettings JSON")
	pageURL := flags.String("url", "https://www.wowsims.com/forever/", "sim page the link opens")
	flags.Parse(args)
	request, _ := readRequest(*requestPath)
	party := request.Raid.Parties[0]
	settings := &proto.IndividualSimSettings{
		ApiVersion: core.GetCurrentProtoVersion(),
		Player:     party.Players[0],
		RaidBuffs:  request.Raid.Buffs,
		PartyBuffs: party.Buffs,
		Debuffs:    request.Raid.Debuffs,
		Encounter:  request.Encounter,
	}
	if *jsonPath != "" {
		encoded, err := protojson.MarshalOptions{Multiline: true}.Marshal(settings)
		if err != nil {
			fail(err.Error())
		}
		if err := os.WriteFile(*jsonPath, append(encoded, '\n'), 0o644); err != nil {
			fail(err.Error())
		}
	}
	binary, err := goproto.Marshal(settings)
	if err != nil {
		fail(err.Error())
	}
	var deflated bytes.Buffer
	writer := zlib.NewWriter(&deflated)
	writer.Write(binary)
	writer.Close()
	fmt.Println(*pageURL + "#" + base64.StdEncoding.EncodeToString(deflated.Bytes()))
}

// runImport reverses export: it reads a WoWSims share link (or the hash after its #) and writes the
// RaidSimRequest it describes, the player alone in the first party with the link's buffs, debuffs and encounter.
func runImport(args []string) {
	flags := flag.NewFlagSet("import", flag.ExitOnError)
	link := flags.String("url", "", "WoWSims share link, or the hash after its #")
	outputPath := flags.String("output", "-", "RaidSimRequest JSON file")
	flags.Parse(args)
	hash := *link
	if i := strings.LastIndex(hash, "#"); i >= 0 {
		hash = hash[i+1:]
	}
	compressed, err := base64.StdEncoding.DecodeString(hash)
	if err != nil {
		fail("link: " + err.Error())
	}
	reader, err := zlib.NewReader(bytes.NewReader(compressed))
	if err != nil {
		fail("link: " + err.Error())
	}
	binary, err := io.ReadAll(reader)
	if err != nil {
		fail("link: " + err.Error())
	}
	settings := &proto.IndividualSimSettings{}
	if err := goproto.Unmarshal(binary, settings); err != nil {
		fail("link: " + err.Error())
	}
	request := &proto.RaidSimRequest{
		Raid: &proto.Raid{
			Parties: []*proto.Party{{Players: []*proto.Player{settings.Player}, Buffs: settings.PartyBuffs}},
			Buffs:   settings.RaidBuffs,
			Debuffs: settings.Debuffs,
		},
		Encounter:  settings.Encounter,
		SimOptions: &proto.SimOptions{Iterations: 3000},
	}
	encoded, err := protojson.Marshal(request)
	if err != nil {
		fail(err.Error())
	}
	if *outputPath == "" || *outputPath == "-" {
		os.Stdout.Write(append(encoded, '\n'))
		return
	}
	if err := os.WriteFile(*outputPath, append(encoded, '\n'), 0o644); err != nil {
		fail(err.Error())
	}
}
