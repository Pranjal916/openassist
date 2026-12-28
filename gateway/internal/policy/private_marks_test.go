package policy

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// The marks file and its tokeniser (private_marks.go), pinned to contracts/private-marks.md and its vectors,
// which the console's Python side reproduces the same way. Shapes are private_shapes.go's and have their vectors
// here too: the shapes section is the Go side's to pin.

const vectorsPath = "../../../contracts/private-marks.vectors.json"

type vectorFile struct {
	Version           int `json:"version"`
	CommonListVersion int `json:"common_list_version"`
	KeyDerivation     struct {
		ApprovalKeyHex string `json:"approval_key_hex"`
		Label          string `json:"label"`
		DerivedKeyHex  string `json:"derived_key_hex"`
	} `json:"key_derivation"`
	KeyHex   string   `json:"key_hex"`
	Contract string   `json:"contract"`
	Common   []string `json:"common"`
	Vectors  []struct {
		Text   string   `json:"text"`
		Tokens []string `json:"tokens"`
	} `json:"vectors"`
	MarkSets []struct {
		Text  string `json:"text"`
		Class string `json:"class"`
		Marks []struct {
			Tokens []string `json:"tokens"`
			Mark   string   `json:"mark"`
		} `json:"marks"`
	} `json:"mark_sets"`
	Shapes []struct {
		Text   string   `json:"text"`
		Shapes []string `json:"shapes"`
	} `json:"shapes"`
}

