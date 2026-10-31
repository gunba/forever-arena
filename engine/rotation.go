package main

import (
	"fmt"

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
func SwapProblems(player *proto.Player) []string {
	swap := player.GetItemSwap().GetItems()
	rotation := player.GetRotation()
	if len(swap) == 0 || rotation == nil || rotation.GetType() != proto.APLRotation_TypeAPL {
		return nil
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
	if !inCombat {
		return nil
	}
	problems := []string{}
	for index, item := range swap {
		slot := proto.ItemSlot(index)
		if item == nil || item.Id == 0 || slot == proto.ItemSlot_ItemSlotMainHand || slot == proto.ItemSlot_ItemSlotOffHand ||
			slot == proto.ItemSlot_ItemSlotRanged {
			continue
		}
		problems = append(problems, fmt.Sprintf("only weapons can be swapped in combat: the swap set lists %s (%d) in %s, and the "+
			"rotation swaps during the fight", uiItems[item.Id].Name, item.Id, slotName(slot)))
	}
	return problems
}
