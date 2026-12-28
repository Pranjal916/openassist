package policy

import "fmt"

// The audit log's fairness bounds, as the policy file may set them. BaseReservedKeys is the queues
// that always exist whatever the hop table says; the ceilings are the sanest the auditor can be
// asked to size itself for, because both values are allocated up front (the live-key map, and a
// channel per reserved key).
const (
	BaseReservedKeys           = 3
	MaxLiveCallerKeysCeiling   = 100_000
	PerCallerQueueDepthCeiling = 10_000
)

// ValidateFairness is the one check of the two audit bounds: LoadPolicy runs it with the three
// fixed keys, audit.Limits.Validate with the fixed keys plus the hop table's callers. It names the
// policy key at fault.
func ValidateFairness(maxLiveCallerKeys, perCallerQueueDepth, reserved int) error {
	if maxLiveCallerKeys <= 0 {
		return fmt.Errorf("max_live_caller_keys is required and must be a positive integer, got %d",
			maxLiveCallerKeys)
	}
	if maxLiveCallerKeys > MaxLiveCallerKeysCeiling {
		return fmt.Errorf("max_live_caller_keys must be at most %d, got %d",
			MaxLiveCallerKeysCeiling, maxLiveCallerKeys)
	}
	if maxLiveCallerKeys <= reserved {
		return fmt.Errorf("max_live_caller_keys must be greater than the %d reserved keys "+
			"(%d fixed, the rest one per hop-table caller), got %d",
			reserved, BaseReservedKeys, maxLiveCallerKeys)
	}
	if perCallerQueueDepth <= 0 {
		return fmt.Errorf("per_caller_queue_depth is required and must be a positive integer, got %d",
			perCallerQueueDepth)
	}
	if perCallerQueueDepth > PerCallerQueueDepthCeiling {
		return fmt.Errorf("per_caller_queue_depth must be at most %d, got %d",
			PerCallerQueueDepthCeiling, perCallerQueueDepth)
	}
	return nil
}
