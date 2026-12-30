package main

import (
	"github.com/wowsims/forever/sim/core"
)

// offHandCritRage gives an off-hand white crit its real rage. Dual Wield Specialization raises the rage of off-hand
// swings, and upstream's crit doubles the raised amount (upstream EV-0053, measured without the talent). In the game a
// crit doubles only the untalented share, so at 5 points a crit gives 1.67 times a plain hit. In a Hyjal Summit log of
// 30 Dec 2026, the rage fields of three warriors with the talent read, plain and crit:
//
//	Flurry Axe           4.0   6.6 to 6.9    (upstream 3.9 and 7.8)
//	Persuader            7.5  12.4 to 12.6   (upstream 7.3 and 14.5)
//	Sacred Glade Talwar  6.0   9.9 to 10.0
//
// Their main-hand crits gave twice a plain hit, as upstream has it.
func offHandCritRage(character *core.Character, talentPoints int32) {
	if talentPoints == 0 {
		return
	}
	talented := 1 + 0.1*float64(talentPoints)
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Off-Hand Crit Rage",
		OnInit: func(_ *core.Aura, _ *core.Simulation) {
			bar := character.GetAura("RageBar")
			inner := bar.OnSpellHitDealt
			bar.OnSpellHitDealt = func(aura *core.Aura, sim *core.Simulation, spell *core.Spell, result *core.SpellResult) {
				if spell.ProcMask == core.ProcMaskMeleeOHAuto && result.DidCrit() {
					character.SetOffHandRageMultiplier((1 + talented) / 2)
					inner(aura, sim, spell, result)
					character.SetOffHandRageMultiplier(talented)
					return
				}
				inner(aura, sim, spell, result)
			}
		},
	}))
}
