package main

import (
	"github.com/wowsims/forever/sim/common"
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/druid/balance"
	"github.com/wowsims/forever/sim/druid/feralbear"
	"github.com/wowsims/forever/sim/druid/feralcat"
	restoDruid "github.com/wowsims/forever/sim/druid/restoration"
	_ "github.com/wowsims/forever/sim/encounters"
	"github.com/wowsims/forever/sim/hunter"
	"github.com/wowsims/forever/sim/mage"
	holyPaladin "github.com/wowsims/forever/sim/paladin/holy"
	protPaladin "github.com/wowsims/forever/sim/paladin/protection"
	"github.com/wowsims/forever/sim/paladin/retribution"
	"github.com/wowsims/forever/sim/priest"
	healerPriest "github.com/wowsims/forever/sim/priest/healer"
	"github.com/wowsims/forever/sim/rogue"
	"github.com/wowsims/forever/sim/shaman/elemental"
	"github.com/wowsims/forever/sim/shaman/enhancement"
	restoShaman "github.com/wowsims/forever/sim/shaman/restoration"
	"github.com/wowsims/forever/sim/warlock"
	DpsWarrior "github.com/wowsims/forever/sim/warrior/dps"
	protWarrior "github.com/wowsims/forever/sim/warrior/protection"
)

// registerAll is upstream's sim.RegisterAll (sim/register_all.go), except that DPS warriors are built by a
// factory that keeps them in combat while Bloodrage runs (bloodrageKeepsInCombat); rogues and DPS
// warriors also give their auto attacks the weapons a pre-pull swap equips (prepullSwapsRefreshAutoAttacks),
// and the two tanks, protection warriors and paladins, record their threat on each target (recordTargetThreat);
// warriors and protection paladins get Deathbone Guardian's 5-piece bonus upstream leaves out (deathboneExpertise);
// warriors and hunters stop swinging for the whole of Ravager's spin (ravagerSpinStopsSwings); warriors may
// Overpower only the enemy that opened its window (overpowerOnDodgingTarget), their own damage starts no Enrage
// (enrageIgnoresOwnDamage), and their off-hand crits give the rage measured in game (offHandCritRage). Raid bosses
// dodge warriors, rogues and cats no more often than in game, where they spend part of the fight casting
// (castingBossesDodgeNothing).
// Upstream
// panics on a second factory for a spec, so the list is repeated here rather than amended;
// tools/update-upstream.sh shows any change to upstream's list.
func registerAll() {
	balance.RegisterBalanceDruid()
	core.RegisterAgentFactory(
		proto.Player_FeralCatDruid{},
		proto.Spec_SpecFeralCatDruid,
		func(character *core.Character, options *proto.Player, _ *proto.Raid) core.Agent {
			agent := feralcat.NewFeralCatDruid(character, options)
			castingBossesDodgeNothing(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_FeralCatDruid)
			if !ok {
				panic("Invalid spec value for Feral Druid!")
			}
			player.Spec = playerSpec
		},
	)
	feralbear.RegisterFeralBearDruid()
	restoDruid.RegisterRestorationDruid()

	core.RegisterAgentFactory(
		proto.Player_Hunter{},
		proto.Spec_SpecHunter,
		func(character *core.Character, options *proto.Player, raid *proto.Raid) core.Agent {
			agent := hunter.NewHunter(character, options, options.GetHunter().Options.ClassOptions, raid)
			ravagerSpinStopsSwings(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_Hunter)
			if !ok {
				panic("Invalid spec value for Hunter!")
			}
			player.Spec = playerSpec
		},
	)

	mage.RegisterMage()

	holyPaladin.RegisterHolyPaladin()
	core.RegisterAgentFactory(
		proto.Player_ProtectionPaladin{},
		proto.Spec_SpecProtectionPaladin,
		func(character *core.Character, options *proto.Player, _ *proto.Raid) core.Agent {
			agent := protPaladin.NewProtectionPaladin(character, options)
			recordTargetThreat(agent.GetCharacter())
			deathboneExpertise(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_ProtectionPaladin)
			if !ok {
				panic("Invalid spec value for Protection Paladin!")
			}
			player.Spec = playerSpec
		},
	)
	retribution.RegisterRetributionPaladin()

	priest.RegisterPriest()
	healerPriest.RegisterHealerPriest()

	core.RegisterAgentFactory(
		proto.Player_Rogue{},
		proto.Spec_SpecRogue,
		func(character *core.Character, options *proto.Player, _ *proto.Raid) core.Agent {
			agent := rogue.NewRogue(character, options, options.TalentsString)
			// The agent holds its own copy of the character.
			prepullSwapsRefreshAutoAttacks(agent.GetCharacter())
			castingBossesDodgeNothing(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_Rogue)
			if !ok {
				panic("Invalid spec value for Combat Rogue!")
			}
			player.Spec = playerSpec
		},
	)

	elemental.RegisterElementalShaman()
	enhancement.RegisterEnhancementShaman()
	restoShaman.RegisterRestorationShaman()

	warlock.RegisterWarlock()

	core.RegisterAgentFactory(
		proto.Player_DpsWarrior{},
		proto.Spec_SpecDpsWarrior,
		func(character *core.Character, options *proto.Player, _ *proto.Raid) core.Agent {
			agent := DpsWarrior.NewDpsWarrior(character, options)
			overpowerOnDodgingTarget(agent.Warrior)
			enrageIgnoresOwnDamage(agent.GetCharacter())
			offHandCritRage(agent.GetCharacter(), agent.Talents.DualWieldSpecialization)
			castingBossesDodgeNothing(agent.GetCharacter())
			bloodrageKeepsInCombat(agent.GetCharacter())
			prepullSwapsRefreshAutoAttacks(agent.GetCharacter())
			deathboneExpertise(agent.GetCharacter())
			ravagerSpinStopsSwings(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_DpsWarrior)
			if !ok {
				panic("Invalid spec value for Dps Warrior!")
			}
			player.Spec = playerSpec
		},
	)
	core.RegisterAgentFactory(
		proto.Player_ProtectionWarrior{},
		proto.Spec_SpecProtectionWarrior,
		func(character *core.Character, options *proto.Player, _ *proto.Raid) core.Agent {
			agent := protWarrior.NewProtectionWarrior(character, options)
			overpowerOnDodgingTarget(agent.Warrior)
			enrageIgnoresOwnDamage(agent.GetCharacter())
			offHandCritRage(agent.GetCharacter(), agent.Talents.DualWieldSpecialization)
			castingBossesDodgeNothing(agent.GetCharacter())
			bloodrageKeepsInCombat(agent.GetCharacter())
			prepullSwapsRefreshAutoAttacks(agent.GetCharacter())
			recordTargetThreat(agent.GetCharacter())
			deathboneExpertise(agent.GetCharacter())
			ravagerSpinStopsSwings(agent.GetCharacter())
			return agent
		},
		func(player *proto.Player, spec interface{}) {
			playerSpec, ok := spec.(*proto.Player_ProtectionWarrior)
			if !ok {
				panic("Invalid spec value for Protection Warrior!")
			}
			player.Spec = playerSpec
		},
	)

	common.RegisterAllEffects()
}
