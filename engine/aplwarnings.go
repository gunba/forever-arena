package main

import (
	"fmt"

	"github.com/wowsims/forever/sim/core/proto"
	"google.golang.org/protobuf/reflect/protoreflect"
)

// giveValuesUUIDs gives every APL value in m that has no UUID one of its own. Upstream records some of a
// value's validation messages (a bool in a math operation, for one) only under the value's UUID, which the web
// UI assigns and hand-written rotations lack; without one the value is dropped from the rotation and nothing
// warns.
func giveValuesUUIDs(m protoreflect.Message, next *int) {
	if value, ok := m.Interface().(*proto.APLValue); ok && value.Uuid == nil {
		*next++
		value.Uuid = &proto.UUID{Value: fmt.Sprintf("arena-%d", *next)}
	}
	m.Range(func(field protoreflect.FieldDescriptor, v protoreflect.Value) bool {
		switch {
		case field.IsMap():
			if field.MapValue().Message() != nil {
				v.Map().Range(func(_ protoreflect.MapKey, item protoreflect.Value) bool {
					giveValuesUUIDs(item.Message(), next)
					return true
				})
			}
		case field.IsList():
			if field.Message() != nil {
				for i := 0; i < v.List().Len(); i++ {
					giveValuesUUIDs(v.List().Get(i).Message(), next)
				}
			}
		case field.Message() != nil:
			giveValuesUUIDs(v.Message(), next)
		}
		return true
	})
}
