package main

import (
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	goproto "google.golang.org/protobuf/proto"
)

// UncastableProblems lists the rotation's casts of spells the character knows but a rotation may not cast. The
// simulator's spell lookup falls back to spells without the APL flag so that values can read them (a queued
// attack's own strike, say, for its cooldown), and a cast action then fires them directly: Heroic Strike's
// strike, cast outright, skips the next-swing queue and adds an attack the game never makes. The web sim offers
// only castable spells to cast.
func UncastableProblems(request *proto.RaidSimRequest) []string {
	player := request.GetRaid().GetParties()[0].GetPlayers()[0]
	rotation := player.GetRotation()
	if rotation == nil || rotation.GetType() != proto.APLRotation_TypeAPL {
		return nil
	}
	copied := goproto.Clone(request).(*proto.RaidSimRequest)
	stats := core.ComputeStats(&proto.ComputeStatsRequest{Raid: copied.Raid, Encounter: copied.Encounter})
	if stats.GetErrorResult() != "" || len(stats.GetRaidStats().GetParties()) == 0 ||
		len(stats.GetRaidStats().GetParties()[0].GetPlayers()) == 0 {
		return nil
	}
	known := map[core.ActionID]bool{} // action -> castable
	for _, spell := range stats.GetRaidStats().GetParties()[0].GetPlayers()[0].GetMetadata().GetSpells() {
		id := core.ProtoToActionID(spell.GetId())
		known[id] = known[id] || spell.GetIsCastable()
	}
	problems := []string{}
	seen := map[core.ActionID]bool{}
	check := func(id *proto.ActionID) {
		if id == nil {
			return
		}
		action := core.ProtoToActionID(id)
		if castable, ok := known[action]; ok && !castable && !seen[action] {
			seen[action] = true
			problems = append(problems, fmt.Sprintf("the rotation casts %s, which a rotation cannot cast (the game casts it itself)", action))
		}
	}
	var visit func(action *proto.APLAction)
	visit = func(action *proto.APLAction) {
		if action == nil {
			return
		}
		check(action.GetCastSpell().GetSpellId())
		check(action.GetCastFriendlySpell().GetSpellId())
		check(action.GetChannelSpell().GetSpellId())
		check(action.GetMultidot().GetSpellId())
		check(action.GetStrictMultidot().GetSpellId())
		for _, child := range action.GetSequence().GetActions() {
			visit(child)
		}
		for _, child := range action.GetStrictSequence().GetActions() {
			visit(child)
		}
	}
	for _, item := range rotation.GetPrepullActions() {
		visit(item.GetAction())
	}
	for _, item := range rotation.GetPriorityList() {
		visit(item.GetAction())
	}
	for _, group := range rotation.GetGroups() {
		for _, item := range group.GetActions() {
			visit(item.GetAction())
		}
	}
	return problems
}

// SwapProblems lists swap-set items the game would not let the rotation equip. Only weapons (main hand, off hand,
// ranged) can be changed in combat, so a swap set that lists any other slot is refused when the rotation swaps
// during the fight: an item swap in the priority list or in a group. Swaps among the pre-pull actions happen out of
// combat and may change any slot.
//
// A swap set that lists an off hand but no main hand is refused too: upstream's enableItemSwap swaps the main
// hand slot with the off hand, so the swap leaves the character unarmed in the main hand, which the game never
// does. The set must name the main hand, the worn one to keep it.
func SwapProblems(player *proto.Player) []string {
	swap := player.GetItemSwap().GetItems()
	rotation := player.GetRotation()
	if len(swap) == 0 || rotation == nil || rotation.GetType() != proto.APLRotation_TypeAPL {
		return nil
	}
	listed := func(slot proto.ItemSlot) bool {
		return int(slot) < len(swap) && swap[slot] != nil && swap[slot].Id != 0
	}
	equipment := player.GetEquipment().GetItems()
	mainHand := proto.ItemSlot_ItemSlotMainHand
	wearsMainHand := int(mainHand) < len(equipment) && equipment[mainHand] != nil && equipment[mainHand].Id != 0
	var problems []string
	if listed(proto.ItemSlot_ItemSlotOffHand) && !listed(mainHand) && wearsMainHand {
		item := equipment[mainHand].Id
		problems = append(problems, fmt.Sprintf("the swap set lists an off hand but no main hand, so the swap would "+
			"unequip %s (%d); list the main hand in the swap set, the same item to keep it", uiItems[item].Name, item))
	}
	var swaps func(action *proto.APLAction) bool
	swaps = func(action *proto.APLAction) bool {
		if action == nil {
			return false
		}
		if action.GetItemSwap() != nil {
			return true
		}
		for _, child := range append(action.GetSequence().GetActions(), action.GetStrictSequence().GetActions()...) {
			if swaps(child) {
				return true
			}
		}
		return false
	}
	inCombat := false
	for _, item := range rotation.GetPriorityList() {
		inCombat = inCombat || swaps(item.GetAction())
	}
	for _, group := range rotation.GetGroups() {
		for _, item := range group.GetActions() {
			inCombat = inCombat || swaps(item.GetAction())
		}
	}
	reason := "the rotation swaps during the fight"
	if !inCombat {
		if at, ok := swapDuringBloodrage(rotation); ok {
			inCombat, reason = true, fmt.Sprintf("a swap at %v falls while Bloodrage keeps the warrior in combat", at)
		}
	}
	if !inCombat {
		return problems
	}
	for index, item := range swap {
		slot := proto.ItemSlot(index)
		if item == nil || item.Id == 0 || slot == proto.ItemSlot_ItemSlotMainHand || slot == proto.ItemSlot_ItemSlotOffHand ||
			slot == proto.ItemSlot_ItemSlotRanged {
			continue
		}
		problems = append(problems, fmt.Sprintf("only weapons can be swapped in combat: the swap set lists %s (%d) in %s, and %s",
			uiItems[item.Id].Name, item.Id, slotName(slot), reason))
	}
	return problems
}

