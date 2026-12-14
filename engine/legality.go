package main

import (
	"fmt"
	"slices"
	"strconv"
	"strings"

	"github.com/wowsims/forever/assets/database"
	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
)

// Policy says which items, enchants and consumables count as obtainable. The game files list every item
// the client knows, including raids that are not open, and upstream stamps every item phase 1, so the
// arena needs its own rule.
type Policy struct {
	MaxItemLevel         int32    `json:"max_item_level"`
	NewItemIDFloor       int32    `json:"new_item_id_floor"`
	MaxNewItemLevel      int32    `json:"max_new_item_level"`
	MaxQuality           int32    `json:"max_quality"`
	ExcludedZones        []int32  `json:"excluded_zones"`
	// OpenZones are open raids whose drops are admitted past the item level caps: an item one of whose drop
	// sources is in one of them (Onyxia's Deathbringer, whose classic item level is above the classic cap).
	OpenZones []int32 `json:"open_zones"`
	ExcludedNamePrefixes []string `json:"excluded_name_prefixes"`
	Allow                []int32  `json:"allow"`
	Deny                 []int32  `json:"deny"`
	DenyEnchants         []int32  `json:"deny_enchants"`
	// DenySlotEnchants refuses enchant effects on one slot (a slot name such as "hands") where the effect is
	// legal elsewhere: Enchant Gloves - Superior Agility shares its effect with Enchant Weapon - Agility.
	DenySlotEnchants map[string][]int32 `json:"deny_slot_enchants"`
	DenyConsumables  []int32            `json:"deny_consumables"`
	// ConsumableGroups puts a consumable in another's stacking group (keyed by consumable id, valued by the
	// id whose group it joins) where upstream's database gives it none: Oil of Olaf casts the aura of Elixir
	// of Minor Defense, so it stacks with no Defense elixir.
	ConsumableGroups map[string]int32 `json:"consumable_groups"`
	// AllianceOnly and HordeOnly restrict items whose faction upstream's database does not record,
	// such as honor-rank and battleground gear.
	AllianceOnly []int32 `json:"alliance_only"`
	HordeOnly    []int32 `json:"horde_only"`
	// DenySpells names spell ranks a character cannot learn yet, such as ranks taught by books from raids
	// that are not open, with the reason. Upstream registers a trainer rank beside each of them and a
	// rotation picks one by spell id, often behind a variable, so a rank is refused when the fight casts it.
	DenySpells map[int32]string `json:"deny_spells"`
	// CrafterOnly maps items that bind when picked up and are only made by one profession to that
	// profession: only its crafter can wear one. Upstream records how items are made, not how they bind.
	CrafterOnly map[string]proto.Profession `json:"crafter_only"`
	// ClosedMaterials maps crafted items every recipe of which needs a material only closed content gives
	// (Molten Core's Lava Core, Zul'Gurub's Bloodvine) to why. Upstream records recipes, not their materials.
	ClosedMaterials map[string]string `json:"closed_materials"`
	// RequireItems are items every build must wear, such as a PvP build's insignia trinket.
	RequireItems []int32 `json:"require_items"`
	// RequireSets are set bonuses every build must have, each met by enough pieces of any one of its sets.
	RequireSets []SetRequirement `json:"require_sets"`
}

// SetRequirement asks for Pieces worn items of one of Sets (item set ids). Sets that grant the same bonus, such
// as the Horde warrior's two honor sets with the shorter Intercept cooldown, are listed together; pieces of
// different sets do not add up.
type SetRequirement struct {
	Sets   []int32 `json:"sets"`
	Pieces int     `json:"pieces"`
}

// faction returns the item's faction restriction, from upstream's database or else the policy.
func (policy Policy) faction(item *proto.UIItem) proto.UIItem_FactionRestriction {
	switch {
	case item.FactionRestriction != proto.UIItem_FACTION_RESTRICTION_UNSPECIFIED:
		return item.FactionRestriction
	case slices.Contains(policy.AllianceOnly, item.Id):
		return proto.UIItem_FACTION_RESTRICTION_ALLIANCE_ONLY
	case slices.Contains(policy.HordeOnly, item.Id):
		return proto.UIItem_FACTION_RESTRICTION_HORDE_ONLY
	}
	return proto.UIItem_FACTION_RESTRICTION_UNSPECIFIED
}

