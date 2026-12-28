# Shell reader: allow only what is fully read

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

**Contracts:** none of its own.

The sentinel reads every shell command before it decides. The spelling reader (`gateway/internal/shell/shell.go`) is a denylist of bad spellings. The strict reader (`strict*.go`) asks instead "can I name every program this line runs and every option it gives them?": if yes, the rails apply; if no, the line pauses, so an unlisted spelling lands on "no" with no code change. Command-text rules are no security boundary; a pause costs a tap. Code: `gateway/internal/shell`, `gateway/internal/policy/shell_reader.go`; parse tree from `mvdan.cc/sh/v3/syntax`.

## What ships today: shadow

The spelling reader decides; the strict reader runs beside it and writes its answer on the audit row.

- **The key.** `shell_reader` in `config/policy.json` is `"off"` or `"shadow"` (shipped); the loader refuses `"enforce"` (`validateShellReader`).
- **The audit row.** `strict` (`pass`, `ask`, `bounce`) on the decision row of a shell call the rule chain decides, while the key is `shadow`; `strict_reason` (`<reason id>:<label>`) with `ask` or `bounce`. A shell decision row without `strict` is missing data, not a pass. `core/security/audit_read.py` serves `strict`, never `strict_reason`; the CSV export carries neither. `TestShadowChangesNoDecision` pins that shadow moves no decision.
- **The backstop**, live in shadow (`strict_backstop.go`): `Classify` holds a line with a computed word of git anywhere in a line that builds a word (`c=-c; git clone "$c$d"`, also behind an unlisted wrapper or `{git,clone}`), and a line that runs git and could not be read. Every other strict pause is a shadow row.

Not built: `enforce`; learned rows (`StrictOptions.Learned` is read, nothing fills it); sending a bounce to the agent; removing the spelling reader.

## The rule

### Three kinds of word

- **Literal**: plain and quoted text; no `$`, backtick, glob, brace, `~` or `$'...'`.
- **Operand-proven**: computed but provably one field and not an option: opens with a literal that is not `-` or `+` and holds no unquoted expansion (`"origin/$b"`, `"./$d"`); or every name in it is known and its text opens with neither; or it follows a literal `--` or is a listed option's value.
- **Computed**: everything else, including `"$@"` and `"${a[@]}"` anywhere, a word opening with an empty quote or with `*?[{`.

A name is **known** when the line binds it exactly once by a plain literal assignment before use or a `for` over literals, or the child environment gives it and the line never binds it (`$HOME`, `$PWD`, `$TMPDIR`). Any second binding (`read`, `+=`, `printf -v`, a subshell, `${x:=...}`, arithmetic, a nested `bash -c`) makes it unknown. Assigning `IFS` makes every unquoted expansion computed; a computed binding target makes every name unknown.

### The table: six kinds of row

The command name must be literal; a program not on the table pauses (`unknown-program`). The table is Go data (`strict_table.go`, `strict_gitsubs.go`), so a room cannot edit it.

| kind | words after the name | rows |
|---|---|---|
| data: no option runs a command | any | `dataRows` (`ls cat grep jq cp mv rm curl ...`) |
| options: some option runs a command or script | literal options on the row's list; an exec option pauses; a computed word must be operand-proven; a script is read by a checker | `find sed awk sort tar rg split install wget zip` and aliases |
| wrapper | own options literal and listed; the rest read as a command | `env sudo nohup time command exec nice timeout xargs su ...`; `find -exec ... ;` |
| line: a command line in one word | literal or known; parsed and read by this rule | `bash sh zsh dash ksh ash` (`-c`), `eval`, `trap`, `watch` |
| program: runs code not on the line | pauses unless only `--version` | `python node ruby perl ...`, `.`, `source` |
| git | git's options listed (`-c`, `--config-env` go through the configuration rules; `--exec-path=` pauses); the subcommand is a second table | `git` |

An unlisted git subcommand pauses as `unknown-program:git <sub>`, which also stops an alias (`difftool` is unlisted on purpose). A program named by a path outside the system program directories pauses as `program-not-on-line:path`. An options row's `spec()` string (`strict_opts.go`): `-n` flag, `-e=` value, `-i?` optional glued value, `!-I=` runs a command, `>-exec` carries one up to `;` or `+`; any abbreviation of a long exec option is held.

