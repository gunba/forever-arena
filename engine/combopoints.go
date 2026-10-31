package main

import (
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/dbcenums"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/core/spelldata"
)

// Upstream keeps a character's combo points in one pool (core.energyBar), so a rotation can build them
// on several enemies, with a multidot Rake say, and spend them all on another. In Forever, as in
// Classic, they belong to the enemy they were built on: they survive a target switch and are lost only
// when points are built on another enemy, and a finishing move needs points on its own target
// (https://wowfdb.com/classes/rogue/ "Combo points survive a target switch. They are lost only when
// you start building points on another enemy"; the beta client's target-bound combo point bar and
// COMBO_TARGET_CHANGED event).
//
// targetBoundComboPoints adds that to a character upstream builds: a builder that lands points on
// another enemy replaces the pool with its own, and a finisher cannot be cast at an enemy that does
// not hold the points. A builder is a spell whose row energizes combo points; a finisher is one whose
// row costs them. Points a builder's effects add by other means (Blood Frenzy, Seal Fate) go to the
// builder's target, as in the game.
func targetBoundComboPoints(character *core.Character) {
	var holder *core.Unit // the enemy holding the points; meaningful only while there are points
	// One entry per cast between its effects starting and its completion; casts nest when a cast's
	// effects cast a proc.
	type cast struct {
		spell        *core.Spell
		enemy        *core.Unit
		hadPoints    bool
		setAside     int32 // points a builder took from holder, back if it misses
		setAsideFrom *core.Unit
	}
	var casts []cast
	lost := character.NewComboPointMetrics(core.ActionID{OtherID: proto.OtherAction_OtherActionNone, Tag: 560})

	kinds := map[*core.Spell]int{} // 0 neither, 1 builder, 2 finisher
	kind := func(spell *core.Spell) int {
		if k, ok := kinds[spell]; ok {
			return k
		}
		k := 0
		if row := spelldata.Find(spell.ActionID.SpellID); row != spelldata.Nil {
			if e := row.ProcEnergizeEffect(); e != spelldata.NilEffect && dbcenums.PowerType(e.Misc) == dbcenums.POWER_COMBO_POINTS {
				k = 1
			} else if row.Power(dbcenums.POWER_COMBO_POINTS).Cost > 0 {
				k = 2
			}
		}
		kinds[spell] = k
		return k
	}
	// A finisher aimed at the caster (Slice and Dice) spends the points on the caster's target.
	enemy := func(target *core.Unit) *core.Unit {
		if target == &character.Unit {
			return character.CurrentTarget
		}
		return target
	}

	core.MakePermanent(character.RegisterAura(core.Aura{
		Label: "Target-bound Combo Points",
		OnInit: func(_ *core.Aura, _ *core.Simulation) {
			for _, spell := range character.Spellbook {
				if kind(spell) != 2 {
					continue
				}
				condition := spell.ExtraCastCondition
				spell.ExtraCastCondition = func(sim *core.Simulation, target *core.Unit) bool {
					if character.ComboPoints() > 0 && holder != nil && enemy(target) != holder {
						return false
					}
					return condition == nil || condition(sim, target)
				}
			}
		},
		OnReset: func(_ *core.Aura, _ *core.Simulation) {
			holder, casts = nil, casts[:0]
		},
		OnApplyEffects: func(_ *core.Aura, sim *core.Simulation, target *core.Unit, spell *core.Spell) {
			c := cast{spell: spell, enemy: enemy(target), hadPoints: character.ComboPoints() > 0}
			if kind(spell) == 1 && c.hadPoints && holder != c.enemy {
				c.setAside, c.setAsideFrom = character.ComboPoints(), holder
				character.SpendComboPoints(sim, lost)
			}
			if len(casts) == 16 {
				// Effects applied without a cast (SkipCastAndApplyEffects) never complete.
				casts = append(casts[:0], casts[1:]...)
			}
			casts = append(casts, c)
		},
		OnCastComplete: func(_ *core.Aura, sim *core.Simulation, spell *core.Spell) {
			i := len(casts) - 1
			for i >= 0 && casts[i].spell != spell {
				i--
			}
			if i < 0 {
				return
			}
			c := casts[i]
			casts = casts[:i]
			switch {
			case character.ComboPoints() > 0 && (kind(spell) == 1 || !c.hadPoints):
				// Points built by a builder, or the first points from anything else (Premeditation,
				// Ruthlessness after a finisher), are on the cast's enemy.
				holder = c.enemy
			case c.setAside > 0:
				// The builder missed: no points were built on its target, so the old ones stand.
				character.AddComboPoints(sim, c.setAside, lost)
				holder = c.setAsideFrom
			}
		},
	}))
}
