package policy

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/paths"
)

// strictJSON decodes into v and refuses a key the target does not have.
func strictJSON(data []byte, v any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	return decoder.Decode(v)
}

func OverlayPath() string {
	if v := os.Getenv("OPENASSIST_POLICY_OVERLAY"); v != "" {
		return v
	}
	return filepath.Join(paths.DataDir(), "policy-overlay.json")
}

// policyOverlay is the strict shape of the overlay file. `namespaces`, `ask` and `skills` are the
// only fields, deliberately: the overlay is the one policy layer this program writes to itself, so
// a version, shell pattern list or irreversible-tool list that a runtime write could move
// would not be a rail. `ask` can only narrow (ask.go); `skills` can only add exact pins of the
// skills the owner accepted. The blocks arrive raw because the rail is at this level; see
// retiredNamespaceKeys.
type policyOverlay struct {
	Namespaces map[string]json.RawMessage `json:"namespaces"`
	// Ask is the owner's "what asks first" lever, family -> ask|deny. See ask.go.
	Ask map[string]string `json:"ask"`
	// Skills is the owner's accepted skills, each `<name>@sha256:<hex>`. See validateOverlaySkills.
	Skills []string `json:"skills"`
}

// overlaySkillPin is one exact pin; core/security/rails.py's OVERLAY_SKILL_PIN is the same pattern,
// and overlaySkillNameMax its OVERLAY_SKILL_NAME_MAX.
var overlaySkillPin = regexp.MustCompile(`^[a-z0-9]+(?:-[a-z0-9]+)*@sha256:[0-9a-f]{64}$`)

const overlaySkillNameMax = 64

// validateOverlaySkills refuses any entry that is not an exact pin: a plain name or `*` would grant
// bytes nobody accepted, which is a widening the overlay may never carry.
func validateOverlaySkills(pins []string) error {
	for _, pin := range pins {
		name, _, _ := strings.Cut(pin, "@")
		if !overlaySkillPin.MatchString(pin) || len(name) > overlaySkillNameMax {
			return fmt.Errorf("json: skills: %q is not <name>@sha256:<hex>; the overlay grants only the exact bytes the owner accepted", pin)
		}
	}
	return nil
}

// readOverlay reads the overlay's top level. Refusing every unknown key stops a runtime write
// carrying `egress_allowlist` or `irreversible_tools` into the overlay, and that is kept; a
// key carrying no policy, such as the owner's hand-written note, must not stop the load. An
// underscore-led key is read as a note and ignored; any other key but `namespaces`, `ask` and
// `skills` is an error that names it.
func readOverlay(data []byte) (policyOverlay, error) {
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(data, &raw); err != nil {
		return policyOverlay{}, err
	}
	var over policyOverlay
	for key, value := range raw {
		switch {
		case key == "namespaces":
			if err := json.Unmarshal(value, &over.Namespaces); err != nil {
				return policyOverlay{}, fmt.Errorf("json: namespaces: %w", err)
			}
		case key == "ask":
			if err := json.Unmarshal(value, &over.Ask); err != nil {
				return policyOverlay{}, fmt.Errorf("json: ask: %w", err)
			}
			if err := validateAsk(over.Ask); err != nil {
				return policyOverlay{}, err
			}
		case key == "skills":
			if err := json.Unmarshal(value, &over.Skills); err != nil {
				return policyOverlay{}, fmt.Errorf("json: skills: %w", err)
			}
			if err := validateOverlaySkills(over.Skills); err != nil {
				return policyOverlay{}, err
			}
		case strings.HasPrefix(key, "_"):
			// A note. It names no rail and reaches no field, so it cannot move one.
		default:
			return policyOverlay{}, fmt.Errorf("json: unknown field %q", key)
		}
	}
	return over, nil
}

