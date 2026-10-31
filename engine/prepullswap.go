package main

import (
	"github.com/wowsims/forever/sim/core"
)

// prepullSwapsRefreshAutoAttacks gives the auto attacks the weapons worn at the pull. Upstream's
// ItemSwap.swapItem changes the equipment and stats before the pull but returns before it hands the new
// weapons to the auto attacks, so after a pre-pull weapon swap they kept the old weapons' damage and speed
// for the whole fight. At the encounter's start, after every pre-pull swap, the auto attacks take the worn
// weapons; the first off-hand swing keeps the time the old weapon's speed set.
func prepullSwapsRefreshAutoAttacks(character *core.Character) {
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Pre-pull Swaps Refresh Auto Attacks",
		OnEncounterStart: func(_ *core.Aura, _ *core.Simulation) {
			aa := &character.AutoAttacks
			if aa.AutoSwingMelee {
				if mh := character.WeaponFromMainHand(); *aa.MH() != mh {
					aa.SetMH(mh)
				}
				if oh := character.WeaponFromOffHand(); *aa.OH() != oh {
					aa.SetOH(oh)
					aa.IsDualWielding = oh.SwingSpeed != 0
				}
			}
			if aa.AutoSwingRanged && character.Ranged() != nil {
				if ranged := character.WeaponFromRanged(); *aa.Ranged() != ranged {
					aa.SetRanged(ranged)
				}
			}
		},
	}))
}
