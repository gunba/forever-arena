package main

import (
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/encoding/protojson"
	goproto "google.golang.org/protobuf/proto"
)

// WaitsKey is the request's top-level field, outside the simulator's message, that lists the arena's waits.
const WaitsKey = "arenaWaits"

// Wait sets how long the rotation holds the GCD for a spell before going down the priority list, instead of
// the engine's fixed spell queue window (core.MaxSpellQueueWindow, 0.4 s), which every cast entry otherwise
// waits. Seconds is a fixed time; Value an APL value read as seconds, for a wait that depends on the fight.
type Wait struct {
	Spell   json.RawMessage `json:"spell"`
	Seconds *float64        `json:"seconds,omitempty"`
	Value   json.RawMessage `json:"value,omitempty"`
}

// splitWaits takes the waits out of a request's JSON and returns the simulator's message and the waits.
func splitWaits(data []byte) ([]byte, []Wait) {
	fields := map[string]json.RawMessage{}
	if err := json.Unmarshal(data, &fields); err != nil {
		fail("request: " + err.Error())
	}
	raw, ok := fields[WaitsKey]
	if !ok {
		return data, nil
	}
	delete(fields, WaitsKey)
	var waits []Wait
	if err := json.Unmarshal(raw, &waits); err != nil {
		fail(WaitsKey + ": " + err.Error())
	}
	rest, err := json.Marshal(fields)
	if err != nil {
		fail(err.Error())
	}
	return rest, waits
}

// CompileWaits writes the waits into the first player's rotation as standard APL conditions, so the build
// plays the same in the web sim, which knows nothing of them. For a wait of W seconds on spell S, each
// top-level entry that casts S, with its own condition C:
//
//   - casts only when S is ready within W: C becomes C and timeToReady(S) <= W. Under 0.4 s this shortens the
//     engine's wait, which still queues S when it is ready within 0.4 s;
//   - holds every later entry that starts the GCD or a cast while C holds and S is ready within W, unless S
//     is within the 0.4 s window and still cannot be cast (its cost, stance or target): those entries gain
//     not(C and timeToReady(S) <= W and (timeToReady(S) > 0.4 s or canCast(S))). Over 0.4 s the GCD then
//     waits for S, while entries off the GCD (Heroic Strike, Cleave, Bloodrage, potions) still go, and the
//     engine queues S once it is within 0.4 s. A wait of 0.4 s plays as no wait.
//
// Conditions are built from the entries as written, before any wait changes them.
func CompileWaits(request *proto.RaidSimRequest, waits []Wait) error {
	if len(waits) == 0 {
		return nil
	}
	player := request.GetRaid().GetParties()[0].GetPlayers()[0]
	rotation := player.GetRotation()
	if rotation == nil || rotation.GetType() != proto.APLRotation_TypeAPL {
		return fmt.Errorf("%s needs an APL rotation", WaitsKey)
	}
	startsGCD := gcdUsers(request)
	groups := map[string]*proto.APLGroup{}
	for _, group := range rotation.GetGroups() {
		groups[group.GetName()] = group
	}
	var holdsGCD func(action *proto.APLAction, seen map[string]bool) bool
	holdsGCD = func(action *proto.APLAction, seen map[string]bool) bool {
		if action == nil {
			return false
		}
		for _, id := range []*proto.ActionID{action.GetCastSpell().GetSpellId(), action.GetChannelSpell().GetSpellId(),
			action.GetCastFriendlySpell().GetSpellId(), action.GetMultidot().GetSpellId(), action.GetStrictMultidot().GetSpellId()} {
			if id != nil && startsGCD(id) {
				return true
			}
		}
		children := append(append([]*proto.APLAction{}, action.GetSequence().GetActions()...), action.GetStrictSequence().GetActions()...)
		if name := action.GetGroupReference().GetGroupName(); name != "" && !seen[name] {
			seen[name] = true
			for _, item := range groups[name].GetActions() {
				if !item.GetHide() {
					children = append(children, item.GetAction())
				}
			}
		}
		for _, child := range children {
			if holdsGCD(child, seen) {
				return true
			}
		}
		return false
	}

	list := rotation.GetPriorityList()
	original := make([]*proto.APLValue, len(list))
	for i, item := range list {
		if c := item.GetAction().GetCondition(); c != nil {
			original[i] = goproto.Clone(c).(*proto.APLValue)
		}
	}
	gates := make([][]*proto.APLValue, len(list)) // conditions each entry gains
	notes := make([]string, len(list))
	for _, wait := range waits {
		spell := &proto.ActionID{}
		if err := protojson.Unmarshal(wait.Spell, spell); err != nil {
			return fmt.Errorf("%s spell: %w", WaitsKey, err)
		}
		limit, text, err := waitValue(wait)
		if err != nil {
			return err
		}
		matched := false
		for i, item := range list {
			id := item.GetAction().GetCastSpell().GetSpellId()
			if item.GetHide() || id == nil || !sameSpell(id, spell) {
				continue
			}
			matched = true
			ready := &proto.APLValue{Value: &proto.APLValue_Cmp{Cmp: &proto.APLValueCompare{
				Op:  proto.APLValueCompare_OpLe,
				Lhs: &proto.APLValue{Value: &proto.APLValue_SpellTimeToReady{SpellTimeToReady: &proto.APLValueSpellTimeToReady{SpellId: goproto.Clone(id).(*proto.ActionID)}}},
				Rhs: goproto.Clone(limit).(*proto.APLValue),
			}}}
			outsideWindow := &proto.APLValue{Value: &proto.APLValue_Cmp{Cmp: &proto.APLValueCompare{
				Op:  proto.APLValueCompare_OpGt,
				Lhs: &proto.APLValue{Value: &proto.APLValue_SpellTimeToReady{SpellTimeToReady: &proto.APLValueSpellTimeToReady{SpellId: goproto.Clone(id).(*proto.ActionID)}}},
				Rhs: &proto.APLValue{Value: &proto.APLValue_Const{Const: &proto.APLValueConst{Val: core.MaxSpellQueueWindow.String()}}},
			}}}
			castable := &proto.APLValue{Value: &proto.APLValue_SpellCanCast{SpellCanCast: &proto.APLValueSpellCanCast{SpellId: goproto.Clone(id).(*proto.ActionID)}}}
			due := conjunction(original[i], ready, &proto.APLValue{Value: &proto.APLValue_Or{Or: &proto.APLValueOr{Vals: []*proto.APLValue{outsideWindow, castable}}}})
			gates[i] = append(gates[i], goproto.Clone(ready).(*proto.APLValue))
			notes[i] = strings.TrimSpace(notes[i] + " [arena wait " + text + "]")
			for j := i + 1; j < len(list); j++ {
				if !list[j].GetHide() && holdsGCD(list[j].GetAction(), map[string]bool{}) {
					gates[j] = append(gates[j], &proto.APLValue{Value: &proto.APLValue_Not{Not: &proto.APLValueNot{Val: goproto.Clone(due).(*proto.APLValue)}}})
				}
			}
		}
		if !matched {
			return fmt.Errorf("%s: no top-level rotation entry casts %s", WaitsKey, core.ProtoToActionID(spell))
		}
	}
	for i, item := range list {
		if len(gates[i]) == 0 {
			continue
		}
		item.Action.Condition = conjunction(append([]*proto.APLValue{item.GetAction().GetCondition()}, gates[i]...)...)
		if notes[i] != "" {
			item.Notes = strings.TrimSpace(item.GetNotes() + " " + notes[i])
		}
	}
	return nil
}

