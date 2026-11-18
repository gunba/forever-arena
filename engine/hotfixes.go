package main

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// hotfixesJSON lists live-game item changes that upstream's item database does not have yet. Each entry gives the
// new value of the stats that changed in an item's base scaling; 0 removes a stat. An entry whose stats upstream
// already has is a no-op, so the list can lag upstream safely, but should be pruned when upstream catches up.
//
// Builds wearing these items still export as standard WoWSims links; the web sim shows upstream's stats for them
// until upstream's database has the change.
//
//go:embed hotfixes.json
var hotfixesJSON []byte

type hotfix struct {
	Item   int32              `json:"item"`
	Name   string             `json:"name"`
	Stats  map[string]float64 `json:"stats"`
	Source string             `json:"source"`
}

func init() {
	var fixes []hotfix
	if err := json.Unmarshal(hotfixesJSON, &fixes); err != nil {
		panic(fmt.Errorf("hotfixes.json: %w", err))
	}
	ui := map[int32]*proto.UIItem{}
	for _, item := range uiDB.Items {
		ui[item.Id] = item
	}
	for _, fix := range fixes {
		uiItem, sim := ui[fix.Item], core.GetItemByID(fix.Item)
		if uiItem == nil || sim == nil || uiItem.ScalingOptions[0] == nil || sim.ScalingOptions[0] == nil {
			panic(fmt.Sprintf("hotfixes.json: no item %d (%s)", fix.Item, fix.Name))
		}
		// GetItemByID returns a copy of the item, but its ScalingOptions map and the properties it points to are the
		// ones core.NewItem reads, so this edit reaches every simulation. uiDB is the engine's own copy of the
		// database, read by the catalog and the legality checks.
		for _, stats := range []map[int32]float64{uiItem.ScalingOptions[0].Stats, sim.ScalingOptions[0].Stats} {
			for name, value := range fix.Stats {
				stat, ok := proto.Stat_value["Stat"+strings.TrimPrefix(name, "Stat")]
				if !ok {
					panic(fmt.Sprintf("hotfixes.json: item %d: unknown stat %q", fix.Item, name))
				}
				if value == 0 {
					delete(stats, stat)
				} else {
					stats[stat] = value
				}
			}
		}
	}
}
