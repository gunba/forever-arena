package main

import (
	"github.com/wowsims/forever/sim/core"
)

// bloodrageID is Bloodrage, the warrior's only rank.
const bloodrageID = 2687

// bloodrageKeepsInCombat refuses the spells that need the warrior out of combat, such as Charge, while
// Bloodrage runs. The game's Bloodrage reads "The warrior is considered in combat for the duration"
// (https://www.wowhead.com/classic/spell=2687), but upstream counts every moment before the pull as out of
// combat (CastRequirement.NotInCombat), so a pre-pull Bloodrage could be followed by Charge.
func bloodrageKeepsInCombat(character *core.Character) {
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Bloodrage Keeps In Combat",
		OnInit: func(_ *core.Aura, _ *core.Simulation) {
			var bloodrage *core.Spell
			for _, spell := range character.Spellbook {
				if spell.SpellID == bloodrageID && spell.SelfHot() != nil {
					bloodrage = spell
				}
			}
			if bloodrage == nil {
				return
			}
			for _, spell := range character.Spellbook {
				if !spell.CastRequirement.NotInCombat {
					continue
				}
				condition := spell.ExtraCastCondition
				spell.ExtraCastCondition = func(sim *core.Simulation, target *core.Unit) bool {
					if bloodrage.SelfHot().IsActive() {
						return false
					}
					return condition == nil || condition(sim, target)
				}
			}
		},
	}))
}
