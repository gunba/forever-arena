package main

import (
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// pvpOpponentID is the target id of the arena's stand-in for an enemy player. Upstream's custom boss
// (encounters.DefaultTankAI) casts a binary spell that always hits, so no resistance touches it, and players
// strike it as they would a level-60 mob, with glancing blows and its blocks. The stand-in instead takes
// melee and ranged attacks as a player without a shield would (no glancing blows, no blocks, its own dodge
// and parry chances), and casts a spell that rolls a spell hit and a partial resist against the player's
// resistance. Its melee swings, when it has them, are the target's own auto attacks, as for any target.
const pvpOpponentID int32 = 100100

// pvpSchools maps the stand-in's spell school input to a school; 0 is no spell.
var pvpSchools = []core.SpellSchool{0, core.SpellSchoolArcane, core.SpellSchoolFire, core.SpellSchoolFrost,
	core.SpellSchoolHoly, core.SpellSchoolNature, core.SpellSchoolShadow}

func init() {
	core.AddPresetTarget(&core.PresetTarget{
		PathPrefix: "Arena",
		Config: &proto.Target{
			Id:           pvpOpponentID,
			Name:         "PvP opponent",
			Level:        60,
			MobType:      proto.MobType_MobTypeHumanoid,
			TargetInputs: pvpOpponentInputs(),
		},
		AI: func() core.TargetAI { return &pvpOpponent{} },
	})
}

func pvpOpponentInputs() []*proto.TargetInput {
	number := func(label, tooltip string, value float64) *proto.TargetInput {
		return &proto.TargetInput{Label: label, Tooltip: tooltip, InputType: proto.InputType_Number, NumberValue: value}
	}
	return []*proto.TargetInput{
		number("Spell school", "0 for no spell, then 1 Arcane, 2 Fire, 3 Frost, 4 Holy, 5 Nature, 6 Shadow", 0),
		number("Spell min damage", "", 0),
		number("Spell max damage", "", 0),
		number("Seconds between spells", "The first lands at a random time within the first interval", 2.5),
		number("Dodge %", "Its chance to dodge an attack from a player of its level with no weapon skill bonus", 5),
		number("Parry %", "Its chance to parry such an attack; 0 for classes that cannot parry", 5),
	}
}

type pvpOpponent struct {
	target *core.Target
	spell  *core.Spell
	period time.Duration
	dodge  float64
	parry  float64
}

func (ai *pvpOpponent) Initialize(target *core.Target, config *proto.Target) {
	ai.target = target
	inputs := config.GetTargetInputs()
	input := func(i int, fallback float64) float64 {
		if i < len(inputs) {
			return inputs[i].GetNumberValue()
		}
		return fallback
	}
	ai.dodge = input(4, 5) / 100
	ai.parry = input(5, 5) / 100
	target.RegisterResetEffect(func(sim *core.Simulation) {
		// The raid resets after the targets and may rebuild the attack tables (an item swap's reset), as a
		// pre-pull swap may later, so the tables are set again when the fight starts.
		for _, at := range []time.Duration{sim.CurrentTime, 0} {
			sim.AddPendingAction(core.NewDelayedAction(core.DelayedActionOptions{
				DoAt:     max(at, sim.CurrentTime),
				Priority: core.ActionPriorityPrePull + 1,
				OnAction: func(sim *core.Simulation) { setPvPAttackTables(target.Env) },
			}))
		}
	})

	school := int(input(0, 0))
	if school <= 0 || school >= len(pvpSchools) {
		return
	}
	low, high := input(1, 0), input(2, 0)
	ai.period = core.DurationFromSeconds(max(input(3, 2.5), 0.1))
	ai.spell = target.RegisterSpell(core.SpellConfig{
		ActionID:         core.ActionID{SpellID: 18282}.WithTag(pvpOpponentID),
		SpellSchool:      pvpSchools[school],
		DefenseType:      core.DefenseTypeMagic,
		ProcMask:         core.ProcMaskSpellDamage,
		DamageMultiplier: 1,
		ApplyEffects: func(sim *core.Simulation, victim *core.Unit, spell *core.Spell) {
			spell.CalcAndDealDamage(sim, victim, sim.RollWithLabel(low, high, "PvP opponent spell"), spell.OutcomeMagicHit)
		},
	})
	target.RegisterResetEffect(func(sim *core.Simulation) {
		core.StartPeriodicAction(sim, core.PeriodicActionOptions{
			Period:         ai.period,
			FirstTickAfter: core.DurationFromSeconds(sim.RandomFloat("PvP opponent spell timing") * ai.period.Seconds()),
			OnAction: func(sim *core.Simulation) {
				if ai.target.IsEnabled() {
					ai.spell.Cast(sim, ai.victim())
				}
			},
		})
	})
}

// victim is the unit the stand-in fights: its current target, else the first player.
func (ai *pvpOpponent) victim() *core.Unit {
	if ai.target.CurrentTarget != nil {
		return ai.target.CurrentTarget
	}
	return &ai.target.Env.Raid.Parties[0].Players[0].GetCharacter().Unit
}

func (ai *pvpOpponent) Reset(sim *core.Simulation) {
	ai.target.AutoAttacks.RandomizeMeleeTiming(sim)
}

func (ai *pvpOpponent) ExecuteCustomRotation(sim *core.Simulation) {
	ai.target.ExtendGCDUntil(sim, sim.CurrentTime+core.BossGCD)
}

// setPvPAttackTables rebuilds every player's attack tables from their weapons and then gives those against
// each stand-in its chances: its dodge and parry in place of a level-60 mob's 5% (weapon skill still moving
// them), and no glancing blows or blocks. A weapon swapped mid-fight rebuilds the tables and puts the mob's
// chances back for the rest of that fight.
func setPvPAttackTables(env *core.Environment) {
	for _, party := range env.Raid.Parties {
		for _, player := range party.Players {
			character := player.GetCharacter()
			character.UpdateAttackTableWeapons()
			for _, target := range env.Encounter.AllTargets {
				ai, ok := target.AI.(*pvpOpponent)
				if !ok {
					continue
				}
				table := character.AttackTables[target.UnitIndex]
				for _, hand := range []*core.AttackTableHand{&table.MH, &table.OH, &table.Ranged} {
					hand.BaseDodgeChance = max(0, hand.BaseDodgeChance+ai.dodge-0.05)
					hand.BaseParryChance = max(0, hand.BaseParryChance+ai.parry-0.05)
					hand.BaseBlockChance = 0
					hand.BaseGlanceChance = 0
				}
			}
		}
	}
}
