package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
)

// settings is everything this gateway needs to know about the machine it is running on, as
// one file with one key per thing, which a person can read and check against the README. The
// environment names that answer to the same keys are aliases for it, not the interface.
//
// The precedence is flag, then file, then environment, then the default. A flag is what
// somebody typed just now, so it wins. The file is the deployment's own statement. The
// environment is where this machine's own control plane still puts things, and keeping it
// third means every install with no file keeps working.
type settings struct {
	// `$comment` is JSON's only convention for a comment and `gateway.example.json` uses it,
	// so the strict decoder has to know about it. Nothing reads it.
	Comment []string `json:"$comment"`

	Addr      string `json:"addr"`
	Policy    string `json:"policy"`
	AuditDir  string `json:"audit_dir"`
	TokenFile string `json:"token_file"`
	DataDir   string `json:"data_dir"`
	BrainsDir string `json:"brains_dir"`
	Execute   *bool  `json:"execute"`
}

// loadSettings reads the config file, or returns an empty one when there is none.
//
// An absent file is the ordinary case and not an error: an install configured by environment
// variables alone has none, and requiring one would break it. A file that exists and cannot
// be read is an error, on the same terms as the policy overlay: a deployment that wrote a
// config and is being run without it is enforcing something other than what it configured.
func loadSettings(path string) (settings, error) {
	var s settings
	if path == "" {
		return s, nil
	}
	body, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return s, nil
		}
		return s, fmt.Errorf("reading %s: %w", path, err)
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	// Strict, like the policy loader and for the same reason: a key nothing reads is a
	// setting somebody believes is in force. A typo in `audit_dir` would otherwise send the
	// audit log to wherever OPENASSIST_AUDIT_DIR or the default puts it, while the file looks
	// like it says otherwise.
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&s); err != nil {
		return s, fmt.Errorf("parsing %s: %w", path, err)
	}
	return s, nil
}

// resolve picks the value for one setting: the flag if it was typed, then the file, then the
// environment, then the default.
//
// `typed` is whether the flag appeared on the command line at all, which is the only way to
// tell `-addr ""` from a flag nobody passed.
func resolve(typed bool, flagValue, fileValue, envKey, fallback string) string {
	switch {
	case typed:
		return flagValue
	case fileValue != "":
		return fileValue
	default:
		return envOr(envKey, fallback)
	}
}

// resolveBool is resolve for a setting that is on or off. A file may say `false`, which is
// why the field is a pointer: absent and false are different answers.
func resolveBool(typed bool, flagValue bool, fileValue *bool, envDefault bool) bool {
	switch {
	case typed:
		return flagValue
	case fileValue != nil:
		return *fileValue
	default:
		return envDefault
	}
}
