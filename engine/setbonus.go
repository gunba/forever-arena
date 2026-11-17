package main

import (
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/stats"
)

const (
	deathboneGuardian = 124 // item set: Scholomance's plate, https://www.wowhead.com/forever/item-set=124
	// Spell 1213289, the set's 5-piece bonus: 2% less chance for the wearer's attacks to be dodged or parried.
	deathboneExpertiseRating = 2 * core.ExpertiseRatingPerExpertisePercent
)

// deathboneExpertise gives a wearer of all five Deathbone Guardian pieces the set's 5-piece bonus, which upstream's
// generated set leaves out because it does not parse the bonus's effect type (sim/common/forever/item_sets_auto_gen.go,
// "TODO: Manual implementation required"). It does nothing once upstream models a 5-piece bonus for the set itself.
// Armor never changes in combat, so the pieces worn when the character is built are the pieces of every fight.
func deathboneExpertise(character *core.Character) {
	for _, set := range core.ItemSets() {
		if set.ID == deathboneGuardian && set.Bonuses[5] != nil {
			return
		}
	}
	pieces := 0
	for _, item := range character.Equipment {
		if item.SetID == deathboneGuardian {
			pieces++
		}
	}
	if pieces < 5 {
		return
	}
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Arena Deathbone Guardian 5PC",
	}).AttachStatBuff(stats.ExpertiseRating, deathboneExpertiseRating))
}
