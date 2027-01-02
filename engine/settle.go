package main

import (
	"strconv"

	"github.com/wowsims/forever/sim/core"
	"github.com/wowsims/forever/sim/core/proto"
	goproto "google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protoreflect"
)

// settleEnemies returns a copy of the request whose rotations have the number of enemies put in and the conditions it
// decides worked out. The fights are the same and take less time: most of a simulation goes into reading conditions,
// and a rotation for any number of enemies holds many that can never be true in a given fight. Where the arena's enemies
// come and go (loggedAddID), only what holds for every number the fight can have is worked out. A request with another
// scripted enemy, which may come or go too, comes back as it is.
//
// And and Or keep a settled operand beside the open ones: upstream drops a value it cannot resolve, and one left alone
// would take its And or Or with it.
func settleEnemies(request *proto.RaidSimRequest) *proto.RaidSimRequest {
	least, most := 0, len(request.Encounter.Targets)
	for _, target := range request.Encounter.Targets {
		// Only a target's script enables or disables targets. A bare enemy's does neither.
		preset := core.GetPresetTargetWithID(target.Id)
		switch {
		case target.Id == loggedAddID:
		case target.DisabledAtStart || target.Id != bareEnemyID && preset != nil && preset.AI != nil:
			return request
		default:
			least++
		}
	}
	request = goproto.Clone(request).(*proto.RaidSimRequest)
	for _, party := range request.Raid.Parties {
		for _, player := range party.Players {
			rotation := player.GetRotation()
			if rotation == nil {
				continue
			}
			s := settler{least: least, most: most, variables: map[string]*proto.APLValue{}, warrior: player.Class == proto.Class_ClassWarrior}
			hidden := groupVariables(rotation.ProtoReflect(), map[string]bool{})
			for _, variable := range rotation.ValueVariables {
				variable.Value = s.value(variable.Value)
				if variable.Value.GetConst() != nil && !hidden[variable.Name] {
					s.variables[variable.Name] = variable.Value
				}
			}
			s.message(rotation.ProtoReflect())
		}
	}
	return request
}

// groupVariables adds to names the variables that the message's groups declare and its references to groups set. Inside
// a group they hide the rotation's variables of the same name.
func groupVariables(message protoreflect.Message, names map[string]bool) map[string]bool {
	var variables []*proto.APLValueVariable
	switch m := message.Interface().(type) {
	case *proto.APLGroup:
		variables = m.Variables
	case *proto.APLActionGroupReference:
		variables = m.Variables
	}
	for _, variable := range variables {
		names[variable.Name] = true
	}
	message.Range(func(field protoreflect.FieldDescriptor, held protoreflect.Value) bool {
		if field.Kind() == protoreflect.MessageKind && field.IsList() {
			for i := range held.List().Len() {
				groupVariables(held.List().Get(i).Message(), names)
			}
		} else if field.Kind() == protoreflect.MessageKind && !field.IsMap() {
			groupVariables(held.Message(), names)
		}
		return true
	})
	return names
}

// never is false in every fight, which upstream does not see. Upstream drops an entry whose condition is constant and
// false, and a rotation that holds a Move looks for its next action at other times than one without.
func never() *proto.APLValue {
	return &proto.APLValue{Value: &proto.APLValue_Cmp{Cmp: &proto.APLValueCompare{
		Op:  proto.APLValueCompare_OpLt,
		Lhs: &proto.APLValue{Value: &proto.APLValue_NumberTargets{NumberTargets: &proto.APLValueNumberTargets{}}},
		Rhs: constant("0"),
	}}}
}

type settler struct {
	least, most int                        // how many enemies there can be
	variables   map[string]*proto.APLValue // the rotation's variables that are constant
	// A warrior's spells that can never be cast are dropped, a third of the time saved. Without them every warrior build
	// fights as before, but two rogue presets differ by a cast or two in some fights, for a reason not found.
	warrior bool
}

func constant(value string) *proto.APLValue {
	return &proto.APLValue{Value: &proto.APLValue_Const{Const: &proto.APLValueConst{Val: value}}}
}

// truth is the value of a true or false constant.
func truth(value *proto.APLValue) (is bool, settled bool) {
	text := value.GetConst().GetVal()
	return text == "true", text == "true" || text == "false"
}

