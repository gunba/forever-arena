package main

import (
	"github.com/wowsims/forever/sim/core"
)

// ravagerSpinID is the spin Ravager's proc casts (upstream sim/common/forever/items_weapons.go).
const ravagerSpinID = 9632

// ravagerSpinStopsSwings keeps the wearer's melee swings off for the whole of Ravager's spin. Upstream means the
// spin to stop auto attacks ("for its 9 s the wearer swings no auto attack and casts nothing") but only moves the
// next swing to the spin's end (AutoAttacks.PauseMeleeBy), and a haste change during the spin reschedules the swing
// from the weapon's speed, so white swings, and the Heroic Strikes and Cleaves queued on them, land during it.
// The spin's casts are not touched.
func ravagerSpinStopsSwings(character *core.Character) {
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Ravager Spin Stops Swings",
		OnInit: func(_ *core.Aura, _ *core.Simulation) {
			for _, spell := range character.Spellbook {
				if spell.SpellID != ravagerSpinID || spell.AOEDot() == nil {
					continue
				}
				spell.AOEDot().ApplyOnGain(func(_ *core.Aura, sim *core.Simulation) {
					character.AutoAttacks.CancelMeleeSwing(sim)
				}).ApplyOnExpire(func(_ *core.Aura, sim *core.Simulation) {
					character.AutoAttacks.EnableMeleeSwing(sim)
				})
			}
		},
	}))
}
