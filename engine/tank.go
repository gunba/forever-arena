package main

import (
	"fmt"
	"math"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/core/stats"
	goproto "google.golang.org/protobuf/proto"
)

// tankSheet is what a tank bank reads from one gear set's character sheet (upstream's ComputeStats: gear,
// talents, buffs and consumables before combat).
type tankSheet struct {
	Set     string  `json:"set"`
	Defense float64 `json:"defense_skill"`
	Health  float64 `json:"health"`
	Armor   float64 `json:"armor"`
	// EffectiveHealth is the physical damage the set can take from full health: health over the share of a hit
	// its armor lets through, against an attacker of the encounter's first target's level (the engine's armor
	// formula, reduction capped at 75%).
	EffectiveHealth float64 `json:"effective_health"`
}

// tankSheets returns a sheet for each gear set the first player can wear in a fight: its equipment and, when
// it swaps items, its equipment with the swap set's items in their slots. A build can swap back and forth, so
// a tank bank holds each set to its floor and counts the weaker one.
func tankSheets(request *proto.RaidSimRequest) ([]tankSheet, error) {
	sets := []*proto.RaidSimRequest{request}
	names := []string{"equipment"}
	player := request.GetRaid().GetParties()[0].GetPlayers()[0]
	if player.GetEnableItemSwap() {
		swapped := goproto.Clone(request).(*proto.RaidSimRequest)
		worn := swapped.Raid.Parties[0].Players[0]
		changed := false
		for slot, item := range worn.GetItemSwap().GetItems() {
			if item.GetId() != 0 && slot < len(worn.Equipment.Items) {
				worn.Equipment.Items[slot] = item
				changed = true
			}
		}
		worn.EnableItemSwap = false
		worn.ItemSwap = nil
		if changed {
			sets = append(sets, swapped)
			names = append(names, "swap set")
		}
	}
	level := float64(request.GetEncounter().GetTargets()[0].GetLevel())
	sheets := []tankSheet{}
	for i, set := range sets {
		copied := goproto.Clone(set).(*proto.RaidSimRequest)
		result := core.ComputeStats(&proto.ComputeStatsRequest{Raid: copied.Raid, Encounter: copied.Encounter, SkipRotation: true})
		if result.GetErrorResult() != "" {
			return nil, fmt.Errorf("%s", result.GetErrorResult())
		}
		final := result.GetRaidStats().GetParties()[0].GetPlayers()[0].GetFinalStats().GetStats()
		if len(final) <= int(stats.Health) {
			return nil, fmt.Errorf("the character sheet has no health")
		}
		// Every class that wears plate or mail folds bonus armor into Armor (AddStatDependency).
		armor := final[stats.Armor]
		reduction := math.Min(armor/(armor+400+85*level), 0.75)
		sheets = append(sheets, tankSheet{
			Set:             names[i],
			Defense:         5*core.CharacterLevel + math.Floor(final[stats.DefenseRating]/core.DefenseRatingPerDefenseLevel),
			Health:          final[stats.Health],
			Armor:           armor,
			EffectiveHealth: final[stats.Health] / (1 - reduction),
		})
	}
	return sheets, nil
}

// tankProblems lists the sets below the defense floor.
func tankProblems(sheets []tankSheet, floor float64) []string {
	problems := []string{}
	for _, sheet := range sheets {
		if sheet.Defense < floor {
			problems = append(problems, fmt.Sprintf("defense skill %g with the %s on is below this round's floor of %g",
				sheet.Defense, sheet.Set, floor))
		}
	}
	return problems
}

// leastHealth is the least health among the sets.
func leastHealth(sheets []tankSheet) float64 {
	least := math.Inf(1)
	for _, sheet := range sheets {
		least = math.Min(least, sheet.Health)
	}
	return least
}

// weakestHealth is the least effective health among the sets.
func weakestHealth(sheets []tankSheet) float64 {
	least := math.Inf(1)
	for _, sheet := range sheets {
		least = math.Min(least, sheet.EffectiveHealth)
	}
	return least
}