// value is the APL value with what is settled worked out; nil stays nil.
func (s settler) value(value *proto.APLValue) *proto.APLValue {
	if value == nil {
		return nil
	}
	switch v := value.Value.(type) {
	case *proto.APLValue_NumberTargets:
		if s.least == s.most {
			return constant(strconv.Itoa(s.most))
		}
	case *proto.APLValue_VariableRef:
		if settled := s.variables[v.VariableRef.Name]; settled != nil {
			return settled
		}
	case *proto.APLValue_And:
		vals, decided := s.operands(v.And.Vals, false)
		if decided != nil {
			return decided
		}
		v.And.Vals = vals
	case *proto.APLValue_Or:
		vals, decided := s.operands(v.Or.Vals, true)
		if decided != nil {
			return decided
		}
		v.Or.Vals = vals
	case *proto.APLValue_Not:
		v.Not.Val = s.value(v.Not.Val)
		if is, settled := truth(v.Not.Val); settled {
			return constant(strconv.FormatBool(!is))
		}
	case *proto.APLValue_Cmp:
		v.Cmp.Lhs, v.Cmp.Rhs = s.value(v.Cmp.Lhs), s.value(v.Cmp.Rhs)
		if is, known := s.compareAll(v.Cmp); known {
			return constant(strconv.FormatBool(is))
		}
	default:
		s.message(value.ProtoReflect())
	}
	return value
}

// operands settles the operands of an And (decisive false) or an Or (decisive true). It returns the constant the whole
// comes to, or the operands still open with the settled ones merged into one.
func (s settler) operands(vals []*proto.APLValue, decisive bool) (open []*proto.APLValue, decided *proto.APLValue) {
	merged := false
	for _, val := range vals {
		val = s.value(val)
		is, settled := truth(val)
		if !settled {
			open = append(open, val)
			continue
		}
		if is == decisive {
			return nil, constant(strconv.FormatBool(decisive))
		}
		merged = true
	}
	if merged && len(open) == 0 {
		return nil, constant(strconv.FormatBool(!decisive))
	}
	if merged {
		open = append(open, constant(strconv.FormatBool(!decisive)))
	}
	return open, nil
}

// compareAll is what a comparison of whole numbers, or of the number of enemies with one, comes to, when it comes to the
// same for every number of enemies there can be.
func (s settler) compareAll(cmp *proto.APLValueCompare) (is bool, known bool) {
	for enemies := s.least; enemies <= s.most; enemies++ {
		number := func(value *proto.APLValue) (int, bool) {
			if value.GetNumberTargets() != nil {
				return enemies, true
			}
			n, err := strconv.Atoi(value.GetConst().GetVal())
			return n, err == nil
		}
		lhs, okL := number(cmp.Lhs)
		rhs, okR := number(cmp.Rhs)
		if !okL || !okR {
			return false, false
		}
		one, comparable := compare(lhs, cmp.Op, rhs)
		if !comparable || enemies > s.least && one != is {
			return false, false
		}
		is = one
	}
	return is, true
}

func compare(lhs int, op proto.APLValueCompare_ComparisonOperator, rhs int) (is bool, known bool) {
	switch op {
	case proto.APLValueCompare_OpEq:
		return lhs == rhs, true
	case proto.APLValueCompare_OpNe:
		return lhs != rhs, true
	case proto.APLValueCompare_OpLt:
		return lhs < rhs, true
	case proto.APLValueCompare_OpLe:
		return lhs <= rhs, true
	case proto.APLValueCompare_OpGt:
		return lhs > rhs, true
	case proto.APLValueCompare_OpGe:
		return lhs >= rhs, true
	}
	return false, false
}

// message settles every APL value inside a message.
func (s settler) message(message protoreflect.Message) {
	defer func() {
		if action, ok := message.Interface().(*proto.APLAction); ok {
			is, settled := truth(action.Condition)
			if settled && !is && !(s.warrior && action.GetCastSpell() != nil) {
				action.Condition = never()
			}
		}
	}()
	message.Range(func(field protoreflect.FieldDescriptor, held protoreflect.Value) bool {
		if field.Kind() != protoreflect.MessageKind || field.IsMap() {
			return true
		}
		if field.IsList() {
			list := held.List()
			for i := range list.Len() {
				if value, ok := list.Get(i).Message().Interface().(*proto.APLValue); ok {
					list.Set(i, protoreflect.ValueOfMessage(s.value(value).ProtoReflect()))
				} else {
					s.message(list.Get(i).Message())
				}
			}
			return true
		}
		if value, ok := held.Message().Interface().(*proto.APLValue); ok {
			message.Set(field, protoreflect.ValueOfMessage(s.value(value).ProtoReflect()))
		} else {
			s.message(held.Message())
		}
		return true
	})
}