### Arithmetic

`$((...))`, `((...))`, `let`, a subscript, `${x:off:len}` and `[[ a -eq b ]]` are read when every name in them is unbound or bound only to integers (a literal, an arithmetic result, `${#x}`, `$?`, `$#`, `$(... | wc -l)`, `$(wc -l < f)`, `$(date +%s)`). Any other binding pauses as `arith-name`: `x='a[$(cmd)]'; echo $((x))` runs `cmd`.

### Scripts and a few special readings

- `sed` and `awk` scripts are read by `strict_script.go`, which refuses what runs or writes (awk `system`, a pipe, `getline`, `print >`; sed `e`, `w`, an unknown `s` flag). A computed script or `-f` is not read; a regex GNU and BSD sed end differently is refused.
- A shell's own options are one closed grammar both readers share (`readShellCall` in `shellcall.go`); any other option, or one the line builds, pauses. csh, tcsh, fish, pwsh and nu always pause.
- The write rail measures a relative destination against the cwd only while nothing moves the program (`changesDirectory`, `wrapperSpecs`, `destinationOptions`).
- A `trap` with a body pauses as `computed-line`; `trap -`, `-l`, `-p` and an empty body pass.

### What a pause says

| reason | class | label |
|---|---|---|
| `computed-name`, `computed-word`, `computed-line`, `arith-name` | `bounce`: the agent would respell (`bounced` in `strict.go`) | the program (`computed-word:git pull`) |
| `unknown-option`, `exec-option`, `script-not-read`, `unknown-program`, `program-not-on-line`, `env-name`, `unreadable` | `ask`: the owner | program and option, or the env name |

`TestWhoAnswersAPause` pins each class. **Labels hold names, never values**: a word is kept only if it is at most 24 characters of `[A-Za-z0-9-+_.]`, looks like no random string or hex run, and has no key shape (`digest.HasSecretShape`); otherwise it is `other`. Env names come only from `envchange.go`'s lists.

**Bounds.** A line is `unreadable` past 64 KiB, with a CR or NUL, past 4,096 `(` or 4,096 `{`/`!`/opening keywords, nested past eight levels, unparsable, holding an unknown node type, or needing more than eight passes; a reader panic is `unreadable` too.

## Named shapes

| line | verdict |
|---|---|
| `n=$(wc -l <f); echo $((n+1))` | pass |
| `x=$(cat f); echo $((x))` | bounce `arith-name` |
| `b=main; git pull origin "$b"`, `git clone -- "$url" "$dir"`, `find "./$d" -type f` | pass |
| `git pull origin "$b"` (b unknown), `git clone "$url" "$dir"` | bounce `computed-word:git pull` |
| `c=-c; git clone "$c" core.hooksPath=./h src d`, `find "$d" -type f`, `bash -c "$l"`, `bash +c x` | pause |
| `bash -lc 'ls -la'`, `timeout 30 ls` | pass |

## What it still does not close

1. A repository the room wrote (`.git/config`, hooks, `.gitattributes`): any allowed git row runs it.
2. Environment names that pick code: a closed list (`envchange.go`), not a rule.
3. A wrong table row (a data program with an exec option); each row is reviewed against its man page.
4. Files a data-row program writes itself (`dd of=`, `curl -o`).

`TestTheDocumentedOpenGapsAreStillOpen` (`opengaps_test.go`) pins what the spelling reader still passes.

## Tests

`gateway/internal/shell`: `strict_table_test.go` (every row's pass and pause lines), `testdata/strict/` (`pass.txt`, `pause.txt`, `pause_legacy.txt`, `oracle.txt`, read by `strict_fixtures_test.go`), `strict_oracle_test.go` (real bash with stub programs), `strict_walk_test.go`, `strict_hardening_test.go` (`BenchmarkStrictWorstShapes`), `strict_enforce_walls_test.go`, `strict_backstop_test.go`; `gateway/internal/policy/shell_reader_test.go`.