// retiredNamespaceKeys are the names a namespace block may carry and this build ignores. The
// overlay is written by this program and keeps whatever earlier builds wrote, so every brain
// made before the per-brain lever was retired still carries `cloud`, `sealed`,
// `may_leave_box` and the rest; refusing them would stop the gateway starting on any install
// that ever made a brain. They are inert: the Python side's file_health() reports them and
// `openassist brains` drops them on the next write. A name not on this list is still refused
// as a typo in a rail or a rail from another build.
var retiredNamespaceKeys = map[string]bool{
	"_comment": true, "allow": true, "cloud": true, "deny": true, "egress_allowlist": true,
	"may_leave_box": true, "pause_irreversible": true, "profile": true,
	"profile_sha256": true, "retired": true, "retired_from": true, "sealed": true,
	"sealed_from": true, "shadow_mode": true, "skills": true,
}

func namespaceFromOverlay(name string, raw json.RawMessage) (NamespacePolicy, error) {
	var loose map[string]json.RawMessage
	if err := json.Unmarshal(raw, &loose); err != nil {
		return NamespacePolicy{}, fmt.Errorf("namespace %q: %w", name, err)
	}
	kept := map[string]json.RawMessage{}
	for key, value := range loose {
		if retiredNamespaceKeys[key] {
			continue
		}
		kept[key] = value
	}
	body, err := json.Marshal(kept)
	if err != nil {
		return NamespacePolicy{}, fmt.Errorf("namespace %q: %w", name, err)
	}
	var ns NamespacePolicy
	if err := strictJSON(body, &ns); err != nil {
		return NamespacePolicy{}, fmt.Errorf("namespace %q: %w", name, err)
	}
	return ns, nil
}

// EffectiveSHA256 hashes the policy actually being enforced, identically to
// core/security/rails.py's _sha_of(). With no overlay it is sha256(base); with one it hashes
// the two files' hex digests joined by a colon (fixed-width fields, so no delimiter can occur
// in the data).
func EffectiveSHA256(base, overlay []byte) string {
	baseSum := sha256.Sum256(base)
	if len(overlay) == 0 {
		return hex.EncodeToString(baseSum[:])
	}
	overSum := sha256.Sum256(overlay)
	joined := hex.EncodeToString(baseSum[:]) + ":" + hex.EncodeToString(overSum[:])
	both := sha256.Sum256([]byte(joined))
	return hex.EncodeToString(both[:])
}

// LoadPolicy reads and validates the policy: the shipped rails at `path`, with any runtime
// overlay merged over its namespaces. On any failure the returned *Policy is nil. validate()
// runs on the merged result, so a namespace the overlay added inherits every rail check the
// shipped ones get.
func LoadPolicy(path string) (*Policy, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("gateway: reading policy file %q: %w", path, err)
	}
	// Strict: a key this build does not read is a rule somebody thinks is in force and is not,
	// and a typo in `egress_allowlist` would silently become an empty allowlist. The file's prose
	// lives in gateway/README.md, which is what makes strictness possible.
	var p Policy
	if err := strictJSON(data, &p); err != nil {
		return nil, fmt.Errorf("gateway: parsing policy file %q: %w", path, err)
	}

	if p.ServiceGrants, err = ParseServices(p.Services); err != nil {
		return nil, fmt.Errorf("gateway: policy file %q: %w", path, err)
	}

	// A missing overlay is the ordinary case; one that exists and cannot be parsed is an error,
	// because degrading to the shipped rails would silently un-create every brain the owner made.
	if abs, absErr := filepath.Abs(path); absErr == nil {
		p.Sources = append(p.Sources, filepath.Clean(abs))
	}

	overlayFile := OverlayPath()
	if abs, absErr := filepath.Abs(overlayFile); absErr == nil {
		p.Sources = append(p.Sources, filepath.Clean(abs))
	}
	overlayData, overlayErr := os.ReadFile(overlayFile)
	if overlayErr != nil {
		if !os.IsNotExist(overlayErr) {
			return nil, fmt.Errorf("gateway: reading policy overlay %q: %w", overlayFile, overlayErr)
		}
		overlayData = nil
	}
	if len(overlayData) > 0 {
		over, overErr := readOverlay(overlayData)
		if overErr != nil {
			return nil, fmt.Errorf("gateway: parsing policy overlay %q: %w", overlayFile, overErr)
		}
		p.Ask = over.Ask
		p.AcceptedSkills = over.Skills
		if len(over.Namespaces) > 0 && p.Namespaces == nil {
			p.Namespaces = map[string]NamespacePolicy{}
		}
		// Whole-block replacement, never a deep merge: a partial merge would be a second inheritance
		// mechanism, computed here and in Python (core/security/rails.py).
		for name, raw := range over.Namespaces {
			ns, nsErr := namespaceFromOverlay(name, raw)
			if nsErr != nil {
				return nil, fmt.Errorf("gateway: parsing policy overlay %q: %w",
					overlayFile, nsErr)
			}
			p.Namespaces[name] = ns
		}
	}

	// The connector manifests beside it: the hosts they declare, held to the machine's allowlist.
	connectors, connErr := loadConnectors(path)
	if connErr != nil {
		return nil, fmt.Errorf("gateway: %w", connErr)
	}
	p.Sources = append(p.Sources, connectors.Sources...)

	// The plugin store: what makes a third-party tool readable, and the position the owner gave it.
	if err := p.LoadPlugins(PluginsDir()); err != nil {
		return nil, fmt.Errorf("gateway: %w", err)
	}

	if err := p.validate(); err != nil {
		return nil, fmt.Errorf("gateway: invalid policy %q: %w", path, err)
	}
	if err := validateConnectorEgress(connectors.Hosts, p.EgressAllowlist); err != nil {
		return nil, fmt.Errorf("gateway: %w", err)
	}
	// The hash of the bytes actually being enforced, reported on /healthz. The policy swaps only
	// on an explicit /reload, so a content hash is how a security-relevant edit that forgot to
	// bump `version` is caught.
	p.SHA256 = EffectiveSHA256(data, overlayData)
	return &p, nil
}

