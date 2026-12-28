#!/bin/sh
# Rebuilds the four archives `tests/plugins/test_package_sources.py` unpacks, each written by the tool it stands for.
# Every input is pinned, so a rebuild carries nothing of the machine or the day it ran on: the files' times are
# 2026-01-01 00:00 UTC, owners are uid/gid 0, no extended attributes or macOS metadata are stored, and the git archives
# come from a throwaway repository whose one commit (fixed identity at a reserved domain, fixed date) is the commit id
# in their pax header. Run from anywhere: sh tests/plugins/archives/make.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/archives.XXXXXX")
trap 'rm -rf "$work"' EXIT
export TZ=UTC LC_ALL=C COPYFILE_DISABLE=1

src="$work/widgets"
mkdir -p "$src/io.openassist" "$src/skills/triage"
printf '%s' '{"name": "widgets", "version": "1.2.0"}' > "$src/plugin.json"
printf '%s' '{"mcpServers": {"worker": {"command": "worker-mcp", "args": ["--stdio"]}}}' > "$src/mcp.json"
printf '%s' '{"version": 1, "servers": {"worker": {"image": {"kind": "npm", "ref": "worker-mcp@1.2.3"}}}}' > "$src/io.openassist/permissions.json"
printf -- '---\nname: triage\n---\n' > "$src/skills/triage/SKILL.md"
find "$src" -exec touch -t 202601010000 {} +

# git archive, plain and with a prefix: a global pax header carries the commit id.
git init -q --template= "$work/repo"
cp -R "$src/." "$work/repo/"
(
  cd "$work/repo"
  export GIT_AUTHOR_NAME=widgets GIT_AUTHOR_EMAIL=widgets@example.invalid GIT_COMMITTER_NAME=widgets \
    GIT_COMMITTER_EMAIL=widgets@example.invalid GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z
  git add -A
  git -c commit.gpgsign=false commit -q -m widgets
  git -c tar.umask=0002 archive --format=tar.gz HEAD > "$here/git-archive.tgz"
  git -c tar.umask=0002 archive --format=tar.gz --prefix=widgets-1.2.0/ HEAD > "$here/git-archive-prefixed.tgz"
)

# tar czf - -C dir . (bsdtar): every name starts with ./ ; gzip -n, since bsdtar's own -z stamps the time of the run.
bsdtar --no-xattrs --no-mac-metadata --uid 0 --gid 0 --uname root --gname wheel -cf - -C "$src" . | gzip -n -9 > "$here/bsdtar-dot.tgz"

# npm pack: a package/ prefix and a package.json beside the plugin's files.
pkg="$work/pkg"
cp -R "$src" "$pkg"
printf '%s' '{"name": "widgets", "version": "1.2.0", "files": ["plugin.json", "mcp.json", "io.openassist", "skills"]}' > "$pkg/package.json"
(cd "$pkg" && npm pack --silent --pack-destination "$work" >/dev/null)
mv "$work/widgets-1.2.0.tgz" "$here/npm-pack.tgz"