var (
	uiDB         = database.Load()
	uiItems      = map[int32]*proto.UIItem{}
	uiEnchants   = map[int32][]*proto.UIEnchant{}
	uiConsumable = map[int32]*proto.Consumable{}
)

func init() {
	for _, item := range uiDB.Items {
		uiItems[item.Id] = item
	}
	for _, enchant := range uiDB.Enchants {
		uiEnchants[enchant.EffectId] = append(uiEnchants[enchant.EffectId], enchant)
	}
	for _, consumable := range uiDB.Consumables {
		uiConsumable[consumable.Id] = consumable
	}
}

var allianceRaces = []proto.Race{proto.Race_RaceHuman, proto.Race_RaceDwarf, proto.Race_RaceGnome, proto.Race_RaceNightElf,
	proto.Race_RaceHighOrderSkyborne}

func itemLevel(item *proto.UIItem) int32 {
	if item.Ilvl > 0 {
		return item.Ilvl
	}
	if scaling := item.ScalingOptions[0]; scaling != nil {
		return scaling.Ilvl
	}
	return 0
}

// Obtainable reports whether the policy admits the item, and if not, why.
func (policy Policy) Obtainable(item *proto.UIItem) (bool, string) {
	if slices.Contains(policy.Allow, item.Id) {
		return true, ""
	}
	if slices.Contains(policy.Deny, item.Id) {
		return false, "listed as unobtainable"
	}
	if why, ok := policy.ClosedMaterials[strconv.Itoa(int(item.Id))]; ok {
		return false, why
	}
	if policy.MaxQuality > 0 && int32(item.Quality) > policy.MaxQuality {
		return false, "its quality is above the current content's"
	}
	for _, source := range item.Sources {
		if drop := source.GetDrop(); drop != nil && slices.Contains(policy.OpenZones, drop.ZoneId) {
			return true, ""
		}
	}
	limit := policy.MaxItemLevel
	if policy.NewItemIDFloor > 0 && item.Id >= policy.NewItemIDFloor && policy.MaxNewItemLevel > 0 {
		limit = policy.MaxNewItemLevel
	}
	if limit > 0 && itemLevel(item) > limit {
		return false, fmt.Sprintf("item level %d is above the current content's %d", itemLevel(item), limit)
	}
	for _, prefix := range policy.ExcludedNamePrefixes {
		if strings.HasPrefix(item.Name, prefix) {
			return false, fmt.Sprintf("%q items are not available", prefix)
		}
	}
	drops, excluded := 0, 0
	for _, source := range item.Sources {
		if drop := source.GetDrop(); drop != nil {
			drops++
			if slices.Contains(policy.ExcludedZones, drop.ZoneId) {
				excluded++
			}
		} else {
			return true, ""
		}
	}
	if drops > 0 && drops == excluded {
		return false, "it only drops in a raid that is not open"
	}
	return true, ""
}

func raceFaction(race proto.Race) proto.UIItem_FactionRestriction {
	if slices.Contains(allianceRaces, race) {
		return proto.UIItem_FACTION_RESTRICTION_ALLIANCE_ONLY
	}
	return proto.UIItem_FACTION_RESTRICTION_HORDE_ONLY
}

func hasProfession(player *proto.Player, profession proto.Profession) bool {
	return profession == proto.Profession_ProfessionUnknown || player.Profession1 == profession || player.Profession2 == profession
}

