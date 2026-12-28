package server

import (
	"strconv"
	"time"
)

// decidedNow is the decided-at stamp a fixture's approval carries: the moment the test ran, so
// the approval is as young as a real one and the age bound (policy.approval_max_age_secs) is
// not what these walls measure.
var decidedNow = strconv.FormatInt(time.Now().UnixMilli(), 10)
