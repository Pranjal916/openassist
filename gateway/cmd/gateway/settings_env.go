package main

import (
	"crypto/ed25519"
	"encoding/json"
	"fmt"
	"log"
	"math"
	"os"
	"strconv"
	"strings"
	"time"

	"openassist/gateway/internal/exectoken"
	"openassist/gateway/internal/server"
)

// DefaultTurnGrace is how long a capability answers OK after /turns/end when nothing says
// otherwise. It stays short: a capability that outlives its turn is a bearer nobody is using.
const DefaultTurnGrace = 5 * time.Second

// turnGraceFromEnv is how long a capability answers OK after /turns/end: the window a call
// already in flight needs to land. Env only (no flag, no settings-file key), read at start, so
// a restart applies a change (a /reload that lowers the bound under it is refused). A value
// that is not a positive number, or is over boxes.turn_grace_secs_max, refuses to start naming
// both keys. A policy written before the bound existed still starts on the default; setting
// the variable then refuses, since there is no bound to hold it to.
func turnGraceFromEnv(boxes json.RawMessage) (time.Duration, error) {
	raw := strings.TrimSpace(os.Getenv("OPENASSIST_TURN_GRACE_S"))
	grace, set := DefaultTurnGrace, raw != ""
	if set {
		secs, err := strconv.ParseFloat(raw, 64)
		if err != nil || secs <= 0 || math.IsNaN(secs) || math.IsInf(secs, 0) {
			return 0, fmt.Errorf("OPENASSIST_TURN_GRACE_S=%q must be a number of seconds above 0", raw)
		}
		grace = time.Duration(secs * float64(time.Second))
	}
	if err := server.CheckTurnGrace(grace, set, boxes); err != nil {
		return 0, err
	}
	return grace, nil
}

// execSigningKeyFromEnv is the sentinel's exec-ticket signing key, nil when none is configured.
func execSigningKeyFromEnv() ed25519.PrivateKey {
	// Non-fatal when empty or malformed: a gateway that cannot sign mints no exec ticket at
	// all, and the runner requires one, so this fails closed without the process refusing to
	// start over a lever that may be legitimately unset (the host lane has no runner to hand
	// one to).
	var execSigningKey ed25519.PrivateKey
	if raw := strings.TrimSpace(os.Getenv("OPENASSIST_EXEC_SIGNING_KEY")); raw != "" {
		key, err := exectoken.KeyFromSeedBase64(raw)
		if err != nil {
			log.Printf("openassist-gateway: OPENASSIST_EXEC_SIGNING_KEY could not be read "+
				"(%v); no exec ticket will be minted, so every shell call will be refused by "+
				"the runner", err)
		} else {
			execSigningKey = key
			log.Printf("openassist-gateway: exec ticket public key (base64) = %s — the "+
				"runner's OPENASSIST_EXEC_PUBLIC_KEY must equal this",
				exectoken.PublicKeyBase64(execSigningKey))
		}
	} else {
		log.Printf("openassist-gateway: OPENASSIST_EXEC_SIGNING_KEY is empty; no exec " +
			"ticket will be minted, so every shell call will be refused by the runner")
	}
	return execSigningKey
}
