package shell

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// CDPATH makes `cd etc` look the name up in another directory, and a write to DIRSTACK moves the next `popd` or `pushd +N` wherever the line says. A line that names either is
// read as moving to a place nobody can name, so a program that writes where it runs (tar, git init) asks.
func TestACDPATHOrDIRSTACKWriteMovesTheLineOut(t *testing.T) {
	for _, line := range []string{
		`CDPATH=/; cd etc && git init`, `export CDPATH=/; cd etc && tar -xf a.tar`, `CDPATH=/ cd etc && tar -xf a.tar`, `declare -x CDPATH=/; cd etc && git init`,
		`printf -v CDPATH /; cd etc && tar -xf a.tar`, `: ${CDPATH:=/}; cd etc && tar -xf a.tar`, `read CDPATH <<< /; cd etc && tar -xf a.tar`,
		`pushd sub; DIRSTACK[1]=/etc; popd; tar -xf a.tar`, `pushd sub; DIRSTACK+=(/etc); pushd +1; tar -xf a.tar`, `pushd sub; DIRSTACK[1]=/etc; popd; git init`,
		`bash -c 'CDPATH=/; cd etc && tar -xf a.tar'`,
	} {
		if c := Classify(line, "/workspace"); !c.Uncertain {
			t.Errorf("%q: a move CDPATH or DIRSTACK steers was read as a move below the call's directory (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{`cd sub && tar -xf a.tar`, `pushd sub; popd; tar -xf a.tar`, `cd sub && git init`, `pushd sub && make && popd`} {
		if c := Classify(line, "/workspace"); c.Uncertain {
			t.Errorf("%q: a move below the call's directory asks: %s", line, c.Why)
		}
	}
}

// gzip, xz and bzip2 with -c or --stdout write to standard output and keep the file, decompressing or not, so they are reads; a letter the read does not name (-f, a value-taking
// -C in another case, a `--`) still asks.
func TestDecompressingToStandardOutputIsARead(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`gzip -dc a.gz`, `gzip -cd a.gz`, `gzip -d -c a.gz`, `gzip --stdout -d a.gz`, `gzip --decompress --stdout a.gz`, `gunzip -c a.gz`, `gunzip --stdout a.gz`,
		`xz -dc a.xz`, `xz -d --stdout a.xz`, `unxz -c a.xz`, `bzip2 -dc a.bz2`, `bunzip2 -c a.bz2`, `bzip2 -c a > a.bz2`, `xz -c a > a.xz`, `gzip -dc a.gz | tar -x`,
		`gzip -c a > a.gz`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("%q: a decompress to standard output asks, though it removes nothing", line)
		}
	}
	for _, line := range []string{
		`gzip -d a.gz`, `gunzip a.gz`, `xz -d a.xz`, `bzip2 -d a.bz2`, `gzip a`, `gzip -dcf a.gz`, `gzip -dc -- a.gz`, `xz -dC crc32 a.xz`, `xz -d -C crc32 a.xz`,
		`gzip -dC a.gz`, `gzip -d -c -S .x a.x`, `unxz -C crc32 a.xz`,
		// a quoted, escaped or computed flag is a flag: `-S` takes the `-c` as its suffix, `-C` takes a check type, and the file is removed
		`gzip -d "-S" -c a-c`, `gzip -d '-S' -c a-c`, `gzip -d \-S -c a-c`, `gzip -d '--suffix' -c a-c`, `gunzip "-S" -c a-c`, `xz -d "-S" -c a-c`, `xz -d "-C" crc32 a.xz`,
		`xz -d '-C' crc32 a.xz`, `xz -d \-C crc32 a.xz`, `xz "-dC" crc32 a.xz`, `xz "-C" crc32 a`, `gzip -d $X -c a-c`, `gzip -d "$X" -c a-c`, `gzip -dc -$X a.gz`, `crontab -l "-r"`,
		// a word the shell splits or expands may come to a flag anywhere in it
		`gzip -d x$IFS-S -c a-c`, `gzip -d x${IFS}-S -c a-c`, "gzip -d x$(printf ' -S') -c a-c", "gzip -d x`printf -- -S` -c a-c", `gzip -d {-S,x} -c a-c`,
		`gunzip x$IFS-S -c a-c`, `gunzip x${IFS}-S -c a-c`, "gunzip x$(printf ' -S') -c a-c", "gunzip x`printf -- -S` -c a-c", `gunzip {-S,x} -c a-c`,
		`xz -d x$IFS-S -c a-c`, `xz -d x${IFS}-S -c a-c`, "xz -d x$(printf ' -S') -c a-c", "xz -d x`printf -- -S` -c a-c", `xz -d {-S,x} -c a-c`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%q: a compressor that may remove its file was read as a read", line)
		}
	}
}

