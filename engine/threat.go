package main

import (
	"sync"

	"github.com/wowsims/forever/sim/core"
)

// fightTargetThreat holds, for every fight the bank runs, the threat per second the first player put on each
// enemy target. Fights are keyed by the starting seed of the split request that ran them and kept in their
// order, so the bank can line them up with the simulator's own per-fight values.
var fightTargetThreat = struct {
	sync.Mutex
	bySeed map[int64][][]float64
}{bySeed: map[int64][][]float64{}}

// recordTargetThreat makes the character report its threat on each enemy target at the end of every fight.
// Upstream keeps only the total over all targets per fight; a tank holding a pack needs the least-threatened
// one. A permanent aura's OnExpire runs while the iteration's spell metrics still hold that fight's values (the
// unit's auras end before its metrics are folded into the totals and cleared), and summing the same per-target
// spell metrics the upstream aggregator sums gives a total equal to its threat.
func recordTargetThreat(character *core.Character) {
	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Arena Threat By Target",
		OnExpire: func(_ *core.Aura, sim *core.Simulation) {
			threat := map[*core.Unit]float64{}
			add := func(unit *core.Unit) {
				for _, spell := range unit.Spellbook {
					for i, metrics := range spell.SpellMetrics {
						if defender := unit.AttackTables[i].Defender; unit.IsOpponent(defender) {
							threat[defender] += metrics.TotalThreat
						}
					}
				}
			}
			add(&character.Unit)
			for _, pet := range character.Pets {
				add(&pet.Unit)
			}
			seconds := sim.Duration.Seconds()
			values := make([]float64, len(sim.Encounter.AllTargetUnits))
			for i, target := range sim.Encounter.AllTargetUnits {
				values[i] = threat[target] / seconds
			}
			fightTargetThreat.Lock()
			fightTargetThreat.bySeed[sim.Options.RandomSeed] = append(fightTargetThreat.bySeed[sim.Options.RandomSeed], values)
			fightTargetThreat.Unlock()
		},
	}))
}

// takeTargetThreat removes and returns the fights recorded for the given split seeds, in seed order.
func takeTargetThreat(seeds []int64) [][]float64 {
	fightTargetThreat.Lock()
	defer fightTargetThreat.Unlock()
	fights := [][]float64{}
	for _, seed := range seeds {
		fights = append(fights, fightTargetThreat.bySeed[seed]...)
		delete(fightTargetThreat.bySeed, seed)
	}
	return fights
}
