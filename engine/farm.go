package main

import (
	"sync"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// farmMobID is the target id of the arena's farmed trash mob: an ordinary target, its level, armor and melee
// swings set by its own fields, that dies once it has taken its health in damage (its one input). The fight is
// a pull: it is cleared when the last farmed mob dies, and the bank's clear metric scores it from a clearRecord.
// The simulation still runs to the length it drew, with nothing left to hit or to hit back, so the per-fight
// values upstream reports (damage and damage taken per second) are over the drawn length, and Execute's phase
// follows that length, not the mobs' health.
const farmMobID int32 = 100200

func init() {
	core.AddPresetTarget(&core.PresetTarget{
		PathPrefix: "Arena",
		Config: &proto.Target{
			Id:      farmMobID,
			Name:    "Farmed mob",
			Level:   38,
			MobType: proto.MobType_MobTypeHumanoid,
			TargetInputs: []*proto.TargetInput{{Label: "Health", Tooltip: "The damage it takes to kill it",
				InputType: proto.InputType_Number, NumberValue: 4000}},
		},
		AI: func() core.TargetAI { return &farmMob{} },
	})
}

// clearRecord is one pull: when it was cleared (or, if it was not, the fight's drawn length), and the damage
// that went into the mobs' health, overkill left out.
type clearRecord struct {
	Seconds float64
	Damage  float64
	Cleared bool
}

// clearRecords holds every pull's record, keyed and ordered as fightRecords are.
var clearRecords = struct {
	sync.Mutex
	bySeed map[int64][]clearRecord
}{bySeed: map[int64][]clearRecord{}}

type farmMob struct {
	target   *core.Target
	health   float64
	taken    float64
	dying    bool
	recorded bool // On the encounter's first target only: whether this fight's record is written.
}

func (ai *farmMob) Initialize(target *core.Target, config *proto.Target) {
	ai.target = target
	ai.health = 4000
	if inputs := config.GetTargetInputs(); len(inputs) > 0 && inputs[0].GetNumberValue() > 0 {
		ai.health = inputs[0].GetNumberValue()
	}
	take := func(_ *core.Aura, sim *core.Simulation, _ *core.Spell, result *core.SpellResult) {
		ai.taken += result.Damage
		if ai.taken < ai.health || ai.dying {
			return
		}
		// The death waits for the hit to finish, so a spell striking several targets never loses one mid-strike.
		ai.dying = true
		sim.RunAfterCurrentEvent(func(sim *core.Simulation) {
			ai.target.Die(sim, 1)
			if len(sim.Encounter.ActiveTargets) == 0 {
				recordPull(sim, true)
			}
		})
	}
	core.MakePermanent(target.RegisterAura(core.Aura{
		Label:                 "Farmed mob health",
		OnSpellHitTaken:       take,
		OnPeriodicDamageTaken: take,
	}))
}

func (ai *farmMob) Reset(sim *core.Simulation) {
	ai.taken, ai.dying, ai.recorded = 0, false, false
	if !ai.target.IsEnabled() {
		ai.target.Enable(sim)
	}
	ai.target.AutoAttacks.RandomizeMeleeTiming(sim)
	if ai.target == sim.Encounter.AllTargets[0] {
		// A pull not cleared by the end of the fight is recorded there.
		sim.AddPendingAction(core.NewDelayedAction(core.DelayedActionOptions{
			DoAt:     sim.Duration,
			Priority: core.ActionPriorityLow,
			OnAction: func(sim *core.Simulation) { recordPull(sim, false) },
		}))
	}
}

func (ai *farmMob) ExecuteCustomRotation(sim *core.Simulation) {
	ai.target.ExtendGCDUntil(sim, sim.CurrentTime+core.BossGCD)
}

// recordPull writes the fight's clearRecord once, when the last farmed mob dies or the fight runs out.
func recordPull(sim *core.Simulation, cleared bool) {
	first, ok := sim.Encounter.AllTargets[0].AI.(*farmMob)
	if !ok || first.recorded {
		return
	}
	first.recorded = true
	damage := 0.0
	for _, target := range sim.Encounter.AllTargets {
		if mob, ok := target.AI.(*farmMob); ok {
			damage += min(mob.taken, mob.health)
		}
	}
	clearRecords.Lock()
	clearRecords.bySeed[sim.Options.RandomSeed] = append(clearRecords.bySeed[sim.Options.RandomSeed],
		clearRecord{Seconds: sim.CurrentTime.Seconds(), Damage: damage, Cleared: cleared})
	clearRecords.Unlock()
}

// takeClears removes and returns the pulls recorded for the given split seeds, in seed order.
func takeClears(seeds []int64) []clearRecord {
	clearRecords.Lock()
	defer clearRecords.Unlock()
	pulls := []clearRecord{}
	for _, seed := range seeds {
		pulls = append(pulls, clearRecords.bySeed[seed]...)
		delete(clearRecords.bySeed, seed)
	}
	return pulls
}

// pullTaken is each pull's damage taken net of the player's own healing and shielding (upstream's damage taken and
// healing per second times the fight's drawn length, since nothing hits the player after the clear; a solo player's
// healing all lands on itself, and overhealing is counted as healing), and the healing alone.
func pullTaken(result *proto.RaidSimResult, lengths []float64) (taken, healed []float64) {
	player := result.GetRaidMetrics().GetParties()[0].GetPlayers()[0]
	dtps, hps := player.GetDtps().GetAllValues(), player.GetHps().GetAllValues()
	taken, healed = make([]float64, len(lengths)), make([]float64, len(lengths))
	for i := range lengths {
		heal := 0.0
		if i < len(hps) {
			heal = hps[i]
		}
		taken[i] = max(0, dtps[i]-heal) * lengths[i]
		healed[i] = heal * lengths[i]
	}
	return taken, healed
}

// pullSummary is what a scenario's pulls averaged: the seconds to clear, the damage into the mobs' health, the
// damage taken net of healing, the healing, the share of pulls cleared within the fight's length and the share that
// would have killed the player.
func pullSummary(result *proto.RaidSimResult, pulls []clearRecord, lengths []float64, health float64) map[string]float64 {
	taken, healed := pullTaken(result, lengths)
	sum := map[string]float64{"seconds": 0, "damage": 0, "damage_taken": 0, "healing": 0, "cleared": 0, "deaths": 0}
	for i, pull := range pulls {
		sum["seconds"] += pull.Seconds
		sum["damage"] += pull.Damage
		sum["damage_taken"] += taken[i]
		sum["healing"] += healed[i]
		if pull.Cleared {
			sum["cleared"]++
		}
		if taken[i] >= health {
			sum["deaths"]++
		}
	}
	for key := range sum {
		sum[key] /= float64(max(len(pulls), 1))
	}
	sum["health"] = health
	return sum
}

// clearValues scores each pull as the damage that went into the mobs over the time it took to deal it and then
// rest back the damage taken (net of the player's healing, pullTaken) at restHPS health a second; a pull whose
// damage taken reaches health would have killed the player and scores 0.
func clearValues(result *proto.RaidSimResult, pulls []clearRecord, lengths []float64, health, restHPS float64) []float64 {
	taken, _ := pullTaken(result, lengths)
	values := make([]float64, len(pulls))
	for i, pull := range pulls {
		if taken[i] >= health || pull.Seconds <= 0 {
			continue
		}
		values[i] = pull.Damage / (pull.Seconds + taken[i]/restHPS)
	}
	return values
}
