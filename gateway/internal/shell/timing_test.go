package shell

import "time"

// bestOf3 is how long run takes at its quickest of three runs. A timing wall guards against a reader whose time grows faster than its line, and that growth shows in every run; a busy
// shared CI runner only slows some of them, so the quickest run is the reader's own time and the wall holds without failing on a loaded machine.
func bestOf3(run func()) time.Duration {
	best := time.Duration(-1)
	for range 3 {
		start := time.Now()
		run()
		if took := time.Since(start); best < 0 || took < best {
			best = took
		}
	}
	return best
}

// wall is a timing limit as the test states it, or twenty times that under the race detector (a hosted 4-core runner took 10.3 times the plain limit under it). `make test-go` runs a plain pass of the timing walls as well, so the stated limit is
// still enforced.
func wall(limit time.Duration) time.Duration {
	if raceOn {
		return 20 * limit
	}
	return limit
}
