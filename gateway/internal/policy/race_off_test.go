//go:build !race

package policy

// raceOn is true when the tests run under the race detector, which slows the readers several times over.
const raceOn = false