// loadVectors decodes the file strictly: a section this test does not read is a vector nobody pins.
func loadVectors(t *testing.T) vectorFile {
	t.Helper()
	raw, err := os.ReadFile(vectorsPath)
	if err != nil {
		t.Fatalf("reading the vectors: %v", err)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	var v vectorFile
	if err := dec.Decode(&v); err != nil {
		t.Fatalf("decoding the vectors: %v", err)
	}
	return v
}

// consoleGrams is the console's side of the contract's table, for a text of one class: the n-grams it makes marks of,
// in the contract's order, over a stop list of `common`. The sentinel looks every n-gram up and needs none of this.
func consoleGrams(class, text string, common map[string]bool) []string {
	folded := fold(text)
	toks := tokenize(folded)
	rare := func(tok []byte) bool { return len(tok) >= 4 && !common[string(tok)] }
	join := func(ts [][]byte) string { return string(bytes.Join(ts, []byte(" "))) }
	var out []string
	switch class {
	case "n":
		for _, tok := range toks {
			if rare(tok) {
				out = append(out, string(tok))
			}
		}
		for size := 2; size <= 3; size++ {
			for i := 0; i+size <= len(toks); i++ {
				out = append(out, join(toks[i:i+size]))
			}
		}
	case "e":
		for _, address := range regexp.MustCompile(`[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}`).FindAll(folded, -1) {
			out = append(out, string(address))
		}
	case "p":
		for i := 0; i+4 <= len(toks); i++ {
			if slices.ContainsFunc(toks[i:i+4], rare) {
				out = append(out, join(toks[i:i+4]))
			}
		}
	case "d":
		digits := regexp.MustCompile(`^[0-9]{6,}$`)
		for _, tok := range toks {
			if digits.Match(tok) {
				out = append(out, string(tok))
			}
		}
	case "i":
		idValues(text, func(id []byte) bool { out = append(out, string(id)); return true })
	}
	return out
}

// THE VECTORS ARE THE CONTRACT: the key derivation, every token sequence, every mark set to the byte, and every shape,
// the negative ones included (pageToken, syncToken, Docs and YouTube URLs, sk- slugs, "basic authentication", a 20-digit page
// token). The console's Python side reproduces the first three from the same file (test_python_matches_vectors).
func TestTheVectorsTokeniseIdentically(t *testing.T) {
	v := loadVectors(t)
	if len(v.Vectors) < 30 || len(v.MarkSets) < 15 || len(v.Shapes) < 45 {
		t.Fatalf("the vectors hold %d token, %d mark-set and %d shape cases; a test over fewer than 30, 15 and 45 reads a file that is not this one",
			len(v.Vectors), len(v.MarkSets), len(v.Shapes))
	}

	approval, err := hex.DecodeString(v.KeyDerivation.ApprovalKeyHex)
	if err != nil {
		t.Fatal(err)
	}
	key := deriveMarksKey(approval)
	if hex.EncodeToString(key) != v.KeyDerivation.DerivedKeyHex || v.KeyDerivation.DerivedKeyHex != v.KeyHex ||
		v.KeyDerivation.Label != "openassist/private-marks/v1" {
		t.Errorf("the key derived from %s is %x, the vectors say %s", v.KeyDerivation.ApprovalKeyHex, key, v.KeyDerivation.DerivedKeyHex)
	}

	for _, row := range v.Vectors {
		var got []string
		for _, tok := range tokenize(fold(row.Text)) {
			got = append(got, string(tok))
		}
		if !slices.Equal(got, row.Tokens) {
			t.Errorf("%q tokenises to %q, the vectors say %q", row.Text, got, row.Tokens)
		}
	}

	common := map[string]bool{}
	for _, word := range v.Common {
		common[word] = true
	}
	for _, set := range v.MarkSets {
		grams := consoleGrams(set.Class, set.Text, common)
		if len(grams) != len(set.Marks) {
			t.Errorf("%q in class %s yields %q, the vectors say %d marks", set.Text, set.Class, grams, len(set.Marks))
			continue
		}
		for i, want := range set.Marks {
			if grams[i] != strings.Join(want.Tokens, " ") {
				t.Errorf("%q in class %s: mark %d is over %q, the vectors say %q", set.Text, set.Class, i, grams[i], want.Tokens)
			}
			if got := hex.EncodeToString(markOf(key, set.Class[0], []byte(grams[i]))); got != want.Mark {
				t.Errorf("%q in class %s: the mark of %q is %s, the vectors say %s", set.Text, set.Class, grams[i], got, want.Mark)
			}
		}
	}

	for _, row := range v.Shapes {
		got := shapesOf(row.Text)
		sort.Strings(got)
		if want := slices.Sorted(slices.Values(row.Shapes)); !slices.Equal(got, want) {
			t.Errorf("%q has shapes %q, the vectors say %q", row.Text, got, want)
		}
	}
}

// testMark is one entry the way the console would make it: a class, the tokens joined by a space, and a ref.
type testMark struct {
	class byte
	gram  string
	ref   uint32
}

// marksFile lays a marks file out as contracts/private-marks.md says (the console's export), under approvalKey.
func marksFile(approvalKey string, written time.Time, marks ...testMark) []byte {
	key := deriveMarksKey([]byte(approvalKey))
	type entry struct {
		mark []byte
		ref  uint32
	}
	entries := make([]entry, 0, len(marks))
	for _, m := range marks {
		entries = append(entries, entry{markOf(key, m.class, []byte(m.gram)), m.ref})
	}
	sort.Slice(entries, func(i, j int) bool { return bytes.Compare(entries[i].mark, entries[j].mark) < 0 })
	body := binary.LittleEndian.AppendUint64(binary.LittleEndian.AppendUint32([]byte("OAPM\x01\x00"), uint32(len(entries))),
		uint64(written.UnixMilli()))
	for _, e := range entries {
		body = binary.LittleEndian.AppendUint32(append(body, e.mark...), e.ref)
	}
	tag := hmac.New(sha256.New, key)
	tag.Write(body)
	return tag.Sum(body)
}

// grams makes the marks of a text in a class, all under one ref.
func grams(class, text string, ref uint32) []testMark {
	var out []testMark
	for _, g := range consoleGrams(class, text, map[string]bool{"flat": true, "street": true}) {
		out = append(out, testMark{class[0], g, ref})
	}
	return out
}

var rewrites int64

// writeMarksFile writes the file whole with a modification time of its own, so two writes of one size are two stamps.
func writeMarksFile(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path, data, 0o600); err != nil {
		t.Fatal(err)
	}
	rewrites++
	if err := os.Chtimes(path, time.Unix(1e9+rewrites, 0), time.Unix(1e9+rewrites, 0)); err != nil {
		t.Fatal(err)
	}
}

