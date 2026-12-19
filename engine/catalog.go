package main

import (
	"slices"
	"sort"
	"strings"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"github.com/wowsims/forever/sim/core/stats"
)

// CatalogItem is one item a class may equip, summarised for an agent choosing gear.
type CatalogItem struct {
	ID          int32              `json:"id"`
	Name        string             `json:"name"`
	ItemLevel   int32              `json:"ilvl"`
	Quality     string             `json:"quality"`
	Kind        string             `json:"kind"`
	Stats       map[string]float64 `json:"stats,omitempty"`
	WeaponDPS   float64            `json:"dps,omitempty"`
	Speed       float64            `json:"speed,omitempty"`
	Effects     []int32            `json:"effect_spells,omitempty"`
	Set         string             `json:"set,omitempty"`
	Unique      bool               `json:"unique,omitempty"`
	Profession  string             `json:"profession,omitempty"`
	Faction     string             `json:"faction,omitempty"`
	Suffixes    []int32            `json:"random_suffixes,omitempty"`
	Sources     []string           `json:"sources,omitempty"`
	OffHandOnly bool               `json:"off_hand_only,omitempty"`
	// NotSimulated marks an item whose game data lists effects the simulator does not implement.
	NotSimulated bool `json:"effect_not_simulated,omitempty"`
}

type CatalogEnchant struct {
	EffectID   int32              `json:"effect_id"`
	Name       string             `json:"name"`
	Stats      map[string]float64 `json:"stats,omitempty"`
	Effects    bool               `json:"has_effect,omitempty"`
	Profession string             `json:"profession,omitempty"`
	TwoHand    bool               `json:"two_hand_only,omitempty"`
	// NotSimulated marks an enchant whose game data lists an effect (a proc or an on-use) that the simulator
	// does not implement; only its stats count.
	NotSimulated bool `json:"effect_not_simulated,omitempty"`
}

type CatalogConsumable struct {
	ID         int32              `json:"id"`
	Name       string             `json:"name"`
	Type       string             `json:"type"`
	Stats      map[string]float64 `json:"stats,omitempty"`
	Group      string             `json:"group,omitempty"`
	Profession string             `json:"profession,omitempty"`
	Effects    bool               `json:"has_effect,omitempty"`
}

type Catalog struct {
	Class       string                         `json:"class"`
	Spec        string                         `json:"spec"`
	Faction     string                         `json:"faction"`
	Races       []string                       `json:"races"`
	Professions []string                       `json:"professions"`
	Slots       map[string][]CatalogItem       `json:"slots"`
	Enchants    map[string][]CatalogEnchant    `json:"enchants"`
	Consumables map[string][]CatalogConsumable `json:"consumables"`
	Suffixes    map[int32]string               `json:"suffix_names"`
	Excluded    map[string]int                 `json:"excluded_counts"`
	// Equipped describes the player's current items whether or not the policy allows them, so a tool
	// replacing an excluded item can find the most similar legal one.
	Equipped map[int32]CatalogItem `json:"equipped"`
}

func exclusionKind(why string) string {
	switch {
	case strings.HasPrefix(why, "item level"):
		return "above the item level cap"
	case strings.HasPrefix(why, "it only drops"):
		return "raid not open"
	case strings.HasPrefix(why, "its quality"):
		return "quality"
	case strings.HasPrefix(why, "listed"):
		return "denied by the policy"
	}
	return why
}

func statMap(values []float64) map[string]float64 {
	out := map[string]float64{}
	for index, value := range values {
		if value != 0 && index < int(stats.SimStatsLen) {
			out[stats.Stat(index).StatName()] = value
		}
	}
	return out
}

func sourceLabels(item *proto.UIItem) []string {
	zones := map[int32]string{}
	for _, zone := range uiDB.Zones {
		zones[zone.Id] = zone.Name
	}
	labels := []string{}
	for _, source := range item.Sources {
		switch {
		case source.GetDrop() != nil:
			labels = append(labels, "drop: "+zones[source.GetDrop().ZoneId])
		case source.GetCrafted() != nil:
			labels = append(labels, "crafted: "+source.GetCrafted().Profession.String())
		case source.GetRep() != nil:
			labels = append(labels, "reputation")
		case source.GetQuest() != nil:
			labels = append(labels, "quest: "+source.GetQuest().Name)
		case source.GetSoldBy() != nil:
			labels = append(labels, "vendor: "+source.GetSoldBy().NpcName)
		}
	}
	slices.Sort(labels)
	return slices.Compact(labels)
}

