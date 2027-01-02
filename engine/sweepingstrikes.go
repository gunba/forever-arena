package main

import (
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/warrior"
)

const (
	whirlwindSpellID    = 1680
	whirlwindMaxTargets = 4
	// sweepingCopySpellID is Sweeping Strikes' copy of a hit, sweepingOffHandSpellID the strike that Whirlwind's off hand
	// brings; 26654 is the main hand's.
	sweepingCopySpellID    = 12723
	sweepingOffHandSpellID = 462890
)

// sweepingStrikesCopyOnce keeps Dual Wield Specialization off Sweeping Strikes' copies. Upstream marks the copy as a hit of
// either hand, so the talent's off-hand bonus raises every copy, of main-hand hits too, by 25% at 5 points. In the game the
// copy is the hit itself on the second target's armor, and bonuses that need a weapon do not count again (upstream EV-0182).
// In a raid log of a warrior with 4 points and a weapon in each hand (report 4LnyTrwZfFhjCc1m, December 2026), 79 copies of
// swings, Cleave, Mortal Strike, Spearing Strike, Windfury and others were 1.02 times their hits before armor, where the
// bonus would make them 1.20 times.
func sweepingStrikesCopyOnce(war *warrior.Warrior) {
	war.OnSpellRegistered(func(spell *core.Spell) {
		if spell.SpellID == sweepingCopySpellID && spell.ActionID.Tag == 0 && spell.ProcMask == core.ProcMaskMeleeSpecial {
			spell.ProcMask = core.ProcMaskMeleeMHSpecial
		}
	})
}

// offHandSweepingStrikes gives a dual wielder's Whirlwind its off-hand Sweeping Strikes strikes. In the game each of
// Whirlwind's off-hand strikes, landed or not, brings one and uses a charge, after the one strike the main hand brings, so
// one Whirlwind among four enemies uses all five charges. Upstream leaves them out (EV-0216, which has this rule from 59
// casts). In the 58 such casts of six warriors in EV-0216's reports, a strike's damage before armor was 0.96 to 1.00 times
// that of Whirlwind's own off-hand strike. It rolls a crit and is never avoided. As with upstream's main-hand strike, it is
// taken to start no Flurry, and only the procs of its own weapon hear it.
func offHandSweepingStrikes(war *warrior.Warrior) {
	if !war.Talents.SweepingStrikes {
		return
	}
	war.OnSpellRegistered(func(whirlwind *core.Spell) {
		if whirlwind.SpellID != whirlwindSpellID || whirlwind.ActionID.Tag != int32(proto.ItemSlot_ItemSlotOffHand) {
			return
		}
		strike := war.RegisterSpell(core.SpellConfig{
			ActionID:         core.ActionID{SpellID: sweepingOffHandSpellID},
			ClassFlags:       warrior.SpellFlagsSweepingStrikes,
			SpellSchool:      core.SpellSchoolPhysical,
			DefenseType:      core.DefenseTypeMelee,
			ProcMask:         core.ProcMaskMeleeOHSpecial,
			Flags:            core.SpellFlagMeleeMetrics | core.SpellFlagPassiveSpell | core.SpellFlagNoOnCastComplete,
			DamageMultiplier: 1,
			ThreatMultiplier: 1,
			ApplyEffects: func(sim *core.Simulation, target *core.Unit, spell *core.Spell) {
				baseDamage := spell.Unit.OHNormalizedWeaponDamage(sim, spell.MeleeAttackPower(target))
				spell.CalcAndDealDamage(sim, target, baseDamage, spell.OutcomeMeleeSpecialCritOnly)
			},
		})
		inner := whirlwind.ApplyEffects
		whirlwind.ApplyEffects = func(sim *core.Simulation, target *core.Unit, spell *core.Spell) {
			inner(sim, target, spell)
			enemies := war.Env.ActiveTargetCount()
			if enemies < 2 || !war.SweepingStrikesAura.IsActive() {
				return
			}
			// Upstream tells the strikes of Sweeping Strikes from other hits by this field: they are not copied in turn
			// and start no Flurry.
			mainHand := war.SweepingStrikesNormalizedAttack
			war.SweepingStrikesNormalizedAttack = strike
			for range min(whirlwindMaxTargets, int(enemies)) {
				if war.SweepingStrikesAura.GetStacks() == 0 {
					break
				}
				target = war.Env.NextActiveTargetUnit(target)
				strike.Cast(sim, target)
				war.SweepingStrikesAura.RemoveStack(sim)
			}
			war.SweepingStrikesNormalizedAttack = mainHand
		}
	})
}