// each sg or sem operand is read at its own level, so a chain of them is bounded by the wrapper chain (32 links) and not by the nesting bound (8 levels): the write at the end of
// a chain of nine or twenty is read, and one past both bounds still gives up and pauses. A line past both is still read in time.
func TestAnSgOrSemChainIsReadToItsWrite(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, prefix := range []string{strings.Repeat("strace sem ", 9), strings.Repeat("strace sem ", 20), strings.Repeat("flock l sg g strace ", 13), strings.Repeat("sg g ", 30)} {
		line := prefix + "cp a /etc/x"
		c := Classify(line, "/workspace")
		if !strings.Contains(strings.Join(c.Writes, " "), "/etc/x") {
			t.Errorf("%q: the write at the end of the chain was not read (%v, %s)", line, c.Writes, c.Why)
		}
	}
	if !paused(strings.Repeat("strace sem ", 60)+"touch x", patterns) {
		t.Error("a chain past both bounds was not paused")
	}
	// A destination that is computed is still judged by what it spells: uncertainty does not erase the write.
	if c := Classify(strings.Repeat("strace sem ", 9)+"cp a /etc/x${x}", "/workspace"); !c.Uncertain || !strings.Contains(strings.Join(c.Writes, " "), "/etc/x") {
		t.Errorf("a computed destination behind a chain lost its write or its pause (%v, %v)", c.Writes, c.Uncertain)
	}
}

// a dotted name given a command flag may be a shell under any name PATH holds (`evil.sh`, a script by its path), so its line is read and the call is not vouched for.
func TestADottedNameGivenACommandLineIsAShellCall(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{`evil.sh -c 'cp a /etc/x'`, `./x.py -c 'cp a /etc/x'`, `evil.sh -c 'touch x'`, `evil.sh -e -c 'cp a /etc/x'`, `evil.sh -ec 'cp a /etc/x'`, `./x.py -x -c 'cp a /etc/x'`, `evil.sh --norc -c 'cp a /etc/x'`, `run.bash -c 'git push origin main'`, `build.sh -c config`, `/opt/x.y/z.sh -c ls`,
		// a hidden or underscore-led name is a file name too
		`.x.py -c 'cp a /etc/x'`, `./.x.py -c 'cp a /etc/x'`, `.evil.sh -c 'cp a /etc/x'`, `_x.py -c 'cp a /etc/x'`, `./_x.py -c 'cp a /etc/x'`, `.evil -c 'cp a /etc/x'`,
		`.x.py -ec 'cp a /etc/x'`, `.x.py -e -c 'cp a /etc/x'`, `_x.py --norc -c 'cp a /etc/x'`, `nice .x.py -c 'cp a /etc/x'`, `find a.d -exec .x.py -c 'cp a /etc/x' \;`,
		// a command flag behind a lone `+`, an operand or a valued option (bash passes over a lone `+`)
		`mysh + -c 'cp a /etc/x'`, `evil.sh + -c 'cp a /etc/x'`, `evil.sh x -c 'cp a /etc/x'`, `evil.sh +o posix -c 'cp a /etc/x'`, `.x.py + -ec 'cp a /etc/x'`,
		`mysh x +c 'cp a /etc/x'`, `evil.sh x --command 'cp a /etc/x'`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: a dotted name's command line ran unread (%v)", line, c.Writes)
		}
		if c := Classify(line, "/workspace"); strings.Contains(line, "/etc/x") && !strings.Contains(strings.Join(c.Writes, " "), "/etc/x") {
			t.Errorf("%q: the write in a dotted name's command line was not read (%v)", line, c.Writes)
		}
	}
}