// BuildCatalog lists every item, enchant and consumable the player's class and spec may use under the
// policy, whatever their race or professions; an entry that needs a profession or faction says so.
func catalogEntry(ui *proto.UIItem, item *core.Item, policy Policy) CatalogItem {
	entry := CatalogItem{
		ID: ui.Id, Name: ui.Name, ItemLevel: itemLevel(ui), Quality: strings.TrimPrefix(ui.Quality.String(), "ItemQuality"),
		Stats: statMap(item.Stats[:]), Set: ui.SetName, Unique: ui.Unique, Suffixes: ui.RandomSuffixOptions,
		Sources: sourceLabels(ui),
	}
	switch {
	case item.Type == proto.ItemType_ItemTypeWeapon:
		entry.Kind = strings.TrimPrefix(item.HandType.String(), "HandType") + " " + strings.TrimPrefix(item.WeaponType.String(), "WeaponType")
		entry.OffHandOnly = item.HandType == proto.HandType_HandTypeOffHand
	case item.Type == proto.ItemType_ItemTypeRanged:
		entry.Kind = strings.TrimPrefix(item.RangedWeaponType.String(), "RangedWeaponType")
	case item.ArmorType != proto.ArmorType_ArmorTypeUnknown:
		entry.Kind = strings.TrimPrefix(item.ArmorType.String(), "ArmorType")
	}
	if item.SwingSpeed > 0 {
		entry.Speed = item.SwingSpeed
		entry.WeaponDPS = (item.WeaponDamageMin + item.WeaponDamageMax) / 2 / item.SwingSpeed
	}
	for _, effect := range ui.ItemEffects {
		if effect.BuffId != 0 {
			entry.Effects = append(entry.Effects, effect.BuffId)
		}
	}
	entry.NotSimulated = len(entry.Effects) > 0 && !core.HasItemEffect(item.ID)
	if ui.RequiredProfession != proto.Profession_ProfessionUnknown {
		entry.Profession = ui.RequiredProfession.String()
	}
	if faction := policy.faction(ui); faction != proto.UIItem_FACTION_RESTRICTION_UNSPECIFIED {
		entry.Faction = strings.TrimSuffix(strings.TrimPrefix(faction.String(), "FACTION_RESTRICTION_"), "_ONLY")
	}
	return entry
}

