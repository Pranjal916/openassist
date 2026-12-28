package shell

import "testing"

// `wget --use-askpass=COMMAND` runs the command it names (GNU Wget 1.20 and later), and so do `-e`/`--execute` (any wgetrc command, `use_askpass=CMD` among them) and `--config=FILE` (a
// wgetrc). Wget is an options row and no longer a data row. Its option list is every `-` and `--` entry of the GNU Wget manual.
func TestWgetIsAnOptionsRowAndNoOptionOfItRunsACommandUnread(t *testing.T) {
	if row := strictTable["wget"]; row == nil || row.kind != kOptions {
		t.Fatalf("wget is not an options row: %+v", row)
	}
	for _, line := range []string{
		`wget --use-askpass=./x https://example.test/x`,
		`wget --use-askpass https://example.test/x`, // no command: wget takes WGET_ASKPASS, then SSH_ASKPASS, from the environment
		`wget --use-ask=./x https://example.test/x`, // getopt takes any unambiguous abbreviation
		`wget -e use_askpass=./x https://example.test/x`,
		`wget -euse_askpass=./x https://example.test/x`,
		`wget -qe use_askpass=./x https://example.test/x`,
		`wget --execute=use_askpass=./x https://example.test/x`,
		`wget --execute "use_askpass=./x" https://example.test/x`,
		`wget --exec=use_askpass=./x https://example.test/x`,
		`wget --config=./rc https://example.test/x`,
		`wget -r -np -e robots=off https://example.test/a/`,
	} {
		if v := readsStrict(line); !v.Paused || v.Reason != ReasonExecOption || v.Class() != "ask" {
			t.Errorf("%q: %s %s", line, v.Class(), v.ID())
		}
	}
	for _, line := range []string{
		`wget https://example.test/x`,
		`wget -qO- https://example.test/x`,
		`wget -q -O out.html https://example.test/x`,
		`wget -nv https://example.test/x`,
		`wget -c --tries=3 -T 10 https://example.test/x`,
		`wget -r -np -nH -P /tmp/x -A '*.pdf' https://example.test/a/`,
		`wget --header="X-Test: 1" --user-agent=ua --no-check-certificate https://example.test/`,
		`wget --post-data=a=1 --method=POST https://example.test/x`,
		`wget -qO- -- "$url"`,
		`wget -O - "./$name"`,
	} {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q paused with %s", line, v.ID())
		}
	}
	// A word the line computes may be `--use-askpass=...`, so it pauses where an option may stand and is bounced to be written out.
	for _, line := range []string{`wget "$url"`, `wget -qO- "$url"`, `wget $opts https://example.test/x`} {
		if v := readsStrict(line); !v.Paused || v.Reason != ReasonComputedWord {
			t.Errorf("%q: %s", line, v.ID())
		}
	}
}

// curl was read against `curl --help all` (curl 8.7.1): no option runs a program on this machine. `-Q`/`--quote` sends commands to the server, `--engine` names a crypto engine and `-K` reads
// more options from a file; none is a command run here.
func TestCurlStaysADataRow(t *testing.T) {
	if row := strictTable["curl"]; row == nil || row.kind != kData {
		t.Fatalf("curl is not a data row: %+v", row)
	}
	if v := readsStrict(`curl -sS "$url"`); v.Paused {
		t.Errorf("paused with %s", v.ID())
	}
}
