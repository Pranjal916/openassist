package digest

import (
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"math/rand"
	"strings"
	"testing"
)

// The path rule, held to both of its promises by seeded fuzz: a secret after any kind of prefix is never
// shown whole or as a piece of 12 characters or more, and the paths people have stay readable.

// longestShown is the longest piece of secret that appears in out.
func longestShown(out, secret string) int {
	best := 0
	for i := 0; i < len(secret); i++ {
		for j := len(secret); j > i+best; j-- {
			if strings.Contains(out, secret[i:j]) {
				best = j - i
				break
			}
		}
	}
	return best
}

const alnumChars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"

func randFrom(r *rand.Rand, chars string, n int) string {
	b := make([]byte, n)
	for i := range b {
		b[i] = chars[r.Intn(len(chars))]
	}
	return string(b)
}

func randBytes(r *rand.Rand, n int) []byte {
	b := make([]byte, n)
	r.Read(b)
	return b
}

// secretShapes are the credentials a call carries without a label.
var secretShapes = []struct {
	name string
	gen  func(r *rand.Rand) string
}{
	{"hex", func(r *rand.Rand) string { return hex.EncodeToString(randBytes(r, []int{16, 20, 32}[r.Intn(3)])) }},
	{"base64 with a slash", func(r *rand.Rand) string {
		for {
			s := strings.TrimRight(base64.StdEncoding.EncodeToString(randBytes(r, 24+r.Intn(25))), "=")
			if strings.Contains(s, "/") {
				return s
			}
		}
	}},
	{"base64url", func(r *rand.Rand) string {
		return base64.RawURLEncoding.EncodeToString(randBytes(r, 24+r.Intn(25)))
	}},
	{"jwt", func(r *rand.Rand) string {
		part := func(n int) string { return base64.RawURLEncoding.EncodeToString(randBytes(r, n)) }
		return "eyJ" + part(24) + "." + part(30+r.Intn(30)) + "." + part(32)
	}},
	{"aws key id", func(r *rand.Rand) string { return "AKIA" + randFrom(r, "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", 16) }},
	{"aws secret", func(r *rand.Rand) string {
		return randFrom(r, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/", 40)
	}},
	{"gcp key", func(r *rand.Rand) string { return "AIza" + randFrom(r, alnumChars+"-_", 35) }},
	{"opaque 24-31", func(r *rand.Rand) string {
		for {
			if s := randFrom(r, alnumChars, 24+r.Intn(8)); looksOpaque(s) {
				return s
			}
		}
	}},
}

// The five places a secret sits after a prefix: a URL's route, an absolute path, a home path, a relative path, and a Windows
// path. A secret after a plain word is the whole-token rule's alone, unchanged by the path rule (TestTheDocumentedExampleSecretIsHidden).
var secretPrefixes = []string{
	"curl https://example.com/reset-password/confirm/",
	"cat /var/run/secrets/kubernetes/serviceaccount/",
	"cat ~/.config/myapp/tokens/",
	"open key/",
	"type C:/Users/owner/AppData/Roaming/app/",
}

func TestNoSecretAfterAnyPrefixIsShown(t *testing.T) {
	r := rand.New(rand.NewSource(3094))
	shown, fragments := 0, 0
	for i := 0; i < 1000; i++ {
		shape := secretShapes[i%len(secretShapes)]
		secret := shape.gen(r)
		text := secretPrefixes[r.Intn(len(secretPrefixes))] + secret
		for _, out := range []string{redactSecrets(text), Of("Bash", map[string]any{"command": text})} {
			// A JWT's parts are judged apart: what may not show is any 12 characters of it.
			if n := longestShown(out, secret); n >= 12 {
				if n == len(secret) {
					shown++
				} else {
					fragments++
				}
				if shown+fragments <= 5 {
					t.Errorf("%s: %d characters shown: %q => %q", shape.name, n, text, out)
				}
			}
		}
	}
	fmt.Printf("secret fuzz: 1000 secrets, shown whole %d, shown as 12+ characters %d\n", shown, fragments)
	if shown+fragments > 0 {
		t.Fatalf("%d secrets shown whole and %d in part", shown, fragments)
	}
}

// AWS's documented example secret and key id, which an earlier version of the path rule showed. Built from parts at run time, so
// no secret-shaped literal sits in the tree for a scanner to find.
func TestTheDocumentedExampleSecretIsHidden(t *testing.T) {
	head, tail := "wJalrXUtnFEMI", "bPxRfiCY"+"EXAMPLEKEY"
	secret := head + "/" + "K7MDENG" + "/" + tail
	keyID := "AKIA" + "IOSFODNN7" + "EXAMPLE"
	for _, text := range []string{
		"aws configure set aws_secret_access_key " + secret,
		"deploy " + secret,
		"export AWS_ACCESS_KEY_ID" + "=" + keyID,
		"aws s3 ls --key " + keyID,
	} {
		out := redactSecrets(text)
		for _, part := range []string{head, tail, keyID} {
			if strings.Contains(out, part) {
				t.Errorf("%q shows %q: %q", text, part, out)
			}
		}
	}
}

// A reset link keeps its host and route and loses its token; a secrets directory keeps its directories and loses its file.
func TestATokenSegmentGoesAndTheRestStays(t *testing.T) {
	// Tokens drawn at run time from a seeded source: the test holds no secret-shaped literal.
	r := rand.New(rand.NewSource(72))
	token := func(n int) string {
		for {
			if s := randFrom(r, alnumChars, n); looksOpaque(s) {
				return s
			}
		}
	}
	short, long := token(24), token(36)
	cases := map[string]string{
		"https://example.com/reset-password/confirm/" + short: "https://example.com/reset-password/confirm/«redacted»",
		"/var/run/secrets/kubernetes/serviceaccount/" + short: "/var/run/secrets/kubernetes/serviceaccount/«redacted»",
		"/mnt/notes/" + long + "/today.txt":                   "/mnt/notes/«redacted»/today.txt",
	}
	for in, want := range cases {
		if got := redactSecrets(in); got != want {
			t.Errorf("%q => %q, want %q", in, got, want)
		}
	}
}

func generatedPaths(r *rand.Rand, n int) []string {
	roots := []string{"/Users/owner", "/home/sam", "~", "/mnt/Documents", "/Volumes/Backup2TB", "C:/Users/owner", "/srv/share", "/data", "./work", "/var/lib/openassist/Spaces"}
	dirs := []string{"Documents", "Downloads", "Desktop", "Projects", "Reports2025", "Photos", "Notes2024", "Q3Report", "ClientAcme42", "MyThesisDraft2024", "OneDrive", "iCloudDrive", "Work", "Archive2019", "Controller2025", "node_modules", "src", "Chapter3", "Figures", "Invoices", "2026", "11", "2025-01-16", "Forms2", "Archive", "Kitchen2026", "Trip2025", "Hills", "Album01", "Season2", "v2", "Final", "FINAL2", "Rev3B", "Mobile Documents", "com~apple~CloudDocs", "AppData", "Local", "Temp", "Camera Roll", "WhatsApp Images", "Screenshots", "School", "CS101", "Homework3", "ProjectX2", "iPhone15Pro", "DCIM", "100APPLE", "MyBook4TB", "TimeMachine2024"}
	files := []func() string{
		func() string { return fmt.Sprintf("IMG_%04d.HEIC", r.Intn(10000)) },
		func() string { return fmt.Sprintf("DSC%05d.JPG", r.Intn(100000)) },
		func() string {
			return fmt.Sprintf("IMG_2025%02d%02d_%06d.jpg", 1+r.Intn(12), 1+r.Intn(28), r.Intn(240000))
		},
		func() string {
			return fmt.Sprintf("Screenshot2025-01-%02dat%d.%02d.%02dAM.png", 1+r.Intn(28), 1+r.Intn(12), r.Intn(60), r.Intn(60))
		},
		func() string { return fmt.Sprintf("Invoice2025Q%dMarch.docx", 1+r.Intn(4)) },
		func() string { return fmt.Sprintf("Budget2026v%d.xlsx", 1+r.Intn(9)) },
		func() string { return "summary.md" },
		func() string { return fmt.Sprintf("Proposal_v%d_FINAL%d.pdf", 1+r.Intn(5), 1+r.Intn(3)) },
		func() string { return fmt.Sprintf("Fig%db_ResultsV%d.png", 1+r.Intn(9), 1+r.Intn(4)) },
		func() string { return fmt.Sprintf("EmployerCopy%d.pdf", 2020+r.Intn(6)) },
		func() string { return fmt.Sprintf("Report_Panel_%02d%02d2025.pdf", 1+r.Intn(12), 1+r.Intn(28)) },
		func() string { return fmt.Sprintf("%02dAirbagRemastered%d.flac", 1+r.Intn(12), 1997+r.Intn(20)) },
		func() string { return fmt.Sprintf("S%02dE%02d-TheOne1080pWEBDL.mkv", 1+r.Intn(9), 1+r.Intn(22)) },
		func() string {
			return fmt.Sprintf("vzdump-qemu-%d-2026_01_%02d-03_00_01.vma.zst", 100+r.Intn(50), 1+r.Intn(28))
		},
		func() string { return fmt.Sprintf("Form-2025-SignedCopy%d.pdf", 1+r.Intn(3)) },
		func() string {
			return fmt.Sprintf("WhatsApp Image 2025-01-%02d at %d.%02d.%02d PM.jpeg", 1+r.Intn(28), 1+r.Intn(12), r.Intn(60), r.Intn(60))
		},
		func() string {
			return fmt.Sprintf("PXL_2025%02d%02d_%09d.jpg", 1+r.Intn(12), 1+r.Intn(28), r.Intn(999999999))
		},
		func() string { return fmt.Sprintf("Lab3Report-CS101-Fall2025-v%d.docx", 1+r.Intn(5)) },
		func() string { return fmt.Sprintf("Receipt-%010d.pdf", r.Intn(1000000000)) },
		func() string { return fmt.Sprintf("MVI_%04dA%dB.MOV", r.Intn(10000), r.Intn(10)) },
	}
	out := make([]string, n)
	for i := range out {
		parts := []string{roots[r.Intn(len(roots))]}
		for d := 2 + r.Intn(4); d > 0; d-- {
			parts = append(parts, dirs[r.Intn(len(dirs))])
		}
		out[i] = strings.Join(append(parts, files[r.Intn(len(files))]()), "/")
	}
	return out
}

func TestThePathsPeopleHaveStayReadable(t *testing.T) {
	paths := generatedPaths(rand.New(rand.NewSource(200)), 200)
	visible := 0
	for _, p := range paths {
		if out := Action("mcp__filesystem__write_file", map[string]any{"path": p, "content": "x"}); strings.Contains(out, p) {
			visible++
		} else {
			t.Logf("hidden: %q", p)
		}
	}
	fmt.Printf("path fuzz: %d of %d paths fully visible\n", visible, len(paths))
	if visible*100 < len(paths)*95 {
		t.Fatalf("only %d of %d paths stay visible", visible, len(paths))
	}
}
