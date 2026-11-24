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
//
// A kill is credited (target.Die's kill roll, which stands for the game's check that the kill yields experience or
// honor, as Victory Rush and other killing-blow effects need) only for a mob above the gray level of a
// level-60 player: one of level 51 or below is gray and credits none.
const farmMobID int32 = 100200

// grayLevel is the highest level of a mob that gives a player of the given level no experience (classic's
// formula).
func grayLevel(level int32) int32 {
	switch {
	case level <= 5:
		return 0
	case level <= 39:
		return level - 5 - level/10
	case level <= 59:
		return level - 1 - level/5
	}
	return level - 9
}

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

// clearRecord is one pull: when it was cleared (or, if it was not, the fight's drawn length), the damage that
// went into the mobs' health, overkill left out, the health the player had lost by then, the most it was
// missing at any point (Deepest, at least Lost) and whether its health reached 0 on the way. The player's
// health is upstream's health bar: damage taken comes off it, healing goes back on up to the maximum
// (overhealing is lost), and health costs such as Reckless Swings' come off too.
//
// Deepest is read whenever a mob hits the player or the player's damage lands on a mob, and at the end, so a
// health cost followed by healing before either is missed.
type clearRecord struct {
	Seconds float64
	Damage  float64
	Lost    float64
	Deepest float64
	Cleared bool
	Died    bool
}

// clearRecords holds every pull's record, keyed and ordered as fightRecords are.
var clearRecords = struct {
	sync.Mutex
	bySeed map[int64][]clearRecord
}{bySeed: map[int64][]clearRecord{}}

type farmMob struct {
	target    *core.Target
	health    float64
	killShare float64
	taken     float64
	dying     bool
	recorded  bool    // On the encounter's first target only: whether this fight's record is written.
	deepest   float64 // On the encounter's first target only: the most health the player has been missing.
}

// noteHealth raises the pull's deepest health deficit to the player's current one, less the given damage about
// to come off its health.
func noteHealth(sim *core.Simulation, damage float64) {
	first, ok := sim.Encounter.AllTargets[0].AI.(*farmMob)
	if !ok {
		return
	}
	player := sim.Raid.Parties[0].Players[0].GetCharacter()
	first.deepest = max(first.deepest, player.MaxHealth()-max(player.CurrentHealth()-damage, 0))
}

func (ai *farmMob) Initialize(target *core.Target, config *proto.Target) {
	ai.target = target
	if target.Level > grayLevel(core.CharacterLevel) {
		ai.killShare = 1
	}
	ai.health = 4000
	if inputs := config.GetTargetInputs(); len(inputs) > 0 && inputs[0].GetNumberValue() > 0 {
		ai.health = inputs[0].GetNumberValue()
	}
	take := func(_ *core.Aura, sim *core.Simulation, _ *core.Spell, result *core.SpellResult) {
		noteHealth(sim, 0)
		ai.taken += result.Damage
		if ai.taken < ai.health || ai.dying {
			return
		}
		// The death waits for the hit to finish, so a spell striking several targets never loses one mid-strike.
		ai.dying = true
		sim.RunAfterCurrentEvent(func(sim *core.Simulation) {
			ai.target.Die(sim, ai.killShare)
			if len(sim.Encounter.ActiveTargets) == 0 {
				recordPull(sim, true)
			}
		})
	}
	core.MakePermanent(target.RegisterAura(core.Aura{
		Label:                 "Farmed mob health",
		OnSpellHitTaken:       take,
		OnPeriodicDamageTaken: take,
		// A mob's hit is dealt before the player takes it, so its damage is still on the health bar.
		OnSpellHitDealt: func(_ *core.Aura, sim *core.Simulation, _ *core.Spell, result *core.SpellResult) {
			if result.Damage > 0 {
				noteHealth(sim, result.Damage)
			}
		},
	}))
}

func (ai *farmMob) Reset(sim *core.Simulation) {
	ai.taken, ai.dying, ai.recorded, ai.deepest = 0, false, false, 0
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
	player := sim.Raid.Parties[0].Players[0].GetCharacter()
	lost := player.MaxHealth() - player.CurrentHealth()
	record := clearRecord{Seconds: sim.CurrentTime.Seconds(), Damage: damage, Cleared: cleared,
		Lost: lost, Deepest: max(first.deepest, lost), Died: player.Metrics.Died}
	clearRecords.Lock()
	clearRecords.bySeed[sim.Options.RandomSeed] = append(clearRecords.bySeed[sim.Options.RandomSeed], record)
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

// pullSummary is what a scenario's pulls averaged: the seconds to clear, the damage into the mobs' health, the
// health lost by the clear, the most health missing at any point, the damage taken and the healing (upstream's per-second values times the fight's drawn
// length, since nothing hits the player after the clear; overhealing included), the share of pulls cleared within
// the fight's length and the share in which the player's health reached 0.
func pullSummary(result *proto.RaidSimResult, pulls []clearRecord, lengths []float64, health float64) map[string]float64 {
	player := result.GetRaidMetrics().GetParties()[0].GetPlayers()[0]
	dtps, hps := player.GetDtps().GetAllValues(), player.GetHps().GetAllValues()
	sum := map[string]float64{"seconds": 0, "damage": 0, "health_lost": 0, "deepest": 0, "damage_taken": 0, "healing": 0, "cleared": 0, "deaths": 0}
	for i, pull := range pulls {
		sum["seconds"] += pull.Seconds
		sum["damage"] += pull.Damage
		sum["health_lost"] += pull.Lost
		sum["deepest"] += pull.Deepest
		sum["damage_taken"] += dtps[i] * lengths[i]
		if i < len(hps) {
			sum["healing"] += hps[i] * lengths[i]
		}
		if pull.Cleared {
			sum["cleared"]++
		}
		if pull.Died {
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
// eat back the health lost at restHPS health a second; a pull in which the player's health reached 0 scores 0.
// With lowPoint the eating counts the most health the pull ever had missing rather than what was missing at its
// end, so health kept through the pull counts as health kept for the next one: a margin against what the
// simulation leaves out, such as a patrol joining.
func clearValues(pulls []clearRecord, restHPS float64, lowPoint bool) []float64 {
	values := make([]float64, len(pulls))
	for i, pull := range pulls {
		if pull.Died || pull.Seconds <= 0 {
			continue
		}
		lost := pull.Lost
		if lowPoint {
			lost = pull.Deepest
		}
		values[i] = pull.Damage / (pull.Seconds + lost/restHPS)
	}
	return values
}
