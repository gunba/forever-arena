package main

import (
	"github.com/wowsims/forever/sim/core"
)

// enrageIgnoresOwnDamage keeps the damage a warrior deals himself from starting Enrage. Upstream's trigger takes any
// hit the warrior takes, a Goblin Sapper Charge's on its own user included, which always crits under Recklessness.
// In 360 raid reports none of the 26 sapper crits a warrior dealt himself was followed by Enrage within 250 ms, against
// 1,127 of the 1,145 crits enemies landed on the same warriors.
func enrageIgnoresOwnDamage(character *core.Character) {
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Enrage Ignores Own Damage",
		OnInit: func(_ *core.Aura, _ *core.Simulation) {
			trigger := character.GetAura("Enrage - Trigger")
			if trigger == nil || trigger.OnSpellHitTaken == nil {
				return
			}
			inner := trigger.OnSpellHitTaken
			trigger.OnSpellHitTaken = func(aura *core.Aura, sim *core.Simulation, spell *core.Spell, result *core.SpellResult) {
				if spell.Unit != &character.Unit {
					inner(aura, sim, spell, result)
				}
			}
		},
	}))
}