// classCanEquip mirrors the UI's equip rules for one slot.
func classCanEquip(item *core.Item, class proto.Class, spec proto.Spec, slot proto.ItemSlot) (bool, string) {
	switch item.Type {
	case proto.ItemType_ItemTypeFinger, proto.ItemType_ItemTypeTrinket, proto.ItemType_ItemTypeNeck:
		return true, ""
	case proto.ItemType_ItemTypeWeapon:
		eligible, ok := core.ClassWeaponTypeCapabilities[class][item.WeaponType]
		if !ok {
			return false, fmt.Sprintf("%s cannot use %s", class, item.WeaponType)
		}
		offHandWeapon := item.HandType == proto.HandType_HandTypeOffHand || (item.HandType == proto.HandType_HandTypeOneHand && slot == proto.ItemSlot_ItemSlotOffHand)
		if offHandWeapon && item.WeaponType != proto.WeaponType_WeaponTypeShield && item.WeaponType != proto.WeaponType_WeaponTypeOffHand && !core.SpecCanDualWieldCapabilities[spec] {
			return false, "this spec cannot dual wield"
		}
		if item.HandType == proto.HandType_HandTypeTwoHand && !eligible.CanUseTwoHand {
			return false, fmt.Sprintf("%s cannot use two-handed %s", class, item.WeaponType)
		}
		return true, ""
	case proto.ItemType_ItemTypeRanged:
		if !slices.Contains(core.ClassRangedWeaponTypeCapabilities[class], item.RangedWeaponType) {
			return false, fmt.Sprintf("%s cannot use %s", class, item.RangedWeaponType)
		}
		return true, ""
	}
	armor := core.ClassArmorTypeCapabilities[class]
	if len(armor) == 0 || armor[0] < item.ArmorType {
		return false, fmt.Sprintf("%s cannot wear %s", class, item.ArmorType)
	}
	return true, ""
}

// ItemProblem returns why the player cannot wear the item in the slot, or "" if it can.
func ItemProblem(player *proto.Player, spec proto.Spec, slot proto.ItemSlot, itemSpec *proto.ItemSpec, policy Policy) string {
	ui := uiItems[itemSpec.Id]
	item := core.GetItemByID(itemSpec.Id)
	if ui == nil || item == nil {
		return fmt.Sprintf("item %d is not in the database", itemSpec.Id)
	}
	name := fmt.Sprintf("%s (%d)", ui.Name, ui.Id)
	if !slices.Contains(core.EligibleSlotsForItem(item), slot) {
		return fmt.Sprintf("%s does not go in the %s slot", name, slotName(slot))
	}
	if ok, why := classCanEquip(item, player.Class, spec, slot); !ok {
		return fmt.Sprintf("%s: %s", name, why)
	}
	if len(ui.ClassAllowlist) > 0 && !slices.Contains(ui.ClassAllowlist, player.Class) {
		return fmt.Sprintf("%s is restricted to other classes", name)
	}
	if faction := policy.faction(ui); faction != proto.UIItem_FACTION_RESTRICTION_UNSPECIFIED && faction != raceFaction(player.Race) {
		return fmt.Sprintf("%s belongs to the other faction", name)
	}
	if !hasProfession(player, ui.RequiredProfession) {
		return fmt.Sprintf("%s needs %s", name, ui.RequiredProfession)
	}
	if profession, ok := policy.CrafterOnly[strconv.Itoa(int(ui.Id))]; ok && !hasProfession(player, profession) {
		return fmt.Sprintf("%s binds to its crafter and needs %s", name, profession)
	}
	if ok, why := policy.Obtainable(ui); !ok {
		return fmt.Sprintf("%s is not obtainable: %s", name, why)
	}
	if len(ui.RandomSuffixOptions) > 0 && !slices.Contains(ui.RandomSuffixOptions, itemSpec.RandomSuffix) {
		return fmt.Sprintf("%s needs one of its random suffixes %v", name, ui.RandomSuffixOptions)
	}
	if len(ui.RandomSuffixOptions) == 0 && itemSpec.RandomSuffix != 0 {
		return fmt.Sprintf("%s has no random suffix", name)
	}
	if itemSpec.Enchant != 0 {
		rows := uiEnchants[itemSpec.Enchant]
		if len(rows) == 0 {
			return fmt.Sprintf("enchant %d is not in the database", itemSpec.Enchant)
		}
		if !core.EnchantAppliesToItem(itemSpec.Enchant, *item) {
			return fmt.Sprintf("%s cannot go on %s", rows[0].Name, name)
		}
		if slices.Contains(policy.DenyEnchants, itemSpec.Enchant) {
			return fmt.Sprintf("%s (enchant %d) is not obtainable", rows[0].Name, itemSpec.Enchant)
		}
		if slices.Contains(policy.DenySlotEnchants[slotName(slot)], itemSpec.Enchant) {
			return fmt.Sprintf("enchant %d is not obtainable on %s", itemSpec.Enchant, slotName(slot))
		}
		if len(rows[0].ClassAllowlist) > 0 && !slices.Contains(rows[0].ClassAllowlist, player.Class) {
			return fmt.Sprintf("%s is restricted to other classes", rows[0].Name)
		}
		if !hasProfession(player, rows[0].RequiredProfession) {
			return fmt.Sprintf("%s needs %s", rows[0].Name, rows[0].RequiredProfession)
		}
	}
	return ""
}