func BuildCatalog(player *proto.Player, policy Policy) Catalog {
	spec := core.PlayerProtoToSpec(player)
	catalog := Catalog{
		Class:       strings.TrimPrefix(player.Class.String(), "Class"),
		Spec:        strings.TrimPrefix(spec.String(), "Spec"),
		Slots:       map[string][]CatalogItem{},
		Enchants:    map[string][]CatalogEnchant{},
		Consumables: map[string][]CatalogConsumable{},
		Suffixes:    map[int32]string{},
		Excluded:    map[string]int{},
		Equipped:    map[int32]CatalogItem{},
		Faction:     strings.TrimSuffix(strings.TrimPrefix(raceFaction(player.Race).String(), "FACTION_RESTRICTION_"), "_ONLY"),
	}
	for _, race := range core.ClassRaceCapabilities[player.Class] {
		catalog.Races = append(catalog.Races, race.String())
	}
	for value := range proto.Profession_name {
		if value != 0 && value != 7 {
			catalog.Professions = append(catalog.Professions, proto.Profession(value).String())
		}
	}
	slices.Sort(catalog.Professions)
	for _, suffix := range uiDB.RandomSuffixes {
		catalog.Suffixes[suffix.Id] = suffix.Name
	}
	equipped := map[int32]bool{}
	for _, spec := range player.GetEquipment().GetItems() {
		if spec.GetId() != 0 {
			equipped[spec.GetId()] = true
		}
	}
	for _, ui := range uiDB.Items {
		if equipped[ui.Id] && core.GetItemByID(ui.Id) != nil {
			built := core.NewItem(core.ItemSpec{ID: ui.Id})
			catalog.Equipped[ui.Id] = catalogEntry(ui, &built, policy)
		}
		if core.GetItemByID(ui.Id) == nil {
			continue
		}
		built := core.NewItem(core.ItemSpec{ID: ui.Id})
		item := &built
		if len(ui.ClassAllowlist) > 0 && !slices.Contains(ui.ClassAllowlist, player.Class) {
			continue
		}
		if ok, why := policy.Obtainable(ui); !ok {
			catalog.Excluded[exclusionKind(why)]++
			continue
		}
		for _, slot := range core.EligibleSlotsForItem(item) {
			if slot == proto.ItemSlot_ItemSlotFinger2 || slot == proto.ItemSlot_ItemSlotTrinket2 {
				continue
			}
			if ok, _ := classCanEquip(item, player.Class, spec, slot); !ok {
				continue
			}
			entry := catalogEntry(ui, item, policy)
			name := slotName(slot)
			catalog.Slots[name] = append(catalog.Slots[name], entry)
		}
	}
	for name := range catalog.Slots {
		sort.Slice(catalog.Slots[name], func(i, j int) bool {
			a, b := catalog.Slots[name][i], catalog.Slots[name][j]
			if a.ItemLevel != b.ItemLevel {
				return a.ItemLevel > b.ItemLevel
			}
			return a.ID < b.ID
		})
	}
	for _, enchant := range uiDB.Enchants {
		if len(enchant.ClassAllowlist) > 0 && !slices.Contains(enchant.ClassAllowlist, player.Class) {
			continue
		}
		if slices.Contains(policy.DenyEnchants, enchant.EffectId) {
			continue
		}
		entry := CatalogEnchant{EffectID: enchant.EffectId, Name: enchant.Name, Stats: statMap(enchant.GetUnitStats().GetStats()),
			Effects: len(enchant.EnchantEffects) > 0, TwoHand: enchant.EnchantType == proto.EnchantType_EnchantTypeTwoHand,
			NotSimulated: len(enchant.EnchantEffects) > 0 && !core.HasEnchantEffect(enchant.EffectId)}
		if enchant.RequiredProfession != proto.Profession_ProfessionUnknown {
			entry.Profession = enchant.RequiredProfession.String()
		}
		for _, itemType := range append([]proto.ItemType{enchant.Type}, enchant.ExtraTypes...) {
			slot := core.ItemTypeToSlot(itemType)
			name := slotName(slot)
			if slices.Contains(policy.DenySlotEnchants[name], enchant.EffectId) {
				continue
			}
			if itemType == proto.ItemType_ItemTypeWeapon {
				name = "weapon"
				if enchant.EnchantType == proto.EnchantType_EnchantTypeShield {
					name = "shield"
				}
			}
			if !slices.ContainsFunc(catalog.Enchants[name], func(e CatalogEnchant) bool { return e.EffectID == entry.EffectID }) {
				catalog.Enchants[name] = append(catalog.Enchants[name], entry)
			}
		}
	}
	for _, consumable := range uiDB.Consumables {
		if len(consumable.ClassAllowlist) > 0 && !slices.Contains(consumable.ClassAllowlist, player.Class) {
			continue
		}
		if slices.Contains(policy.DenyConsumables, consumable.Id) || !core.HasConsumableEffect(consumable.Id) {
			continue
		}
		kind := strings.ToLower(strings.TrimPrefix(consumable.Type.String(), "ConsumableType"))
		entry := CatalogConsumable{ID: consumable.Id, Name: consumable.Name, Type: kind, Stats: statMap(consumable.GetUnitStats().GetStats()),
			Group: consumable.GroupName, Effects: len(consumable.ItemEffects) > 0 || consumable.TemporaryEnchant != nil}
		if consumable.RequiredProfession != proto.Profession_ProfessionUnknown {
			entry.Profession = consumable.RequiredProfession.String()
		}
		catalog.Consumables[kind] = append(catalog.Consumables[kind], entry)
	}
	return catalog
}
