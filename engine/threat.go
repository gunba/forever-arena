package main

import (
	"sync"

	"github.com/wowsims/forever/sim/core"
)

// fightRecord is what the bank keeps of one fight beyond upstream's per-fight values: the first player's threat
// per second on each enemy target, and whether its health reached 0 (upstream's chance-of-death tracking, which
// lets the fight run on).
type fightRecord struct {
	Threat []float64
	Died   bool
}

// fightRecords holds a record of every fight the bank runs. Fights are keyed by the starting seed of the split
// request that ran them and kept in their order, so the bank can line them up with the simulator's own
// per-fight values.
var fightRecords = struct {
	sync.Mutex
	bySeed map[int64][]fightRecord
}{bySeed: map[int64][]fightRecord{}}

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
			fightRecords.Lock()
			fightRecords.bySeed[sim.Options.RandomSeed] = append(fightRecords.bySeed[sim.Options.RandomSeed],
				fightRecord{Threat: values, Died: character.Unit.Metrics.Died})
			fightRecords.Unlock()
		},
	}))
}

// takeFights removes and returns the fights recorded for the given split seeds, in seed order, and drops the
// pulls recorded for them (a caller that scores pulls takes them first, with takeClears).
func takeFights(seeds []int64) []fightRecord {
	takeClears(seeds)
	fightRecords.Lock()
	defer fightRecords.Unlock()
	fights := []fightRecord{}
	for _, seed := range seeds {
		fights = append(fights, fightRecords.bySeed[seed]...)
		delete(fightRecords.bySeed, seed)
	}
	return fights
}
