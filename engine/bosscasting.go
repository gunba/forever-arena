package main

import (
	"time"

	"github.com/wowsims/forever/sim/core"
)

const (
	bossCastPeriod = 9 * time.Second
	bossCastTime   = 2500 * time.Millisecond
)

// castingBossesDodgeNothing takes a raid boss's dodges away for bossCastTime out of every bossCastPeriod. In the game
// an enemy cannot dodge, parry or block while it casts: in a Hyjal Summit log of 30 Dec 2026, three warriors' 1,017
// melee attacks on casting bosses met no dodge or parry, against 194 dodges of 5,092 on the same bosses between casts.
// Upstream's targets never cast, so they dodge at the full 6.5% for the whole fight. Over 75,273 attacks by those
// warriors on 23 Hyjal, Barrow Deeps and Onyxia bosses, 4.05% were dodged where upstream's rate less their expertise is
// 5.6%, so the share of the fight without dodges is set to 28%. Real bosses differ, from none of the fight to about
// half. The windows start at a random point so that no rotation can plan around them. Only the attacker's side is
// changed, so a boss's parries and blocks against a tank stay upstream's.
func castingBossesDodgeNothing(character *core.Character) {
	character.RegisterResetEffect(func(sim *core.Simulation) {
		if sim.Encounter.ActiveTargetUnits[0].Level != core.CharacterLevel+3 {
			return
		}
		var begin, end func(*core.Simulation)
		at := func(when time.Duration, action func(*core.Simulation)) {
			sim.AddPendingAction(core.NewDelayedAction(core.DelayedActionOptions{DoAt: when, OnAction: action}))
		}
		begin = func(sim *core.Simulation) {
			character.PseudoStats.DodgeReduction++
			at(sim.CurrentTime+bossCastTime, end)
		}
		end = func(sim *core.Simulation) {
			character.PseudoStats.DodgeReduction--
			at(sim.CurrentTime+bossCastPeriod-bossCastTime, begin)
		}
		at(time.Duration(sim.RandomFloat("Boss Casting")*float64(bossCastPeriod)), begin)
	})
}