func (p *Policy) validate() error {
	// The version floor: a file older than v6 carries per-namespace allow lists this build does
	// not read and no global `allow`, so it would enforce a different file than the one on disk.
	if p.Version < 6 {
		return fmt.Errorf("version must be >= 6 (ADR-031, the lever is retired and the "+
			"rails are global), got %d", p.Version)
	}
	// The audit fairness bounds are required: a missing key decodes to 0 and is refused by name,
	// not defaulted. audit.Limits.Validate repeats the check with the hop table's callers added.
	if err := ValidateFairness(p.MaxLiveCallerKeys, p.PerCallerQueueDepth, BaseReservedKeys); err != nil {
		return err
	}
	if p.TurnTTLSecsMax != nil && (*p.TurnTTLSecsMax <= 0 || *p.TurnTTLSecsMax > MaxTTLSecs) {
		return fmt.Errorf("turn_ttl_secs_max must be an integer from 1 to %d when present, got %d",
			MaxTTLSecs, *p.TurnTTLSecsMax)
	}
	// THE SUBAGENT BOUNDS likewise: required, positive integers, named when refused.
	if p.MaxSubagentDepth <= 0 {
		return fmt.Errorf("max_subagent_depth is required and must be a positive integer, got %d",
			p.MaxSubagentDepth)
	}
	if p.MaxSubagentSlots <= 0 {
		return fmt.Errorf("max_subagent_slots is required and must be a positive integer, got %d",
			p.MaxSubagentSlots)
	}
	if p.MaxActionLen < MinActionLen || p.MaxActionLen > MaxActionLenCeiling {
		return fmt.Errorf("max_action_len is required and must be an integer from %d to %d, got %d",
			MinActionLen, MaxActionLenCeiling, p.MaxActionLen)
	}
	if err := checkRunGrantTTLSecs(p.RunGrantTTLSecs); err != nil {
		return err
	}
	if p.MaxBashSeconds < 0 {
		return fmt.Errorf("max_bash_seconds must be a positive integer when present, got %d",
			p.MaxBashSeconds)
	}
	// THE AGENT BLOCK: present, and an object. What is inside it is the Python side's.
	if got := notAJSONObject(p.Agent); got != "" {
		return fmt.Errorf("agent is required and must be a JSON object of the agent's own limits, got %s", got)
	}
	if len(p.Security) > 0 {
		if got := notAJSONObject(p.Security); got != "" {
			return fmt.Errorf("security must be a JSON object when present, got %s", got)
		}
	}
	if len(p.Analyst) > 0 {
		if got := notAJSONObject(p.Analyst); got != "" {
			return fmt.Errorf("analyst must be a JSON object when present, got %s", got)
		}
	}
	if err := p.validateScopes(); err != nil {
		return err
	}
	if err := p.validateJobs(); err != nil {
		return err
	}
	if err := p.validateHandles(); err != nil {
		return err
	}
	if err := p.validateOutbound(); err != nil {
		return err
	}
	if err := p.validateTaskTerms(); err != nil {
		return err
	}
	if err := p.validatePrivate(); err != nil {
		return err
	}
	if err := p.validateRead(); err != nil {
		return err
	}
	if err := p.validateOutsideSpans(); err != nil {
		return err
	}
	if err := p.validateRecipientFromOutside(); err != nil {
		return err
	}
	if err := p.validateShellReader(); err != nil {
		return err
	}
	if len(p.Namespaces) == 0 {
		return fmt.Errorf("at least one namespace is required")
	}
	for name := range p.Namespaces {
		if strings.TrimSpace(name) == "" {
			return fmt.Errorf("namespace name must not be empty")
		}
	}

	// The egress allowlist is the boundary, read for every run, so a typo in it opens the box
	// rather than one brain. HostAllowed fails closed on malformed entries; a leading-dot entry is
	// a suffix match, so ".com" would admit every .com host. A shell is kept off the network by
	// `shell-network-has-a-tool`, a pattern list, not by this file or an OS sandbox; in the
	// container lane the cell's routeless network backs it up, and on a host nothing does.
	for _, entry := range p.EgressAllowlist {
		e := strings.TrimSpace(strings.ToLower(entry))
		if !strings.HasPrefix(e, ".") {
			continue
		}
		// ".github.com" names an organisation's hosts; ".com" names a third of the web. This is
		// deliberately crude rather than a public-suffix list, which would be a dependency.
		if strings.Count(e, ".") < 2 {
			return fmt.Errorf("egress_allowlist entry %q is a bare suffix: a leading dot "+
				"means SUFFIX MATCH, so this admits every host under it. Name the hosts "+
				"you mean, or use a suffix with an organisation in it like %q", entry,
				".github.com")
		}
	}

	// The direction half: `model_provider_hosts` names the hosts that may receive a payload. Two
	// checks, both about the lists agreeing: a provider host the allowlist does not admit is a
	// rule with no subject, and a leading-dot provider entry is the bare-suffix trap again, worse
	// here because ".com" would let a payload go to a third of the web.
	for _, entry := range p.ModelProviderHosts {
		e := strings.TrimSpace(strings.ToLower(entry))
		if e == "" {
			return fmt.Errorf("model_provider_hosts holds an empty entry")
		}
		if strings.HasPrefix(e, ".") && strings.Count(e, ".") < 2 {
			return fmt.Errorf("model_provider_hosts entry %q is a bare suffix: a leading "+
				"dot means SUFFIX MATCH, so this would let brain content go to every host "+
				"under it. Name the provider you mean", entry)
		}
		if !egress.HostAllowed(strings.TrimPrefix(e, "."), p.EgressAllowlist) {
			return fmt.Errorf("model_provider_hosts entry %q is not in egress_allowlist: a "+
				"provider that cannot be reached at all is a rule with no subject, and two "+
				"lists disagreeing about one host is what this split exists to end", entry)
		}
	}
	return nil
}

// notAJSONObject returns "" when raw is a JSON object, else a short description of what it
// was (absent, null, an array, a scalar) for the caller's message.
func notAJSONObject(raw json.RawMessage) string {
	text := strings.TrimSpace(string(raw))
	switch {
	case text == "":
		return "nothing (the key is absent)"
	case strings.HasPrefix(text, "{"):
		return ""
	case text == "null":
		return "null"
	case strings.HasPrefix(text, "["):
		return "an array"
	default:
		return "a scalar (" + text + ")"
	}
}