// sameSpell reports whether an entry's spell is the wait's: the same spell, item or other id, and the same tag
// when the wait names one.
func sameSpell(entry, wait *proto.ActionID) bool {
	a, b := core.ProtoToActionID(entry), core.ProtoToActionID(wait)
	return a.SpellID == b.SpellID && a.ItemID == b.ItemID && a.OtherID == b.OtherID && (b.Tag == 0 || a.Tag == b.Tag)
}

// waitValue is the wait as an APL value of seconds, and as text for the entry's notes.
func waitValue(wait Wait) (*proto.APLValue, string, error) {
	switch {
	case wait.Seconds != nil && wait.Value == nil:
		if *wait.Seconds < 0 || *wait.Seconds > 30 {
			return nil, "", fmt.Errorf("%s seconds must be 0-30", WaitsKey)
		}
		text := strconv.FormatFloat(*wait.Seconds, 'f', -1, 64) + "s"
		return &proto.APLValue{Value: &proto.APLValue_Const{Const: &proto.APLValueConst{Val: text}}}, text, nil
	case wait.Seconds == nil && wait.Value != nil:
		value := &proto.APLValue{}
		if err := protojson.Unmarshal(wait.Value, value); err != nil {
			return nil, "", fmt.Errorf("%s value: %w", WaitsKey, err)
		}
		return value, "dynamic", nil
	}
	return nil, "", fmt.Errorf("%s: give each wait seconds or a value, not both", WaitsKey)
}

// conjunction is the and of the values that are set; nil when none is.
func conjunction(values ...*proto.APLValue) *proto.APLValue {
	set := []*proto.APLValue{}
	for _, value := range values {
		if value != nil {
			set = append(set, value)
		}
	}
	switch len(set) {
	case 0:
		return nil
	case 1:
		return set[0]
	}
	return &proto.APLValue{Value: &proto.APLValue_And{And: &proto.APLValueAnd{Vals: set}}}
}

// gcdUsers reports, for an action id, whether the first player's spell for it starts the GCD, has a cast time
// or channels: the casts a held GCD keeps back. It resolves ids as the rotation does, preferring spells an APL
// may cast. Unknown ids count as starting the GCD.
func gcdUsers(request *proto.RaidSimRequest) func(*proto.ActionID) bool {
	copied := goproto.Clone(request).(*proto.RaidSimRequest)
	env, _, _ := core.NewEnvironment(copied.Raid, copied.Encounter, false, true)
	character := env.Raid.Parties[0].Players[0].GetCharacter()
	return func(id *proto.ActionID) bool {
		if id.GetOtherId() != proto.OtherAction_OtherActionNone {
			return false // placeholders such as the resource potion are items off the GCD
		}
		action := core.ProtoToActionID(id)
		var spell *core.Spell
		for _, s := range character.Spellbook {
			if s.ActionID.SameAction(action) && s.Flags.Matches(core.SpellFlagAPL) {
				spell = s
				break
			}
		}
		if spell == nil {
			spell = character.GetSpell(action)
		}
		if spell == nil {
			return true
		}
		return spell.DefaultCast.GCD > 0 || spell.DefaultCast.CastTime > 0 || spell.Flags.Matches(core.SpellFlagChanneled)
	}
}
