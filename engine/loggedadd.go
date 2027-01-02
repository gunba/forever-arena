package main

import (
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// loggedAddID is the target id of an enemy that is in the player's reach for some stretches of the fight only, as raid
// logs show them: adds arrive, die and make room for others, and a second boss walks off and back. A bank's scenario lists
// the stretches of each place beside the first enemy (BankScenario.Adds).
//
// Every stretch is another enemy: the debuffs of the one before are gone. The raid does not get the kill, so nothing of
// the player's fires on it. What is left of a life can be read by an APL (Time Until Target Dies), which in the game is
// an estimate from the enemy's health.
const loggedAddID int32 = 100400

// stayJitter is how far each arrival and departure moves at random, so that no rotation can learn one fight's seconds by
// heart. The stretches also stretch with the fight's drawn length.
const stayJitter = 2 * time.Second

func init() {
	core.AddPresetTarget(&core.PresetTarget{
		PathPrefix: "Arena",
		Config:     &proto.Target{Id: loggedAddID, Name: "Enemy that comes and goes", Level: core.CharacterLevel + 3},
		AI:         func() core.TargetAI { return &loggedAdd{} },
	})
}

// stay is one stretch in reach: its start and end as shares of the fight's length, and whether the raid's debuffs are on
// the enemy. A stretch from 0 is there before the pull.
type stay struct {
	from, to float64
	debuffed bool
}

type loggedAdd struct {
	target *core.Target
	stays  []stay
	now    int // the stay that runs or comes next
	starts []time.Duration
	ends   []time.Duration
}

func stayInputs(stays [][3]float64) []*proto.TargetInput {
	inputs := []*proto.TargetInput{}
	for _, s := range stays {
		for _, v := range s {
			inputs = append(inputs, &proto.TargetInput{InputType: proto.InputType_Number, NumberValue: v})
		}
	}
	return inputs
}

func (ai *loggedAdd) Initialize(target *core.Target, config *proto.Target) {
	ai.target = target
	target.Schedule = ai
	for in := config.GetTargetInputs(); len(in) >= 3; in = in[3:] {
		ai.stays = append(ai.stays, stay{in[0].NumberValue, in[1].NumberValue, in[2].NumberValue != 0})
	}
	ai.starts, ai.ends = make([]time.Duration, len(ai.stays)), make([]time.Duration, len(ai.stays))
}

func (ai *loggedAdd) NextActiveAt(_ *core.Simulation) time.Duration {
	if ai.now < len(ai.stays) {
		return ai.starts[ai.now]
	}
	return core.NeverExpires
}

func (ai *loggedAdd) DiesAt(_ *core.Simulation) time.Duration {
	if ai.now < len(ai.stays) {
		return ai.ends[ai.now]
	}
	return core.NeverExpires
}

// Reset draws the fight's times. Each stay starts at least a second after the one before it ends, and lasts at least one.
func (ai *loggedAdd) Reset(sim *core.Simulation) {
	shift := func() time.Duration {
		return time.Duration((2*sim.RandomFloat("Logged adds") - 1) * float64(stayJitter))
	}
	at := func(share float64) time.Duration { return time.Duration(share * float64(sim.Duration)) }
	free := time.Duration(0)
	for i, s := range ai.stays {
		ai.starts[i] = 0
		if start, moved := at(s.from), shift(); s.from > 0 {
			ai.starts[i] = max(start+moved, free)
		}
		ai.ends[i] = core.NeverExpires
		if end, moved := at(s.to), shift(); s.to < 1 {
			ai.ends[i] = max(end+moved, ai.starts[i]+time.Second)
			free = ai.ends[i] + time.Second
		}
	}
	ai.now = 0
	if len(ai.stays) > 0 && ai.stays[0].from <= 0 {
		// It may have been gone at the end of the last fight.
		ai.target.Enable(sim)
		ai.settleIn(sim)
		return
	}
	ai.target.Disable(sim, true)
	ai.target.DisableRaidDebuffs(sim)
	ai.wait(sim)
}

// settleIn gives the enemy that has just come its debuffs and its end.
func (ai *loggedAdd) settleIn(sim *core.Simulation) {
	if sim.Log != nil {
		ai.target.Log(sim, "Came into reach")
	}
	sim.Encounter.ScheduleAddRaidDebuffs(sim, ai.target, ai.stays[ai.now].debuffed, 0, 0)
	if ai.ends[ai.now] < sim.Duration {
		sim.RunAt(ai.ends[ai.now], core.ActionPriorityDOT, func(sim *core.Simulation) {
			ai.target.Die(sim, 0)
			ai.target.DisableRaidDebuffs(sim)
			ai.now++
			ai.wait(sim)
		})
	}
}

func (ai *loggedAdd) wait(sim *core.Simulation) {
	if ai.now < len(ai.stays) && ai.starts[ai.now] < sim.Duration {
		sim.RunAt(ai.starts[ai.now], core.ActionPriorityDOT, func(sim *core.Simulation) {
			ai.target.Enable(sim)
			ai.settleIn(sim)
		})
	}
}

func (ai *loggedAdd) ExecuteCustomRotation(_ *core.Simulation) {}