func slotName(slot proto.ItemSlot) string {
	return strings.ToLower(strings.TrimPrefix(slot.String(), "ItemSlot"))
}

// CheckRequest returns every reason the request's first player is not a legal character.
func CheckRequest(request *proto.RaidSimRequest, policy Policy) []string {
	player := request.GetRaid().GetParties()[0].GetPlayers()[0]
	spec, err := core.PlayerProtoToSpecSafe(player)
	if err != nil {
		return []string{err.Error()}
	}
	problems := []string{}
	if !slices.Contains(core.ClassRaceCapabilities[player.Class], player.Race) {
		problems = append(problems, fmt.Sprintf("%s cannot be a %s", strings.TrimPrefix(player.Race.String(), "Race"), strings.TrimPrefix(player.Class.String(), "Class")))
	}
	if player.Profession1 != proto.Profession_ProfessionUnknown && player.Profession1 == player.Profession2 {
		problems = append(problems, "the two professions must differ")
	}
	items := player.GetEquipment().GetItems()
	if len(items) > int(core.NumItemSlots) {
		problems = append(problems, fmt.Sprintf("equipment lists %d slots; there are %d", len(items), core.NumItemSlots))
		return problems
	}
	legal := make([]*proto.ItemSpec, len(items))
	for index, item := range items {
		if item == nil || item.Id == 0 {
			continue
		}
		if problem := ItemProblem(player, spec, proto.ItemSlot(index), item, policy); problem != "" {
			problems = append(problems, problem)
			continue
		}
		legal[index] = item
	}
	problems = append(problems, uniqueProblems(legal, "")...)
	for _, id := range policy.RequireItems {
		if !slices.ContainsFunc(items, func(item *proto.ItemSpec) bool { return item.GetId() == id }) {
			name := fmt.Sprint(id)
			if item := uiItems[id]; item != nil {
				name = fmt.Sprintf("%s (%d)", item.Name, id)
			}
			problems = append(problems, fmt.Sprintf("this build must wear %s", name))
		}
	}
	setPieces := map[int32]int{}
	for _, item := range items {
		if ui := uiItems[item.GetId()]; ui != nil && ui.SetId != 0 {
			setPieces[ui.SetId]++
		}
	}
	for _, need := range policy.RequireSets {
		if !slices.ContainsFunc(need.Sets, func(set int32) bool { return setPieces[set] >= need.Pieces }) {
			names := make([]string, len(need.Sets))
			for i, set := range need.Sets {
				names[i] = fmt.Sprint(set)
				for _, ui := range uiItems {
					if ui.SetId == set {
						names[i] = ui.SetName
						break
					}
				}
			}
			problems = append(problems, fmt.Sprintf("this build must wear %d pieces of %s", need.Pieces, strings.Join(names, " or ")))
		}
	}
	if len(items) > int(proto.ItemSlot_ItemSlotOffHand) {
		mainHand, offHand := items[proto.ItemSlot_ItemSlotMainHand], items[proto.ItemSlot_ItemSlotOffHand]
		if mainHand != nil && mainHand.Id != 0 && offHand != nil && offHand.Id != 0 {
			if item := core.GetItemByID(mainHand.Id); item != nil && item.HandType == proto.HandType_HandTypeTwoHand {
				problems = append(problems, "a two-handed main hand leaves the off hand empty")
			}
		}
	}
	swap := player.GetItemSwap().GetItems()
	if len(swap) > int(core.NumItemSlots) {
		problems = append(problems, fmt.Sprintf("the swap set lists %d slots; there are %d", len(swap), core.NumItemSlots))
	} else {
		// A swap replaces only the slots it lists, so what is worn while swapped is the equipment with those
		// slots replaced, and it must keep the unique-equipped rules too.
		worn := append(make([]*proto.ItemSpec, 0, core.NumItemSlots), legal...)
		worn = append(worn, make([]*proto.ItemSpec, int(core.NumItemSlots)-len(worn))...)
		swapped := false
		for index, item := range swap {
			if item == nil || item.Id == 0 {
				continue
			}
			if problem := ItemProblem(player, spec, proto.ItemSlot(index), item, policy); problem != "" {
				problems = append(problems, "swap set: "+problem)
				continue
			}
			worn[index], swapped = item, true
		}
		if swapped {
			problems = append(problems, uniqueProblems(worn, "while swapped: ")...)
			// Upstream unequips the off hand when a swap brings in a two-hander and lists no off hand, but wields
			// both when the swap set lists one.
			mainHand, offHand := proto.ItemSlot_ItemSlotMainHand, proto.ItemSlot_ItemSlotOffHand
			if worn[mainHand] != nil && int(offHand) < len(swap) && swap[offHand] != nil && swap[offHand].Id != 0 {
				if item := core.GetItemByID(worn[mainHand].Id); item != nil && item.HandType == proto.HandType_HandTypeTwoHand {
					problems = append(problems, "while swapped: a two-handed main hand leaves the off hand empty; list no off hand in the swap set")
				}
			}
			problems = append(problems, SwapProblems(player)...)
		}
	}
	problems = append(problems, LateProwlProblems(player.GetRotation())...)
	problems = append(problems, consumableProblems(player, spec, policy)...)
	problems = append(problems, shoutSetProblems(player, legal)...)
	return append(problems, UncastableProblems(request)...)
}

