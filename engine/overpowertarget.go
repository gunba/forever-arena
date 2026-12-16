package main

import (
	"github.com/wowsims/forever/sim/core"
)

// overpowerSpellID is the Overpower rank upstream registers (sim/warrior/overpower.go).
const overpowerSpellID = 11585

// overpowerOnDodgingTarget lets Overpower be cast only on the enemy whose dodge opened its window. Upstream opens the
// window as one aura on the warrior whichever enemy dodged, so on packs a dodge by another target against Whirlwind
// or Cleave lets the warrior Overpower its main target. In the game the dodge gives a combo point on the enemy that
// dodged (spell 1282733), which Overpower spends, and players report Overpower usable only on that enemy
// (https://us.forums.blizzard.com/en/wow/t/overpower-invalid-target/305742). A later dodge moves the window to its
// enemy, as a combo point generated on a new target does.
func overpowerOnDodgingTarget(character *core.Character) {
	var dodger *core.Unit
	character.RegisterResetEffect(func(*core.Simulation) {
		dodger = nil
	})
	character.MakeProcTriggerAura(core.ProcTrigger{
		Name:               "Overpower Dodging Target",
		Callback:           core.CallbackOnSpellHitDealt,
		ProcMask:           core.ProcMaskMelee,
		Outcome:            core.OutcomeDodge,
		TriggerImmediately: true,
		Handler: func(_ *core.Simulation, _ *core.Spell, result *core.SpellResult) {
			dodger = result.Target
		},
	})
	character.OnSpellRegistered(func(spell *core.Spell) {
		if spell.SpellID != overpowerSpellID || spell.ActionID.Tag != 0 {
			return
		}
		inner := spell.ExtraCastCondition
		spell.ExtraCastCondition = func(sim *core.Simulation, target *core.Unit) bool {
			return target == dodger && (inner == nil || inner(sim, target))
		}
	})
}