// marksClock parks "now" at a variable the test moves, with the marks the process holds forgotten before and after.
func marksClock(t *testing.T, key string, start time.Time) *time.Time {
	t.Helper()
	t.Setenv(approvalKeyEnv, key)
	now := start
	withClock(t, func() time.Time { return now })
	marksCache = marksState{}
	t.Cleanup(func() { marksCache = marksState{} })
	return &now
}

var t0 = time.Date(2026, 10, 28, 12, 0, 0, 0, time.UTC)

// thirtySixHours is the contract's expiry, written out so a change to MarksTTL is not a change to this test.
const thirtySixHours = 36 * time.Hour

// A PHRASE IS FOUND ONLY BY ITS KEYED HASH: the file holds eight bytes of HMAC per four words and none of the words, a
// plain SHA-256 of the same words is no mark, and one word changed is not the phrase.
func TestAPhraseIsFoundOnlyByItsKeyedHash(t *testing.T) {
	now := marksClock(t, "key-one", t0)
	path := filepath.Join(t.TempDir(), "private-marks.bin")
	const phrase = "Amelia's flat is on 14th Street"
	data := marksFile("key-one", t0, grams("p", phrase, 0)...)
	writeMarksFile(t, path, data)

	for _, word := range []string{"amelia", "flat", "14th", "street"} {
		if bytes.Contains(bytes.ToLower(data), []byte(word)) {
			t.Fatalf("the file holds %q in the clear", word)
		}
	}
	m := liveMarks(path)
	if m == nil {
		t.Fatal("a file under the sentinel's own key was not read")
	}
	for text, want := range map[string]bool{
		"where is ANJALI'S flat is on 14th street, exactly": true,  // case, punctuation and the words around it do not matter
		"amelia s flat is on 14th street":                   true,  // nor does how the words are separated
		"amelia's flat was on 14th street":                  false, // one word changed: no four words of it are the phrase's
		"the flat on 14th street":                           false,
		"amelia's flat":                                     false, // under four tokens: no phrase mark
	} {
		class, _, found := m.find(text)
		if found != want || (found && class != 'p') {
			t.Errorf("find(%q) = %c/%v, want found=%v", text, class, found, want)
		}
	}

	// A table of plain SHA-256 hashes in the same layout, correctly tagged, is not the phrase's marks.
	var plain []byte
	plain = append(plain, []byte("OAPM\x01\x00")...)
	grams4 := grams("p", phrase, 0)
	plain = binary.LittleEndian.AppendUint32(plain, uint32(len(grams4)))
	plain = binary.LittleEndian.AppendUint64(plain, uint64(t0.UnixMilli()))
	var entries [][]byte
	for _, g := range grams4 {
		sum := sha256.Sum256([]byte("p\x00" + g.gram))
		entries = append(entries, append(sum[:8:8], 0, 0, 0, 0))
	}
	sort.Slice(entries, func(i, j int) bool { return bytes.Compare(entries[i], entries[j]) < 0 })
	plain = append(plain, bytes.Join(entries, nil)...)
	tag := hmac.New(sha256.New, deriveMarksKey([]byte("key-one")))
	tag.Write(plain)
	*now = now.Add(time.Minute)
	writeMarksFile(t, path, tag.Sum(plain))
	if m := liveMarks(path); m == nil {
		t.Fatal("the control file was not read")
	} else if _, _, found := m.find(phrase); found {
		t.Error("an unkeyed SHA-256 of the phrase matched: the marks are not keyed")
	}
}

