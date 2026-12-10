package main

import (
	_ "embed"
	"fmt"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
)

// wowheadItemsJSON holds items upstream's database lacks: raid loot that players' game caches bring to Wowhead
// before the game files upstream reads have it. tools/wowhead-items.py writes it from Wowhead's records (a
// UIDatabase's items, plus the effect lines it could not model, which this ignores).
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
}
