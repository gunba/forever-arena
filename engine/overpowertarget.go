package main

import (
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/warrior"
)

// overpowerSpellID is the Overpower rank upstream registers (sim/warrior/overpower.go).
const overpowerSpellID = 11585

// overpowerOnDodgingTarget lets Overpower be cast only on the enemy that opened its window. Upstream opens the window
// as one aura on the warrior whichever enemy did, so on packs a dodge by another target against Whirlwind or Cleave
// lets the warrior Overpower its main target. In the game the dodge gives a combo point on the enemy that dodged
// (spell 1282733), which Overpower spends, and players report Overpower usable only on that enemy
// (https://us.forums.blizzard.com/en/wow/t/overpower-invalid-target/305742). Bloodthrill opens the same window from
// a main-hand swing, Heroic Strike or Cleave that hits an enemy with Rend on it, so its enemy is the one hit. The
// later of the two holds the window, as a combo point generated on a new target does. When a Cleave hits several
// enemies with Rend, the last one hit is taken for the one that rolled Bloodthrill.
func overpowerOnDodgingTarget(war *warrior.Warrior) {
	var dodger, thrilled *core.Unit
	var dodgedAt time.Duration
	war.RegisterResetEffect(func(*core.Simulation) {
		dodger, thrilled, dodgedAt = nil, nil, core.NeverExpires
	})
	war.MakeProcTriggerAura(core.ProcTrigger{
		Name:               "Overpower Dodging Target",
		Callback:           core.CallbackOnSpellHitDealt,
		ProcMask:           core.ProcMaskMelee,
		Outcome:            core.OutcomeDodge,
		TriggerImmediately: true,
		Handler: func(sim *core.Simulation, _ *core.Spell, result *core.SpellResult) {
			dodger, dodgedAt = result.Target, sim.CurrentTime
		},
	})
	if war.Talents.Bloodthrill > 0 {
		war.MakeProcTriggerAura(core.ProcTrigger{
			Name:               "Overpower Bloodthrill Target",
			Callback:           core.CallbackOnSpellHitDealt,
			Outcome:            core.OutcomeLanded,
			TriggerImmediately: true,
			Handler: func(_ *core.Simulation, spell *core.Spell, result *core.SpellResult) {
				if (spell.ProcMask.Matches(core.ProcMaskMeleeMHAuto) || swingQueueSpells[spell.SpellID]) &&
					war.Rend.Dot(result.Target).IsActive() {
					thrilled = result.Target
				}
			},
		})
	}
	war.OnSpellRegistered(func(spell *core.Spell) {
		if spell.SpellID != overpowerSpellID || spell.ActionID.Tag != 0 {
			return
		}
		inner := spell.ExtraCastCondition
		spell.ExtraCastCondition = func(sim *core.Simulation, target *core.Unit) bool {
			if inner != nil && !inner(sim, target) {
				return false
			}
			// Only a dodge starts the window at the moment of the hit; Bloodthrill's follows a spell batch later.
			if openedAt := war.OverpowerAura.ExpiresAt() - war.OverpowerAura.Duration; openedAt != dodgedAt {
				return target == thrilled
			}
			return target == dodger
		}
	})
}

// swingQueueSpells are the ranks of Heroic Strike and Cleave, which replace a main-hand swing.
var swingQueueSpells = map[int32]bool{
	78: true, 284: true, 285: true, 1608: true, 11564: true, 11565: true, 11566: true, 11567: true, 25286: true,
	845: true, 7369: true, 11608: true, 11609: true, 20569: true,
}