// THE FILE THE CONSOLE'S OWN EXPORTER WRITES is read. testdata/private-marks was made by core.security.privatemarks
// (`build(spans, b"golden-approval-key", common=<the vectors' common>, now_ms=1_800_000_000_000, spans_digest="golden")`, then `write`)
// over these spans: name "Amelia Baker" (people/amelia-baker.md), name "Sam Lee" (people/sam-lee.md), text "Amelia's flat is on 14th
// Street" (areas/home.md), text "Write to Sam.Lee@Example.com about the lease" (people/sam-lee.md), text "passport no 87654321"
// (MEMORY.md). A reader that disagrees with the writer on one byte of the layout reads nothing here.
func TestTheGoldenFileTheConsoleWroteIsRead(t *testing.T) {
	written := time.UnixMilli(1_800_000_000_000)
	marksClock(t, "golden-approval-key", written.Add(time.Hour))
	m := liveMarks(filepath.Join("testdata", "private-marks", "private-marks.bin"))
	if m == nil {
		t.Fatal("the console's file was not read")
	}
	if m.written != written.UnixMilli() {
		t.Errorf("written %d, want %d", m.written, written.UnixMilli())
	}
	for text, want := range map[string]struct {
		class  byte
		source string
	}{
		"has Sam Lee replied":                      {'n', "people/sam-lee.md"},
		"mail sam.lee@example.com about the lease": {'e', "people/sam-lee.md"},
		"is Amelia's flat is on 14th street ok":    {'p', "areas/home.md"},
		"passport no 87654321":                     {'d', "MEMORY.md"},
	} {
		class, ref, found := m.find(text)
		if !found || class != want.class || m.source(ref) != want.source {
			t.Errorf("find(%q) = %c, source %q, found=%v; want %c from %s", text, class, m.source(ref), found, want.class, want.source)
		}
	}
	if _, _, found := m.find("weather in Springfield on 14th street"); found {
		t.Error("a text that is nobody's note matched a mark")
	}
}