// shoutSetProblems refuses the warrior option that adds Battlegear of Wrath's three-piece bonus (30 attack
// power on the warrior's own Battle Shout) unless three pieces are worn. Upstream takes the option at its word,
// and wearing the set sets it anyway.
func shoutSetProblems(player *proto.Player, worn []*proto.ItemSpec) []string {
	if !player.GetDpsWarrior().GetOptions().GetClassOptions().GetHasBsT2() &&
		!player.GetProtectionWarrior().GetOptions().GetClassOptions().GetHasBsT2() {
		return nil
	}
	pieces := 0
	for _, spec := range worn {
		if spec == nil {
			continue
		}
		if item := core.GetItemByID(spec.Id); item != nil && item.SetName == "Battlegear of Wrath" {
			pieces++
		}
	}
	if pieces >= 3 {
		return nil
	}
	return []string{"hasBsT2 (Battlegear of Wrath's 3-piece bonus on Battle Shout) needs three pieces of the set worn"}
}

// uniqueProblems reports items worn together against their unique-equipped rules: one copy of a unique item, and
// one item of each unique-equipped category.
func uniqueProblems(items []*proto.ItemSpec, prefix string) []string {
	problems := []string{}
	seen := map[int32]int{}
	limits := map[int32]string{}
	for _, item := range items {
		if item == nil || item.Id == 0 {
			continue
		}
		ui := uiItems[item.Id]
		name := fmt.Sprintf("%s (%d)", ui.Name, ui.Id)
		seen[item.Id]++
		if ui.Unique && seen[item.Id] > 1 {
			problems = append(problems, fmt.Sprintf("%s%s is unique-equipped", prefix, name))
		}
		if ui.LimitCategory != 0 {
			if other, ok := limits[ui.LimitCategory]; ok {
				problems = append(problems, fmt.Sprintf("%s%s shares a unique-equipped category with %s", prefix, name, other))
			}
			limits[ui.LimitCategory] = name
		}
	}
	return problems
}