// A find action's command ends at a `;` or at a `+` right after `{}` (GNU and BSD find alike), so a `+` anywhere else is one of its arguments and the write behind it is read: master
// read `find . -exec cp + /etc/x \;` as a bare `cp`. An interpreter an action hands a script file runs code that is not on the line, as it does at the top of a line.
func TestAFindActionEndsAtASemicolonOrAPlusAfterBraces(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`find . -exec cp + /etc/x \;`, `find a.d -exec cp + /etc/x \;`, `find . -exec tee + /etc/x \;`, `find . -exec install + /etc/x \;`, `find . -exec ln -sf + /etc/x \;`,
		`find . -exec cp + /etc/x {} \;`, `find . -execdir cp + /etc/x \;`, `find . -ok cp + /etc/x \;`,
	} {
		if c := Classify(line, "/workspace"); !strings.Contains(strings.Join(c.Writes, " "), "/etc/x") {
			t.Errorf("%q: the write after a `+` that ends nothing was not read (%v, %s)", line, c.Writes, c.Why)
		}
	}
	// The strict reader reads the same action to its end: what an `env` or `xargs` there runs is read, and here it is a program the reader does not know.
	for _, line := range []string{`find . -exec env + bash x.sh \;`, `find . -exec xargs + sh x.sh \;`} {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q: the strict reader read it to the end", line)
		}
	}
	for _, line := range []string{
		`find . -exec python3 x.py \;`, `find a.d -exec python3 x.py {} \;`, `find . -exec perl x.pl {} +`, `find . -exec node x.js \;`, `find . -execdir ruby x.rb \;`,
		`find a.d -exec evil.sh + -c 'cp a /etc/x' \;`, `find . -exec mysh + -c 'cp a /etc/x' \;`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: a find action that runs code not on the line did not ask", line)
		}
	}
	for _, line := range []string{`find . -exec ls {} +`, `find . -name x -exec cat {} \;`, `find . -exec wc -l {} + -print`} {
		if c := Classify(line, "/workspace"); len(c.Writes) > 0 {
			t.Errorf("%q: a find that reads names a write %v", line, c.Writes)
		}
	}
}

// a compressor takes options from its environment (`GZIP`, `GZIP_OPT`, `XZ_OPT`, `XZ_DEFAULTS`, `BZIP2`, `BZIP`, `ZSTD_CLEVEL`), so a line that sets one, inline, through `env`
// or by an export, is no read and asks as any other gzip, xz or bzip2: `GZIP=-S gzip -dc a-c` decompresses `a-c` in place.
func TestACompressorsEnvironmentOptionsAreNoRead(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`GZIP=-S gzip -dc a-c`, `GZIP='-S .x' gzip -dc a.x`, `GZIP_OPT=-S gzip -dc a-c`, `env GZIP=-S gzip -dc a-c`, `env -i GZIP=-S gunzip -c a-c`, `GZIP=-S gunzip -c a-c`,
		`export GZIP=-S; gzip -dc a-c`, `XZ_OPT=-S xz -dc a-c`, `XZ_DEFAULTS=-k xz -dc a.xz`, `env XZ_OPT=-S unxz -c a-c`, `BZIP2=-k bzip2 -dc a.bz2`, `BZIP=-k bunzip2 -c a.bz2`,
		`ZSTD_CLEVEL=3 gzip -dc a.gz`, `GZIP=-S gzip -dc a-c > out`, `sudo GZIP=-S gzip -dc a-c`, `"GZIP"=-S gzip -dc a-c`, `bash -c 'GZIP=-S gzip -dc a-c'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%q: a compressor given options by its environment was read as a read", line)
		}
	}
	for _, line := range []string{`gzip -dc a.gz`, `FOO=1 gzip -dc a.gz`, `LC_ALL=C xz -dc a.xz`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("%q: a decompress to standard output asks", line)
		}
	}
}

// four gaps a review found, each closed by asking.
//
// `-ok` and `-okdir` take no `{} +` batch, so their command runs to the `;` and its write is read. A lone `+` among a shell's options is passed over wherever the shell stands, as bash
// passes over it. A file name with a dot is any name no plain file name rules out. An archiver given options by its environment (TAR_OPTIONS, ZIPOPT, UNZIP) is not read from its words.
func TestTheShellReaderGapsOf3246Ask(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{`find . -ok cp {} + /etc/x \;`, `yes | find . -ok cp {} + /etc/x \;`, `find . -okdir cp {} + /etc/x \;`, `find . -ok tee {} + /etc/x \;`} {
		if c := Classify(line, "/workspace"); !strings.Contains(strings.Join(c.Writes, " "), "/etc/x") {
			t.Errorf("%q: the write after an -ok's `{} +` was not read (%v, %s)", line, c.Writes, c.Why)
		}
	}
	if v := readsStrict(`find . -ok env {} + bash x.sh \;`); !v.Paused {
		t.Error("the strict reader ended an -ok at `{} +`")
	}
	for _, line := range []string{
		// a lone `+` behind another command
		`docker exec c evil.sh + -c 'cp a /etc/x'`, `docker exec c mysh + -c 'cp a /etc/x'`, `docker exec c ./mysh + -c 'cp a /etc/x'`, `docker exec c .x.py + -c 'cp a /etc/x'`,
		`docker exec c evil.sh + + -c 'cp a /etc/x'`, `docker exec c evil.sh -e + -c 'cp a /etc/x'`,
		// a dotted name of any characters a file name may hold
		`x~.sh -c 'cp a /etc/x'`, `..x.sh -c 'cp a /etc/x'`, `x#y.sh -c 'cp a /etc/x'`, `x,y.sh -c 'cp a /etc/x'`, `x%.sh -c 'cp a /etc/x'`, `x:y.sh -c 'cp a /etc/x'`,
		`+x.sh -c 'cp a /etc/x'`, `é.sh -c 'cp a /etc/x'`, `x. -c 'cp a /etc/x'`, `.x. -c 'cp a /etc/x'`, `docker exec c x~.sh -c 'cp a /etc/x'`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: a shell's command line ran unread (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{
		`TAR_OPTIONS=--remove-files tar -cf a.tar d`, `TAR_OPTIONS='-C /etc' tar -xf a.tar`, `env TAR_OPTIONS=--remove-files tar -cf a.tar d`, `export TAR_OPTIONS=--remove-files; tar -cf a.tar d`,
		`ZIPOPT=-m zip a.zip f`, `ZIP=-m zip a.zip f`, `UNZIP=-o unzip a.zip`, `UNZIPOPT=-o unzip a.zip`, `TAR_OPTIONS=--remove-files xargs tar -cf a.tar`, `sudo TAR_OPTIONS=-P tar -xf a.tar`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%q: an archiver given options by its environment was read from its words", line)
		}
	}
	for _, line := range []string{`find . -ok ls {} \;`, `find . -exec ls {} +`, `tar -cf a.tar d`, `tar -xf a.tar`, `zip a.zip f`, `unzip a.zip`, `gcc -o a.out -c x.c`, `docker run --cpus 1.5 img sh -c 'ls'`} {
		if paused(line, patterns) {
			t.Errorf("%q: asks (%s)", line, Classify(line, "/workspace").Why)
		}
	}
}

