package main

import (
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/spelldata"
)

// Warrior tuning that Blizzard announced on 11 Dec 2026 for the next weekly maintenance
// (https://www.icy-veins.com/wow-forever/news/wow-forever-class-tuning-incoming-next-reset/), which upstream's spell
// data does not carry yet. Each change turns itself off once upstream's data has it.
const (
	spearingStrikeID = 1310222
	// Spearing Strike generates 15 rage (was a 15 rage cost).
	spearingStrikeRage = 15
	// Mortal Strike deals 150% weapon damage (was 100%).
	mortalStrikeWeaponPercent = 1.5
)

var mortalStrikeRanks = spelldata.Ranked(12294, 21551, 21552, 21553)

// announcedWarriorTuning makes Spearing Strike free and gives its 15 rage on the cast, hit or miss, since the gain
// is an effect on the caster. Mortal Strike's damage is multiplied by 1.5 as a whole: the game applies a weapon
// percent effect to the strike's flat bonus as well as the weapon's damage, as upstream's
// spelldata.Spell.WeaponStrike does. Fury's new Enrage (2-10% on 30% of hits taken, 5-25% on every critical hit
// taken) and Spearing Strike's bonus against absorb shields are left out: Enrage triggers only on hits the warrior
// takes, which keep it up about 1% of a DPS warrior's fights, and bosses carry no absorb shields.
func announcedWarriorTuning(character *core.Character) {
	mortalStrikeData := mortalStrikeRanks.Highest().WeaponPercent() == 1
	character.OnSpellRegistered(func(spell *core.Spell) {
		if spell.ActionID.Tag != 0 {
			return
		}
		switch {
		case spell.SpellID == spearingStrikeID && spell.Cost != nil && spell.Cost.BaseCost == spearingStrikeRage:
			spell.Cost.BaseCost = 0
			spell.DefaultCast.Cost = 0
			metrics := character.NewRageMetrics(spell.ActionID)
			strike := spell.ApplyEffects
			spell.ApplyEffects = func(sim *core.Simulation, target *core.Unit, spell *core.Spell) {
				character.AddRage(sim, spearingStrikeRage, metrics)
				strike(sim, target, spell)
			}
		case mortalStrikeData && mortalStrikeRanks.Contains(spell):
			spell.DamageMultiplier *= mortalStrikeWeaponPercent
		}
	})
}