// wellFedCategory is the spell category of foods that give Well Fed.
const wellFedCategory = 11

func consumableProblems(player *proto.Player, spec proto.Spec, policy Policy) []string {
	consumables := player.GetConsumables()
	if consumables == nil {
		return nil
	}
	type field struct {
		name  string
		ids   []int32
		kinds []proto.ConsumableType
	}
	potion := []proto.ConsumableType{proto.ConsumableType_ConsumableTypePotion}
	imbue := []proto.ConsumableType{proto.ConsumableType_ConsumableTypeImbue}
	weaponImbue := []proto.ConsumableType{proto.ConsumableType_ConsumableTypeWeaponImbue}
	fields := []field{
		{"flaskId", []int32{consumables.FlaskId}, []proto.ConsumableType{proto.ConsumableType_ConsumableTypeFlask}},
		{"foodId", []int32{consumables.FoodId}, []proto.ConsumableType{proto.ConsumableType_ConsumableTypeFood}},
		{"elixirIds", consumables.ElixirIds, nil},
		{"conjuredId", []int32{consumables.ConjuredId}, []proto.ConsumableType{proto.ConsumableType_ConsumableTypeConjured}},
		{"conjuredItems", consumables.ConjuredItems, []proto.ConsumableType{proto.ConsumableType_ConsumableTypeConjured}},
		{"explosiveId", []int32{consumables.ExplosiveId}, []proto.ConsumableType{proto.ConsumableType_ConsumableTypeExplosive}},
		{"potions", consumables.Potions, potion},
		{"resourcePotId", []int32{consumables.ResourcePotId}, potion},
		{"offensivePotId", []int32{consumables.OffensivePotId}, potion},
		{"defensivePotId", []int32{consumables.DefensivePotId}, potion},
		{"mhImbueId", []int32{consumables.MhImbueId}, imbue},
		{"ohImbueId", []int32{consumables.OhImbueId}, imbue},
		{"mhWeaponImbueId", []int32{consumables.MhWeaponImbueId}, weaponImbue},
		{"ohWeaponImbueId", []int32{consumables.OhWeaponImbueId}, weaponImbue},
		{"extraIds", consumables.ExtraIds, nil},
	}
	problems := []string{}
	groups := map[string]string{}
	flasks := []string{}
	// Foods in the food spell category give Well Fed, which only one can provide; upstream records no
	// stacking group for them, so a second one in extraIds would otherwise count. Dragonbreath Chili and
	// other foods outside the category stack with it.
	wellFed := []string{}
	for _, f := range fields {
		for _, id := range f.ids {
			if id == 0 {
				continue
			}
			c := uiConsumable[id]
			if c == nil {
				problems = append(problems, fmt.Sprintf("%s: consumable %d is not in the database", f.name, id))
				continue
			}
			name := fmt.Sprintf("%s (%d)", c.Name, c.Id)
			if f.kinds == nil && (c.Type == proto.ConsumableType_ConsumableTypeFlask || c.Type == proto.ConsumableType_ConsumableTypePotion) {
				problems = append(problems, fmt.Sprintf("%s: %s belongs in %s", f.name, name, map[bool]string{true: "flaskId", false: "a potion field"}[c.Type == proto.ConsumableType_ConsumableTypeFlask]))
			}
			if f.kinds != nil && !slices.Contains(f.kinds, c.Type) {
				problems = append(problems, fmt.Sprintf("%s: %s is a %s", f.name, name, strings.TrimPrefix(c.Type.String(), "ConsumableType")))
			}
			if slices.Contains(policy.DenyConsumables, id) {
				problems = append(problems, fmt.Sprintf("%s is not obtainable", name))
			}
			if len(c.ClassAllowlist) > 0 && !slices.Contains(c.ClassAllowlist, player.Class) {
				problems = append(problems, fmt.Sprintf("%s is restricted to other classes", name))
			}
			if len(c.RaceAllowlist) > 0 && !slices.Contains(c.RaceAllowlist, player.Race) {
				problems = append(problems, fmt.Sprintf("%s is restricted to other races", name))
			}
			if !hasProfession(player, c.RequiredProfession) {
				problems = append(problems, fmt.Sprintf("%s needs %s", name, c.RequiredProfession))
			}
			if c.Type == proto.ConsumableType_ConsumableTypeFlask {
				flasks = append(flasks, c.Name)
			}
			if c.Type == proto.ConsumableType_ConsumableTypeFood && c.GroupKey == "" && c.CategoryId == wellFedCategory {
				wellFed = append(wellFed, c.Name)
			}
			groupKey, groupName := c.GroupKey, c.GroupName
			if same := uiConsumable[policy.ConsumableGroups[fmt.Sprint(id)]]; same != nil {
				groupKey, groupName = same.GroupKey, same.GroupName
			}
			if groupKey != "" && f.name != "resourcePotId" && f.name != "offensivePotId" && f.name != "defensivePotId" && f.name != "potions" {
				if other, ok := groups[groupKey]; ok && other != c.Name {
					problems = append(problems, fmt.Sprintf("%s and %s do not stack (%s)", other, c.Name, groupName))
				}
				groups[groupKey] = c.Name
			}
		}
	}
	if len(flasks) > 1 {
		problems = append(problems, fmt.Sprintf("only one flask applies: %s", strings.Join(flasks, ", ")))
	}
	if len(wellFed) > 1 {
		problems = append(problems, fmt.Sprintf("only one Well Fed food applies: %s", strings.Join(wellFed, ", ")))
	}
	// Upstream skips a stone or oil whose item masks refuse the weapon (applyTemporaryEnchant), so it would
	// score nothing; name the mismatch instead.
	for _, hand := range []struct {
		field string
		id    int32
		slot  proto.ItemSlot
	}{{"mhImbueId", consumables.MhImbueId, proto.ItemSlot_ItemSlotMainHand}, {"ohImbueId", consumables.OhImbueId, proto.ItemSlot_ItemSlotOffHand}} {
		if hand.id == 0 || uiConsumable[hand.id] == nil {
			continue
		}
		consumable := core.GetConsumableByID(hand.id)
		var item *core.Item
		if items := player.GetEquipment().GetItems(); int(hand.slot) < len(items) && items[hand.slot].GetId() != 0 {
			item = core.GetItemByID(items[hand.slot].Id)
		}
		if consumable.TemporaryEnchant != nil && item != nil && !consumable.TakesItem(hand.slot, *item) {
			problems = append(problems, fmt.Sprintf("%s: %s (%d) cannot go on %s", hand.field, uiConsumable[hand.id].Name, hand.id, item.Name))
		}
	}
	_ = spec
	return problems
}

// CastProblems lists the denied spell ranks the first player cast in the simulated fights.
func CastProblems(result *proto.RaidSimResult, policy Policy) []string {
	problems := []string{}
	if len(policy.DenySpells) == 0 || len(result.GetRaidMetrics().GetParties()) == 0 {
		return problems
	}
	party := result.GetRaidMetrics().GetParties()[0]
	if len(party.GetPlayers()) == 0 {
		return problems
	}
	for _, action := range party.GetPlayers()[0].GetActions() {
		reason, denied := policy.DenySpells[action.GetId().GetSpellId()]
		if !denied {
			continue
		}
		casts := int32(0)
		for _, target := range action.GetTargets() {
			casts += target.GetCasts()
		}
		if casts > 0 {
			problems = append(problems, fmt.Sprintf("the rotation casts spell %d: %s", action.GetId().GetSpellId(), reason))
		}
	}
	return problems
}