// a model unpacking what fetch_source saved wrote `cd /workspace && tar xzf sources/x.tar.gz`, and the card said what it does is not known. A move to a
// literal absolute path that is the call's own directory, or below it, is a move below it, as `cd sub` is; one anywhere else, computed, climbing or with no cwd still asks.
func TestAMoveToTheCallsOwnDirectoryByItsAbsolutePathIsAMoveBelowIt(t *testing.T) {
	for _, line := range []string{
		`cd /workspace && tar xzf sources/itsdangerous-HEAD.tar.gz && ls -la`, `cd /workspace/ && tar -xf a.tar`, `cd /workspace/sub && tar -xf a.tar`,
		`pushd /workspace/sub && unzip a.zip && popd`, `cd "/workspace" && git init`, `cd /workspace && tar -xf a.tar > out.txt`,
	} {
		if c := Classify(line, "/workspace"); c.Uncertain {
			t.Errorf("%q: a move to the call's own directory asks: %s", line, c.Why)
		}
	}
	for _, line := range []string{
		`cd /etc && tar -xf a.tar`, `cd /workspacex && tar -xf a.tar`, `cd /workspace/.. && tar -xf a.tar`, `cd /workspace/sub/../.. && tar -xf a.tar`,
		`cd /workspace/$D && tar -xf a.tar`, `cd /workspace && cd /etc && tar -xf a.tar`, `CDPATH=/; cd /workspace && tar -xf a.tar`, `cd /workspace/.. && tar -xf a.tar > out.txt`,
	} {
		if c := Classify(line, "/workspace"); !c.Uncertain {
			t.Errorf("%q: a move away from the call's directory was read as below it (%v)", line, c.Writes)
		}
	}
	if c := Classify(`cd /workspace && tar -xf a.tar`, ""); !c.Uncertain {
		t.Errorf("with no working directory a move cannot be placed against it (%v)", c.Writes)
	}
}

