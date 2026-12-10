package main

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"slices"
	"strconv"

	"github.com/wowsims/forever/sim/common/itemhelpers"
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
)

// wowheadItemsJSON holds items upstream's database lacks: raid loot that players' game caches bring to Wowhead
// before the game files upstream reads have it. tools/wowhead-items.py writes it from Wowhead's records (a
// UIDatabase's items, their "Chance on hit" damage procs, and the effect lines it could not model, which this
// ignores).
//
// This file's init runs before legality.go's, whose maps of uiDB's items must include these. An item upstream
// has since added keeps upstream's record. Builds wearing these items export links the web sim cannot fully
// show until upstream's database has them.
//
//go:embed items/wowhead.json
var wowheadItemsJSON []byte

func init() {
	extra := &proto.UIDatabase{}
	if err := (protojson.UnmarshalOptions{DiscardUnknown: true}).Unmarshal(wowheadItemsJSON, extra); err != nil {
		panic(fmt.Errorf("items/wowhead.json: %w", err))
	}
	known := map[int32]bool{}
	for _, item := range uiDB.Items {
		known[item.Id] = true
	}
	simDB := &proto.SimDatabase{}
	for _, item := range extra.Items {
		if known[item.Id] {
			continue
		}
		uiDB.Items = append(uiDB.Items, item)
		// The fields upstream's database_load.go copies into the simulator's items.
		simDB.Items = append(simDB.Items, &proto.SimItem{
			Id:               item.Id,
			Name:             item.Name,
			Type:             item.Type,
			ArmorType:        item.ArmorType,
			WeaponType:       item.WeaponType,
			HandType:         item.HandType,
			RangedWeaponType: item.RangedWeaponType,
			PseudoStats:      item.PseudoStats,
			WeaponSpeed:      item.WeaponSpeed,
			QualityModifier:  item.QualityModifier,
			SpellSchool:      item.SpellSchool,
			Unique:           item.Unique,
			LimitCategory:    item.LimitCategory,
			SetName:          item.SetName,
			SetId:            item.SetId,
			ClassAllowlist:   item.ClassAllowlist,
			ScalingOptions:   item.ScalingOptions,
			ItemEffects:      item.ItemEffects,
		})
	}
	core.AddToDatabase(simDB)

	var file struct {
		Procs map[string]wowheadProc `json:"procs"`
	}
	if err := json.Unmarshal(wowheadItemsJSON, &file); err != nil {
		panic(fmt.Errorf("items/wowhead.json procs: %w", err))
	}
	for key, proc := range file.Procs {
		id, err := strconv.Atoi(key)
		if err != nil {
			panic(fmt.Errorf("items/wowhead.json procs: item %q: %w", key, err))
		}
		if !known[int32(id)] {
			registerWowheadProc(int32(id), proc)
		}
	}
}

// wowheadProc is an item's "Chance on hit" damage as tools/wowhead-items.py reads it from the tooltip. Wowhead states
// no rate for these effects, so PPM is that script's assumption.
type wowheadProc struct {
	Spell         int32   `json:"spell"`
	PPM           float64 `json:"ppm"`
	School        string  `json:"school"`
	Min           float64 `json:"min"`
	Max           float64 `json:"max"`
	Bleed         bool    `json:"bleed"` // a bleed: ignores armor and cannot crit; its ticks land at once
	BelowHealth   int32   `json:"below_health"`
	BelowBonus    float64 `json:"below_bonus"`
	MobTypes      []int32 `json:"mob_types"`
	MobMultiplier float64 `json:"mob_multiplier"`
}

var wowheadSchools = map[string]core.SpellSchool{"Physical": core.SpellSchoolPhysical, "Holy": core.SpellSchoolHoly,
	"Fire": core.SpellSchoolFire, "Nature": core.SpellSchoolNature, "Frost": core.SpellSchoolFrost,
	"Shadow": core.SpellSchoolShadow, "Arcane": core.SpellSchoolArcane}

// registerWowheadProc registers the proc as upstream's weapon procs are: rolled on the weapon's own PPM, with the
// melee special hit table for physical damage and the spell one for magic damage. Its damage carries no proc mask, so
// it triggers no other procs (upstream lets a melee proc's strike trigger them, but suppresses weapon procs).
func registerWowheadProc(id int32, proc wowheadProc) {
	school, ok := wowheadSchools[proc.School]
	if !ok {
		panic(fmt.Errorf("items/wowhead.json procs: item %d: unknown school %q", id, proc.School))
	}
	actionID := core.ActionID{SpellID: proc.Spell}
	if proc.Spell == 0 {
		actionID = core.ActionID{ItemID: id}
	}
	itemhelpers.CreateWeaponProcSpell(itemhelpers.WeaponProcSpell{
		ItemID: id,
		Name:   fmt.Sprintf("Item %d", id),
		PPM:    proc.PPM,
		Spell: func(character *core.Character) *core.Spell {
			config := core.SpellConfig{
				ActionID:         actionID,
				SpellSchool:      school,
				DefenseType:      core.DefenseTypeMagic,
				ProcMask:         core.ProcMaskEmpty,
				DamageMultiplier: 1,
				ThreatMultiplier: 1,
			}
			outcome := (*core.Spell).OutcomeMagicHitAndCrit
			switch {
			case proc.Bleed:
				config.DefenseType, config.Flags = core.DefenseTypeMelee, core.SpellFlagIgnoreResists
				outcome = (*core.Spell).OutcomeMeleeSpecialHit
			case school == core.SpellSchoolPhysical:
				config.DefenseType = core.DefenseTypeMelee
				outcome = (*core.Spell).OutcomeMeleeSpecialHitAndCrit
			}
			config.ApplyEffects = func(sim *core.Simulation, target *core.Unit, spell *core.Spell) {
				damage := sim.Roll(proc.Min, proc.Max)
				if proc.BelowHealth > 0 && target.IsBelowExecuteHealth(proc.BelowHealth) {
					damage *= proc.BelowBonus
				}
				if slices.Contains(proc.MobTypes, int32(target.MobType)) {
					damage *= proc.MobMultiplier
				}
				spell.CalcAndDealDamage(sim, target, damage, func(sim *core.Simulation, result *core.SpellResult, table *core.AttackTable) {
					outcome(spell, sim, result, table)
				})
			}
			return character.RegisterSpell(config)
		},
	})
}