// swapDuringBloodrage reports a pre-pull item swap made while a pre-pull Bloodrage keeps the warrior in combat
// (its 10 s; see bloodrageKeepsInCombat). The swaps are the pre-pull itemSwap actions: a set swapped in before the
// pull stays on into the fight until an Item Swap: Main runs, and armor never changes in combat, so nothing else
// swaps armor around the pull. Times that are not constants are skipped.
func swapDuringBloodrage(rotation *proto.APLRotation) (time.Duration, bool) {
	const window = 10 * time.Second
	var contains func(action *proto.APLAction, match func(*proto.APLAction) bool) bool
	contains = func(action *proto.APLAction, match func(*proto.APLAction) bool) bool {
		if action == nil {
			return false
		}
		if match(action) {
			return true
		}
		for _, child := range append(action.GetSequence().GetActions(), action.GetStrictSequence().GetActions()...) {
			if contains(child, match) {
				return true
			}
		}
		return false
	}
	isBloodrage := func(a *proto.APLAction) bool { return a.GetCastSpell().GetSpellId().GetSpellId() == bloodrageID }
	isSwap := func(a *proto.APLAction) bool { return a.GetItemSwap() != nil }
	var bloodrages, swapTimes []time.Duration
	for _, item := range rotation.GetPrepullActions() {
		if item.GetHide() {
			continue
		}
		at, ok := constDuration(item.GetDoAtValue())
		if !ok {
			continue
		}
		if contains(item.GetAction(), isBloodrage) {
			bloodrages = append(bloodrages, at)
		}
		if contains(item.GetAction(), isSwap) {
			swapTimes = append(swapTimes, at)
		}
	}
	for _, at := range swapTimes {
		for _, start := range bloodrages {
			if at >= start && at < start+window {
				return at, true
			}
		}
	}
	return 0, false
}

// prowlIDs are Prowl's ranks.
var prowlIDs = map[int32]bool{5215: true, 6783: true, 9913: true}

// LateProwlProblems refuses a pre-pull Prowl cast later than one second before the pull. Upstream pauses melee while
// Prowl is up and resumes it when an opener breaks Prowl, but a Prowl cast in the last second leaves a cat's first
// swings earlier the later it comes, up to about one extra auto attack a fight, which the game does not give: scores
// are equal for Prowl at -21 s and -1 s and rise from there to -0.01 s (feral_nopvp round 4). Times that are not
// constants are skipped.
func LateProwlProblems(rotation *proto.APLRotation) []string {
	var casts func(action *proto.APLAction) bool
	casts = func(action *proto.APLAction) bool {
		if action == nil {
			return false
		}
		if prowlIDs[action.GetCastSpell().GetSpellId().GetSpellId()] {
			return true
		}
		for _, child := range append(action.GetSequence().GetActions(), action.GetStrictSequence().GetActions()...) {
			if casts(child) {
				return true
			}
		}
		return false
	}
	for _, item := range rotation.GetPrepullActions() {
		if item.GetHide() || !casts(item.GetAction()) {
			continue
		}
		if at, ok := constDuration(item.GetDoAtValue()); ok && at > -time.Second {
			return []string{fmt.Sprintf("pre-pull Prowl at %v: cast it at least 1s before the pull; later, the simulator "+
				"lets the first auto attacks land early", at)}
		}
	}
	return nil
}

// constDuration reads a constant APL value as a duration: a Go duration ("-1.5s") or a number of seconds.
func constDuration(value *proto.APLValue) (time.Duration, bool) {
	text := strings.TrimSpace(value.GetConst().GetVal())
	if text == "" {
		return 0, false
	}
	if d, err := time.ParseDuration(text); err == nil {
		return d, true
	}
	if seconds, err := strconv.ParseFloat(text, 64); err == nil {
		return time.Duration(seconds * float64(time.Second)), true
	}
	return 0, false
}