// a move below the call's directory is judged where it lands. `cd link` and `cd /workspace/link` with the link pointing
// out of the folder land outside it, so what tar writes there cannot be placed and asks; so does a link reached by an earlier move.
func TestAMoveThroughALinkOutOfTheCallsDirectoryIsNotBelowIt(t *testing.T) {
	ws, _ := filepath.EvalSymlinks(t.TempDir())
	out := t.TempDir()
	for _, dir := range []string{"real", "sub"} {
		if err := os.MkdirAll(filepath.Join(ws, dir), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, link := range []string{"link", "sub/link"} {
		if err := os.Symlink(out, filepath.Join(ws, link)); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.Symlink(filepath.Join(ws, "real"), filepath.Join(ws, "inside")); err != nil {
		t.Fatal(err)
	}
	for _, line := range []string{
		`cd link && tar -xf a.tar`, `cd ` + ws + `/link && tar xzf sources/x.tar.gz`, `pushd link && unzip a.zip && popd`, `cd link/deeper && git init`,
		`cd sub && cd link && tar -xf a.tar`, `cd "` + ws + `/sub/link" && tar -xf a.tar`,
	} {
		if c := Classify(line, ws); !c.Uncertain {
			t.Errorf("%q: a move through a link out of the call's directory was read as below it (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{`cd real && tar -xf a.tar`, `cd ` + ws + `/inside && tar -xf a.tar`, `cd sub && cd real && tar -xf a.tar`} {
		if c := Classify(line, ws); c.Uncertain {
			t.Errorf("%q: a move that stays below the call's directory asks: %s", line, c.Why)
		}
	}
}

// what a launcher hands on is read as a command of the line, as `sh -c`'s line is: a destroy behind `uv run` or `npx` is held and a write
// outside the workspace is measured. A find word the shell computes or expands, quoted or not, and a quoted primary, may be a
// primary the line does not show, so it asks; only a literal word is read as written.
func TestALaunchersCommandAndAFindsComputedWordsAreRead(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		"uvx --from x cp a /etc/x", "uv run --weird rm -rf build", // launcher options this reader does not know: the program is not read
		"uv run rm -rf build", "uvx rm -rf build", "uv tool run rm -rf build", "npx rm -rf build", "npm exec -- rm -rf build", "pnpm exec rm -rf build",
		`uv run awk 'BEGIN{system("x")}'`, "npx -y node -e 1", `uv run find . -delete`,
		`d=-delete; find . "$d"`, `d=-delete; find "$d" -name x`, `set -- -delete; find . "$1"`, `find . $'-delete'`, `find . "-delete"`, `find . "-exec" rm {} \;`, `find . *`,
		`e=-exec; find . "$e" cp a /etc/x \;`, `find . -ex* cp a /etc/x \;`, `f=-fprint; find . "$f" /etc/x`, `find . $'-exec' rm -rf /etc \;`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q ran unread (%s)", line, Classify(line, "/workspace").Why)
		}
	}
	for _, tc := range []struct{ line, want string }{
		{"uv run cp a /etc/x", "/etc/x"}, {"npx cp a /etc/x", "/etc/x"}, {"uv run tee /etc/x", "/etc/x"}, {"uvx --python 3.12 cp a /etc/x", "/etc/x"},
	} {
		if c := Classify(tc.line, "/workspace"); !slicesContain(c.Writes, tc.want) && !c.Uncertain {
			t.Errorf("%q: names %v, not %s", tc.line, c.Writes, tc.want)
		}
	}
	for _, line := range []string{"uv run pytest -q", "npx jest", "find . -name '*.py'", `find . -name "*.go" -type f`, "uv sync", "find . -maxdepth 2"} {
		if paused(line, patterns) {
			t.Errorf("%q paused (%s)", line, Classify(line, "/workspace").Why)
		}
	}
}

// a dotted script given words the shell computes may be a shell given `-c`, as its slashed spelling is.
func TestADottedScriptGivenComputedWordsAsks(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{`.x.py "$@"`, `.x.py $*`, `x.py "$@"`, `set -- -c 'rm -rf /etc'; .x.py "$@"`, `evil.sh "$f" 'rm x'`} {
		if !paused(line, patterns) {
			t.Errorf("%q ran unread", line)
		}
	}
}
