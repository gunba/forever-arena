package main

import (
	"errors"
	"time"

	"github.com/wowsims/forever/sim/core/proto"
	googleProto "google.golang.org/protobuf/proto"
)

// splitRequest divides a request's fights into at most count copies of it for parallel runs: the first takes the
// remainder, and each starts its seed where the previous one's fights end, so fight i keeps seed RandomSeed+i
// however the fights are split. A request without a seed gets one from the clock. Upstream's
// SplitSimRequestForConcurrency did this until 9a66a21e46, which runs a fixed count in blocks instead.
func splitRequest(request *proto.RaidSimRequest, count int32) ([]*proto.RaidSimRequest, error) {
	if count <= 0 {
		return nil, errors.New("split count can't be 0 or negative")
	}
	iterations := request.SimOptions.Iterations
	if iterations <= 0 {
		return nil, errors.New("iterations can't be 0 or negative")
	}
	if request.SimOptions.RandomSeed == 0 {
		request.SimOptions.RandomSeed = time.Now().UnixNano()
	}
	count = min(count, iterations)
	parts := make([]*proto.RaidSimRequest, count)
	seed := request.SimOptions.RandomSeed
	for i := range parts {
		part := googleProto.Clone(request).(*proto.RaidSimRequest)
		part.SimOptions.Iterations = iterations / count
		if i == 0 {
			part.SimOptions.Iterations += iterations % count
		} else {
			part.SimOptions.DebugFirstIteration = false
		}
		part.SimOptions.RandomSeed = seed
		seed += int64(part.SimOptions.Iterations)
		parts[i] = part
	}
	return parts, nil
}
