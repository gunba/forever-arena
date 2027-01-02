package main

import (
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/buffs"
	"github.com/wowsims/forever/sim/core/proto"
)

// bareEnemyID is the target id of an enemy that lacks the raid's armor debuffs. A bank's scenario gives it to every target
// but the first (BankScenario.Bare), since raids keep them on the main target only, where upstream puts the raid's debuffs on
// every target. The raid's other debuffs stay, and a warrior's own Sunder Armor stacks on a bare enemy, where no Expose
// Armor holds its place.
const bareEnemyID int32 = 100300

func init() {
	core.AddPresetTarget(&core.PresetTarget{
		PathPrefix: "Arena",
		Config:     &proto.Target{Id: bareEnemyID, Name: "Enemy without armor debuffs", Level: core.CharacterLevel + 3},
		AI:         func() core.TargetAI { return &bareEnemy{} },
	})
}

type bareEnemy struct {
	target *core.Target
}

func (ai *bareEnemy) Initialize(target *core.Target, _ *proto.Target) { ai.target = target }

// Reset takes the debuffs off after the target's own reset has put them on: Expose Armor, and of those that share Faerie
// Fire's place every one, as the next strongest would take it. Those that stack up during the fight are left out of the
// request (scenarioRequest).
func (ai *bareEnemy) Reset(sim *core.Simulation) {
	for _, category := range []string{buffs.SunderArmorCategory, buffs.FaerieFireCategory} {
		for _, aura := range ai.target.GetAurasWithTag(category) {
			aura.Deactivate(sim)
		}
	}
}

func (ai *bareEnemy) ExecuteCustomRotation(_ *core.Simulation) {}