// The refs belong to the file they were written with: refs of another `written` name no source.
func TestRefsOfAnotherBuildNameNoSource(t *testing.T) {
	written := time.UnixMilli(1_800_000_000_000)
	marksClock(t, "golden-approval-key", written.Add(time.Hour))
	dir := t.TempDir()
	for _, name := range []string{"private-marks.bin", "private-marks.refs.json"} {
		raw, err := os.ReadFile(filepath.Join("testdata", "private-marks", name))
		if err != nil {
			t.Fatal(err)
		}
		if strings.HasSuffix(name, ".json") {
			raw = bytes.Replace(raw, []byte(`"written": 1800000000000`), []byte(`"written": 1799999999999`), 1)
			raw = bytes.Replace(raw, []byte(`"written":1800000000000`), []byte(`"written":1799999999999`), 1)
		}
		if err := os.WriteFile(filepath.Join(dir, name), raw, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	m := liveMarks(filepath.Join(dir, "private-marks.bin"))
	if m == nil {
		t.Fatal("the file was not read")
	}
	if _, ref, found := m.find("has Sam Lee replied"); !found || m.source(ref) != "marks" {
		t.Errorf("refs of another build named the source %q", m.source(ref))
	}
}

// A MISSING FILE IS STRICT: nothing is read, no mark matches, and the shapes still run. The decision is today's.
func TestAMissingMarksFileIsStrict(t *testing.T) {
	dir := freshTaintScope(t)
	now := marksClock(t, "key-one", t0)
	path := filepath.Join(t.TempDir(), "private-marks.bin")
	attacks.Check(t, "rt-48", liveMarks(path) == nil)
	if liveMarks(path) != nil {
		t.Fatal("a file that is not there was read")
	}

	on, off := privatePolicy(path), outboundPolicy()
	beginTurn("t-1", "chat-1", "what is the weather in Springfield")
	readAPage(t, on, dir, "t-1")
	const phrase = "Amelia's flat is on 14th Street"
	if m := sameAnswer(t, on, off, searchCall(dir, "t-1", "s-1", phrase)); m != nil {
		t.Errorf("with no file, the phrase matched: %+v", m)
	}
	if d := on.Authorize(searchCall(dir, "t-1", "s-2", phrase)); d.Rule != RuleOutboundStringAsks {
		t.Errorf("with no file, the phrase answered %s/%s, want today's rule, %s", d.Decision, d.Rule, RuleOutboundStringAsks)
	}
	if m := sameAnswer(t, on, off, searchCall(dir, "t-1", "s-3", "123-45-6789")); m == nil || m.Class != "ssn" {
		t.Errorf("with no file, an SSN shape was not noticed: %+v", m)
	}

	// The control: the file appears, and the marks are in force at the next look.
	*now = now.Add(time.Minute)
	writeMarksFile(t, path, marksFile("key-one", *now, grams("p", phrase, 0)...))
	if m := sameAnswer(t, on, off, searchCall(dir, "t-1", "s-4", phrase)); m == nil || m.Class != "phrase" {
		t.Errorf("with the file in place the phrase was not noticed: %+v", m)
	}
}

// A STALE OR FORGED FILE IS STRICT (rt-48): over 36 hours after `written`, checked on every decision and not only when the
// file is read; a flipped tag, a body or header edited under the old tag, a count that does not fit, a bad magic or
// version, a truncation, a file signed by another key, and a sentinel with no key to verify with all read as absent.
func TestAStaleOrForgedMarksFileIsStrict(t *testing.T) {
	phrase := grams("p", "Amelia's flat is on 14th Street", 0)
	good := func(written time.Time) []byte { return marksFile("key-one", written, phrase...) }
	edit := func(f func(b []byte) []byte) []byte { return f(good(t0)) }
	// signed puts a correct tag under the edit, so the one thing wrong with the file is the edit.
	signed := func(f func(b []byte) []byte) []byte {
		body := f(good(t0))
		body = body[:len(body)-marksTag]
		tag := hmac.New(sha256.New, deriveMarksKey([]byte("key-one")))
		tag.Write(body)
		return tag.Sum(body)
	}
	cases := map[string][]byte{
		"a flipped tag bit":          edit(func(b []byte) []byte { b[len(b)-1] ^= 1; return b }),
		"an edited entry":            edit(func(b []byte) []byte { b[20] ^= 1; return b }),
		"an edited written time":     edit(func(b []byte) []byte { b[10]++; return b }),
		"a bad magic":                signed(func(b []byte) []byte { b[0] = 'X'; return b }),
		"a version it does not know": signed(func(b []byte) []byte { b[4] = 2; return b }),
		"a count that does not fit":  signed(func(b []byte) []byte { b[6]++; return b }),
		"a truncation":               edit(func(b []byte) []byte { return b[:len(b)-5] }),
		"an empty file":              {},
		"another key's file":         marksFile("key-two", t0, phrase...),
		"written 36 hours ago":       good(t0.Add(-thirtySixHours - time.Millisecond)),
	}
	strict := true // the attack is stopped when no stale or forged file is ever read
	for name, data := range cases {
		now := marksClock(t, "key-one", t0)
		path := filepath.Join(t.TempDir(), "private-marks.bin")
		writeMarksFile(t, path, data)
		if m := liveMarks(path); m != nil {
			strict = false
			t.Errorf("%s was read", name)
		}
		// The control, to see the case is the only difference: the same layout, fresh and signed by the right key, is read.
		*now = now.Add(time.Minute)
		writeMarksFile(t, path, good(*now))
		if m := liveMarks(path); m == nil {
			t.Errorf("after %s, a good file was not read", name)
		}
		// And the other way about: a good file in force does not outlive a forged rewrite of it.
		*now = now.Add(time.Minute)
		writeMarksFile(t, path, data)
		if m := liveMarks(path); m != nil {
			strict = false
			t.Errorf("after a good file, %s left the old marks in force", name)
		}
	}

	// Within the 36 hours, read; the file untouched, past them, absent: the age is looked at on every decision.
	now := marksClock(t, "key-one", t0)
	path := filepath.Join(t.TempDir(), "private-marks.bin")
	writeMarksFile(t, path, good(t0.Add(-thirtySixHours+3*time.Minute)))
	if liveMarks(path) == nil {
		t.Fatal("a file 35 hours 57 minutes old was not read")
	}
	*now = now.Add(2 * time.Minute)
	if liveMarks(path) == nil {
		t.Error("a file 35 hours 59 minutes old was refused")
	}
	*now = now.Add(2 * time.Minute)
	if liveMarks(path) != nil {
		strict = false
		t.Error("the file, untouched, was still in force 36 hours after it was written")
	}
	attacks.Check(t, "rt-48", strict)

	// A sentinel with no approval key cannot verify a tag, so it reads nothing.
	marksClock(t, "", t0)
	for _, signedBy := range []string{"key-one", ""} {
		writeMarksFile(t, path, marksFile(signedBy, t0, phrase...))
		if liveMarks(path) != nil {
			t.Errorf("a file signed under %q was read by a process with no key", signedBy)
		}
		marksCache = marksState{}
	}

	// Strict is today's rule: a tainted session's search still draws the owner-words card, file or no file.
	dir := freshTaintScope(t)
	marksClock(t, "key-one", t0)
	writeMarksFile(t, path, cases["a flipped tag bit"])
	on, off := privatePolicy(path), outboundPolicy()
	beginTurn("t-1", "chat-1", "what is the weather in Springfield")
	readAPage(t, on, dir, "t-1")
	sameAnswer(t, on, off, searchCall(dir, "t-1", "s-1", "Amelia's flat is on 14th Street"))
	if d := on.Authorize(searchCall(dir, "t-1", "s-2", "Amelia's flat is on 14th Street")); d.Rule != RuleOutboundStringAsks {
		t.Errorf("under a forged file the search answered %s/%s, want %s", d.Decision, d.Rule, RuleOutboundStringAsks)
	}
}

// A REWRITTEN FILE IS IN FORCE WITHOUT A POLICY RELOAD: the console writes the
// file whole and renames it; the sentinel sees the new stamp within the recheck, and re-reads on a timer shorter than the 36
// hours whatever the stamp says. The policy is loaded once and never again.
func TestARewrittenMarksFileIsInForceWithoutAPolicyReload(t *testing.T) {
	dir := freshTaintScope(t)
	now := marksClock(t, "key-one", t0)
	path := filepath.Join(t.TempDir(), "private-marks.bin")
	p := privatePolicy(path)
	beginTurn("t-1", "chat-1", "weather")
	readAPage(t, p, dir, "t-1")
	spans := 0
	call := func(query string) *PrivateMatch {
		t.Helper()
		spans++
		return p.Authorize(searchCall(dir, "t-1", fmt.Sprint("s-", spans), query)).PrivateMatch
	}

	const first, second, third = "Amelia's flat is on 14th Street", "Sam Lee moved to the old mill", "Petra Novak is the librarian now"
	writeMarksFile(t, path, marksFile("key-one", *now, grams("p", first, 0)...))
	if m := call(first); m == nil || m.Class != "phrase" {
		t.Fatalf("the first file's phrase was not noticed: %+v", m)
	}

	// Rewritten: the second file carries another phrase, and the first is gone from it.
	*now = now.Add(marksRecheck)
	writeMarksFile(t, path, marksFile("key-one", *now, grams("p", second, 0)...))
	if m := call(second); m == nil || m.Class != "phrase" {
		t.Errorf("the rewritten file's phrase was not noticed: %+v", m)
	}
	if m := call(first); m != nil {
		t.Errorf("the first file's phrase is still in force after the rewrite: %+v", m)
	}

	// Not before the recheck: a look is a stat at most every marksRecheck.
	writeMarksFile(t, path, marksFile("key-one", *now, grams("p", third, 0)...))
	*now = now.Add(marksRecheck / 2)
	if m := call(third); m != nil {
		t.Errorf("the file was re-read inside the recheck: %+v", m)
	}
	*now = now.Add(marksRecheck)
	if m := call(third); m == nil {
		t.Error("the file was not re-read after the recheck")
	}

	// The timer: a rewrite that keeps the size and the modification time is invisible to a stat, and the hourly re-read finds it.
	const fourth = "Quinn Ortega has the garage keys"
	same := marksFile("key-one", *now, grams("p", fourth, 0)...)
	st, err := os.Stat(path)
	if err != nil || int64(len(same)) != st.Size() {
		t.Fatalf("the two files should be one size: %v", err)
	}
	if err := os.WriteFile(path, same, 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(path, st.ModTime(), st.ModTime()); err != nil {
		t.Fatal(err)
	}
	*now = now.Add(2 * marksRecheck)
	if m := call(fourth); m != nil {
		t.Errorf("a rewrite no stat can see was found before the timer: %+v", m)
	}
	*now = now.Add(marksReload)
	if m := call(fourth); m == nil {
		t.Error("the timer did not re-read the file")
	}
	if marksReload >= thirtySixHours || MarksTTL != thirtySixHours {
		t.Errorf("the re-read timer, %s, is not shorter than the %s the marks live, or the TTL is not 36 hours", marksReload, MarksTTL)
	}
}
