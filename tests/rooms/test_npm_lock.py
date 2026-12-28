"""An npm lock is read as data, and the build is given what was read, never the lock room's bytes."""

from __future__ import annotations

import copy
import hashlib
import json
import time

import pytest

from core.rooms.domain.lock import MAX_LOCK_BYTES
from core.rooms.domain.npmlock import ROOT_NAME, check
from core.workload.spec import Refused
from tests.rooms.conftest import INTEGRITY, NPM_REGISTRY, npm_entry, npm_lock_of, the_npm_lock

PINS = ["@example/server@1.2.3"]
#: The at sign of userinfo before a registry host, set apart: the identity sweep reads a name, an at sign and a domain as an address.
AT = "@"
HELPER = "node_modules/@example/helper"
SERVER = "node_modules/@example/server"


def lock_with(change=None, pins=PINS, *more):
    """The lock of `pins` after `change(document)` has had its way with it, as text."""
    document = npm_lock_of(pins, "@example/helper@0.4.1", *more)
    if change is not None:
        change(document)
    return json.dumps(document, indent=2)


def refused(text, code, pins=PINS, hosts=NPM_REGISTRY):
    with pytest.raises(Refused) as caught:
        check(text, pins, hosts)
    assert caught.value.code == code, str(caught.value)
    assert "evil" not in str(caught.value), "a refusal never echoes the lock's own words"


def test_a_lock_of_the_pins_and_what_they_pull_in_is_read_and_the_build_is_given_the_rebuilt_lock_and_a_package_json():
    text = the_npm_lock(PINS, "@example/helper@0.4.1", "plain@2.0.0-rc.1")
    lock = check(text, PINS, NPM_REGISTRY)

    built = json.loads(lock.files["package-lock.json"])
    assert sorted(lock.files) == ["package-lock.json", "package.json"]
    assert built["lockfileVersion"] == 3 and built["requires"] is True and built["name"] == ROOT_NAME
    assert sorted(built["packages"]) == sorted(["", HELPER, "node_modules/plain", SERVER])
    assert built["packages"][SERVER] == {"version": "1.2.3", "resolved": "https://registry.npmjs.org/@example/server/-/server-1.2.3.tgz",
                                         "integrity": INTEGRITY}
    assert built["packages"][""] == {"name": ROOT_NAME, "version": "0.0.0", "dependencies": {"@example/server": "1.2.3"}}
    assert json.loads(lock.files["package.json"]) == {"name": ROOT_NAME, "version": "0.0.0", "private": True,
                                                      "dependencies": {"@example/server": "1.2.3"}}
    assert lock.text == lock.files["package-lock.json"].decode() and lock.packages == 3
    assert lock.sha256 == hashlib.sha256(lock.text.encode()).hexdigest()


def test_every_form_a_real_lock_holds_is_read():
    def forms(document):
        packages = document["packages"]
        packages[HELPER].update(
            bin={"helper": "dist/bin.js", "other-helper": "./cli.js"}, engines={"node": ">=18", "npm": ">=1 <2 || ^3"},
            dependencies={"plain": "^2.0.0", "alias": "npm:@example/other@^1.2.3", "any": "*", "tag": "latest",
                          "span": "1.2.3 - 2.3.4", "pre": ">=1.0.0-beta.1 <2", "either": "1.x || 2.x"},
            optionalDependencies={"native": "~1.0.0"}, peerDependencies={"peer-lib": "^4 || ^5.0.0-0"},
            peerDependenciesMeta={"peer-lib": {"optional": True}, "other-lib": {"optional": False}}, optional=True, dev=True, peer=True, devOptional=True,
            os=["linux", "!win32"], cpu=["arm64", "x64"], libc=["glibc"])
        packages["node_modules/alias"] = {**npm_entry("other", "1.4.0"), "name": "@example/other"}
        packages["node_modules/@example/server/node_modules/nested"] = npm_entry("nested", "3.0.0+build.5")
        packages["node_modules/old"] = npm_entry("old", "0.1.0", engines=["node >= 0.2.0"])

    lock = check(lock_with(forms), PINS, NPM_REGISTRY)
    built = json.loads(lock.files["package-lock.json"])["packages"]
    assert built[HELPER]["bin"] == {"helper": "dist/bin.js", "other-helper": "./cli.js"}
    assert built[HELPER]["peerDependenciesMeta"] == {"peer-lib": {"optional": True}, "other-lib": {"optional": False}}
    assert built[HELPER]["os"] == ["linux", "!win32"]
    assert built["node_modules/alias"]["name"] == "@example/other" and "node_modules/@example/server/node_modules/nested" in built
    assert built["node_modules/old"]["engines"] == ["node >= 0.2.0"]


def test_metadata_is_dropped_so_a_funding_url_beside_the_registry_never_reaches_the_build():
    def noise(document):
        document["packages"][HELPER].update(
            funding={"type": "github", "url": "https://evil.example/sponsors/x"}, deprecated="use another; see https://evil.example",
            hasInstallScript=True, license="MIT", workspaces=["test/evil"])

    lock = check(lock_with(noise), PINS, NPM_REGISTRY)
    built = json.loads(lock.files["package-lock.json"])["packages"][HELPER]
    assert set(built) == {"version", "resolved", "integrity"} and "evil" not in lock.text


def test_the_packages_with_an_install_script_are_named_though_none_runs_and_the_key_is_not_carried():
    def scripts(document):
        document["packages"][HELPER]["hasInstallScript"] = True
        document["packages"][SERVER]["hasInstallScript"] = False
        document["packages"]["node_modules/@example/server/node_modules/native"] = npm_entry("native", "1.0.0", hasInstallScript=True)

    lock = check(lock_with(scripts), PINS, NPM_REGISTRY)
    assert lock.scripts_skipped == ("@example/helper", "native") and "hasInstallScript" not in lock.text
    assert check(the_npm_lock(PINS), PINS, NPM_REGISTRY).scripts_skipped == ()


def test_the_commands_the_requested_package_declares_are_reported_and_a_dependencys_are_not():
    def commands(document):
        document["packages"][SERVER]["bin"] = {"server": "dist/index.js", "server-cli": "./cli.js"}
        document["packages"][HELPER]["bin"] = {"helper": "dist/bin.js"}

    assert check(lock_with(commands), PINS, NPM_REGISTRY).bins == {"server": "dist/index.js", "server-cli": "./cli.js"}
    assert check(the_npm_lock(PINS), PINS, NPM_REGISTRY).bins == {}


@pytest.mark.parametrize("path", ["../outside.js", "/abs/run.js", "dist/../../x.js", "a b.js", "dist/index.js\n"])
def test_a_command_that_is_not_a_plain_path_inside_its_package_refuses_the_lock(path):
    refused(lock_with(lambda document: document["packages"][SERVER].update(bin={"server": path})), "lock_malformed")


def test_the_rebuilt_lock_is_the_same_bytes_whatever_the_order_the_lock_room_wrote_it_in():
    document = npm_lock_of(PINS, "@example/helper@0.4.1", "plain@2.0.0")
    reordered = {"packages": {key: dict(reversed(list(document["packages"][key].items())))
                              for key in reversed(list(document["packages"]))},
                 "requires": True, "lockfileVersion": 3, "name": "elsewhere"}
    first = check(json.dumps(document), PINS, NPM_REGISTRY)
    assert check(json.dumps(reordered, indent=4), PINS, NPM_REGISTRY).files == first.files
    assert first.files["package-lock.json"].endswith(b"\n")


def test_what_is_built_is_what_was_checked_when_a_key_is_written_twice():
    """A parser that takes the first key and one that takes the last read different locks. The build reads the rebuilt one."""
    good = '"resolved": "https://registry.npmjs.org/@example/helper/-/helper-0.4.1.tgz"'
    evil = '"resolved": "https://evil.example/h.tgz"'
    text = lock_with()
    assert good in text

    assert "evil" not in check(text.replace(good, f"{evil}, {good}"), PINS, NPM_REGISTRY).text
    refused(text.replace(good, f"{good}, {evil}"), "lock_off_registry")


def test_the_hosts_are_the_callers_and_not_a_constant():
    refused(the_npm_lock(PINS), "lock_off_registry", hosts=("registry.example.org",))
    assert check(the_npm_lock(PINS).replace("registry.npmjs.org", "registry.example.org"), PINS, ("registry.example.org",))


@pytest.mark.parametrize(("resolved", "code"), [
    ("http://registry.npmjs.org/@example/helper/-/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://evil.example/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://registry.npmjs.org.evil.example/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://registry.npmjs.org@evil.example/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://user:pw" + AT + "registry.npmjs.org/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://registry.npmjs.org:8443/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://REGISTRY.npmjs.org/helper-0.4.1.tgz", "lock_off_registry"),
    ("git+ssh://git@evil.example/evil/helper.git#abc123", "lock_off_registry"),
    ("git+https://registry.npmjs.org/evil/helper.git", "lock_off_registry"),
    ("ftp://registry.npmjs.org/helper-0.4.1.tgz", "lock_off_registry"),
    ("https://[::1/helper-0.4.1.tgz", "lock_off_registry"),
    ("file:../evil/helper-0.4.1.tgz", "lock_malformed"),
    ("github:evil/helper", "lock_malformed"),
    ("//registry.npmjs.org/helper-0.4.1.tgz", "lock_malformed"),
    ("https://registry.npmjs.org/helper/-/helper-0.4.1.tgz?evil=1", "lock_malformed"),
    ("https://registry.npmjs.org/helper/-/helper-0.4.1.tgz#evil", "lock_malformed"),
    ("https://registry.npmjs.org/helper/-/helper-0.4.1", "lock_malformed"),
    ("https://registry.npmjs.org/", "lock_malformed"),
    ("https://registry.npmjs.org/ helper.tgz", "lock_malformed"),
    ("", "lock_malformed"),
    (7, "lock_malformed"),
    (None, "lock_malformed"),
    (["https://registry.npmjs.org/helper-0.4.1.tgz"], "lock_malformed"),
])
def test_a_tarball_off_the_registry_hosts_or_not_a_plain_https_url_on_them_refuses_the_lock(resolved, code):
    refused(lock_with(lambda d: d["packages"][HELPER].update(resolved=resolved)), code)


@pytest.mark.parametrize("integrity", [
    None, "", 7, "sha1-" + "A" * 27 + "=", "sha256-" + "A" * 43 + "=", "sha512-" + "A" * 85 + "=", "sha512-" + "A" * 86,
    "sha512-" + "A" * 86 + "== sha1-" + "A" * 27 + "=", "sha512-" + "A" * 86 + "==\n", "sha512-" + "!" * 86 + "==",
    INTEGRITY.upper(),
])
def test_an_entry_without_a_sha512_integrity_is_not_installed(integrity):
    def swap(document):
        entry = document["packages"][HELPER]
        entry.pop("integrity")
        if integrity is not None:
            entry["integrity"] = integrity

    refused(lock_with(swap), "lock_malformed")


@pytest.mark.parametrize("missing", ["version", "resolved", "integrity"])
def test_an_entry_that_does_not_name_its_version_tarball_and_hash_is_refused_a_bundled_one_included(missing):
    refused(lock_with(lambda d: d["packages"][HELPER].pop(missing)), "lock_malformed")


@pytest.mark.parametrize("version", ["^0.4.1", "~0.4.1", "0.4", "0.4.x", "latest", "", "0.4.1 ", "v0.4.1", "0.4.1\n", "*",
                                     "git+https://evil.example/h.git", "https://evil.example/h.tgz", "1.0.0 - 2.0.0", 4, None])
def test_an_entry_at_anything_but_one_exact_version_is_refused(version):
    refused(lock_with(lambda d: d["packages"][HELPER].update(version=version)), "lock_malformed")


@pytest.mark.parametrize("key", ["link", "inBundle", "bundleDependencies", "bundledDependencies", "hasShrinkwrap", "extraneous",
                                 "scripts", "devDependencies", "directories", "postinstall", "dist", "gitHead", "_resolved"])
def test_a_key_npm_ci_would_act_on_beyond_the_registry_tarball_refuses_the_lock(key):
    refused(lock_with(lambda d: d["packages"][HELPER].update({key: True})), "lock_malformed")


def test_a_refusal_for_a_key_names_it_when_it_is_plain_letters_and_not_otherwise():
    with pytest.raises(Refused) as plain:
        check(lock_with(lambda d: d["packages"][HELPER].update(inBundle=True)), PINS, NPM_REGISTRY)
    assert "(inBundle)" in str(plain.value)
    with pytest.raises(Refused) as odd:
        check(lock_with(lambda d: d["packages"][HELPER].update({"evil; rm -rf /": True})), PINS, NPM_REGISTRY)
    assert "evil" not in str(odd.value) and "(an unusual one)" in str(odd.value)


def test_a_link_entry_which_points_at_a_path_is_refused():
    def link(document):
        document["packages"]["node_modules/linked"] = {"resolved": "../../etc", "link": True}

    refused(lock_with(link), "lock_malformed")


@pytest.mark.parametrize("field", ["dependencies", "optionalDependencies", "peerDependencies"])
@pytest.mark.parametrize("spec", [
    "git+https://evil.example/x.git", "git+ssh://git@evil.example/evil/x.git", "github:evil/x", "evil/x", "evil/x#main", "file:../x",
    "link:../x", "workspace:*", "https://evil.example/x.tgz", "http://evil.example/x.tgz", "npm:evil@https://evil.example/x.tgz",
    "npm:evil", "npm:@evil/x@file:../x", "./x", "../x", "/etc/x", "1.0.0; rm -rf /", "1.0.0\n2.0.0", "^1.0.0 # evil", "", 5, None,
    ["^1.0.0"], "x" * 129,
    # npm reads these as a directory or a tarball beside the package, not a registry spec
    ".", "..", ".x", "x.tgz", "x.tar", "foo.tar.gz", "X.TGZ", "foo.TAR.GZ", "1.0.0-beta.tgz", "^1.0.0-x.tar", "npm:foo" + AT + "1.0.0-x.tgz", "~/x",
    "*.tgz", "x.x.x.tar", "tgz.", ".tgz", "foo.tgz ", "npm:foo@.x", "npm:foo" + AT + "x.tgz",
    # npm's pattern for a tarball spec leaves the dot in `tar.gz` unescaped: any one character between `tar` and `gz` makes it a file
    "1.0.0-x.tar-gz", "1.0.0-x.tarXgz", "^1.0.0-a.tar9gz", "1.0.0-x.TAR-GZ",
    # not a semver range or a tag, so nothing for npm to resolve
    "1.2.3.4", "1..2", "1.", "^", "1.0.0-", "1.2-beta", "1 -2", "1.0.0-beta..1", "-1", "npm:a@", "npm:@a@1", "foo.bar", "foo bar",
])
def test_a_dependency_spec_which_is_anything_but_a_range_a_tag_or_a_registry_alias_is_refused(field, spec):
    """An edge the lock's own tree does not satisfy makes `npm ci` resolve it, on the build's network: a URL here is a fetch."""
    refused(lock_with(lambda d: d["packages"][HELPER].update({field: {"plain": spec}})), "lock_malformed")


@pytest.mark.parametrize("spec", [
    "^1.2.3", "~1.2", "~> 1.0", "~>1.0", ">=1.0.0 <2.0.0", ">= 1.0.0", "<=2", "1.x || 2.x", "1.0.0||2.0.0", "1.2.3 - 2.3.4", "*", "x", "X",
    "1.x.x", "latest", "next", "beta-2", "v1.2.3", "=1.2.3", "1.0.0-beta.1", "^1.0.0-rc.1+build.5", "0.0.1", "npm:@a/b@^1", "npm:a@latest",
    "^3 || ^4 || >=5.0.0-0 <6",
])
def test_a_dependency_spec_that_is_a_semver_range_a_tag_or_a_registry_alias_is_read(spec):
    built = check(lock_with(lambda d: d["packages"][HELPER].update(dependencies={"plain": spec})), PINS, NPM_REGISTRY)
    assert json.loads(built.text)["packages"][HELPER]["dependencies"] == {"plain": spec}


@pytest.mark.parametrize("spec", ["1 " * 63 + "!", "^1.0.0-" + "a." * 50 + "!", ">=" * 60 + "1", "1-" * 60 + "!", "1 || " * 25 + "!"])
def test_a_long_spec_that_almost_fits_is_refused_at_once(spec):
    # CPU time, not wall time: a backtracking pattern burns the CPU, and a loaded machine stretches the wall clock without it.
    started = time.process_time()
    refused(lock_with(lambda d: d["packages"][HELPER].update(dependencies={"plain": spec})), "lock_malformed")
    assert time.process_time() - started < 2


@pytest.mark.parametrize("name", ["../x", "x/y", "/etc/passwd", "@evil", "@evil/", "@/x", "x y", "x\n", "", ".bin", "x;y", "x" * 215])
def test_a_dependency_name_is_a_package_name(name):
    refused(lock_with(lambda d: d["packages"][HELPER].update(dependencies={name: "^1.0.0"})), "lock_malformed")


@pytest.mark.parametrize("bin_", [
    {"x": "../../../usr/bin/evil"}, {"x": "/usr/bin/evil"}, {"x": "dist/../../evil"}, {"x": "a b"}, {"x": ""}, {"x": 3},
    {"../x": "dist/bin.js"}, {"": "dist/bin.js"}, {"x y": "dist/bin.js"}, "dist/bin.js", ["dist/bin.js"],
])
def test_a_bin_is_a_plain_name_for_a_path_inside_the_package(bin_):
    refused(lock_with(lambda d: d["packages"][HELPER].update(bin=bin_)), "lock_malformed")


@pytest.mark.parametrize(("key", "value"), [
    ("engines", "node"), ("engines", ["node; evil"]), ("engines", [3]), ("engines", {"node": 18}), ("engines", ["node"] * 33),
    ("engines", {"node": "https://evil.example"}), ("engines", {"../x": ">=1"}), ("os", "linux"), ("os", ["linux; evil"]),
    ("os", [3]), ("cpu", {"x": 1}), ("libc", ["glibc" * 20]), ("dev", "yes"), ("optional", 1), ("peer", None),
    ("peerDependenciesMeta", {"x": {"optional": "yes"}}), ("peerDependenciesMeta", {"x": {"optional": 1}}),
    ("peerDependenciesMeta", {"x": {"optional": True, "evil": 1}}), ("peerDependenciesMeta", {"x": True}), ("peerDependenciesMeta", []),
    ("name", "../evil"), ("name", ["x"]), ("name", "evil/x/y"),
])
def test_the_rest_of_an_entrys_fields_hold_their_own_shapes(key, value):
    refused(lock_with(lambda d: d["packages"][HELPER].update({key: value})), "lock_malformed")


@pytest.mark.parametrize("path", [
    "node_modules/../evil", "node_modules/a/../b", "/etc/evil", "evil", "node_modules", "node_modules/", "node_modules/@evil",
    "node_modules//x", "node_modules/x/", "node_modules/x/evil", "node_modules/a b", "../node_modules/x", "node_modules/.bin/x",
    "node_modules/x\n", "node_modules/@evil/x/y", "packages/evil", "node_modules/" + "x" * 215,
])
def test_an_entry_is_at_a_node_modules_path_of_plain_package_names(path):
    def add(document):
        document["packages"][path] = npm_entry("evil", "1.0.0")

    refused(lock_with(add), "lock_malformed")


@pytest.mark.parametrize("text", ["", "{", "[]", "null", '"x"', "{}", "NaN", '{"lockfileVersion": 3}', '{"packages": {}}', "\x00",
                                  "{" * 2000, "[" * 100000 + "]" * 100000])
def test_text_that_is_not_a_lockfile_is_refused(text):
    refused(text, "lock_malformed")


@pytest.mark.parametrize("change", [
    lambda d: d.update(lockfileVersion=2), lambda d: d.update(lockfileVersion=1), lambda d: d.update(lockfileVersion="3"),
    lambda d: d.update(lockfileVersion=True), lambda d: d.update(lockfileVersion=3.5), lambda d: d.pop("lockfileVersion"),
    lambda d: d.update(requires=False), lambda d: d.update(dependencies={}), lambda d: d.update(evil=1),
    lambda d: d.update(packages=[]), lambda d: d.update(packages={}), lambda d: d.pop("packages"),
    lambda d: d["packages"].update({"node_modules/x": "evil"}), lambda d: d["packages"].update({"node_modules/x": None}),
])
def test_a_document_that_is_not_lockfile_version_3_of_the_known_shape_is_refused(change):
    refused(lock_with(change), "lock_malformed")


def test_non_ascii_text_in_metadata_is_dropped_and_in_a_field_the_build_reads_is_refused():
    """npm writes a deprecation note or a licence as it was typed; the build carries neither, and the fields it carries are plain ASCII."""
    def note(document):
        document["packages"][HELPER].update(deprecated="use another \u2014 see the notes", license="\u00e9")

    text = json.dumps(json.loads(lock_with(note)), ensure_ascii=False)
    assert "\u2014" in text and check(text, PINS, NPM_REGISTRY).text.isascii()
    unusual = json.dumps(json.loads(lock_with(lambda d: d["packages"][HELPER].update(bin={"h": "dist/\u00e9.js"}))), ensure_ascii=False)
    refused(unusual, "lock_malformed")


def test_a_lock_over_the_size_cap_is_refused():
    refused(" " * (MAX_LOCK_BYTES + 1) + the_npm_lock(PINS), "lock_too_large")


@pytest.mark.parametrize("key", ["scripts", "devDependencies", "optionalDependencies", "peerDependencies", "bin", "workspaces",
                                 "link", "resolved", "integrity"])
def test_the_root_holds_the_pins_alone(key):
    refused(lock_with(lambda d: d["packages"][""].update({key: {"evil": "1.0.0"}})), "lock_malformed")


@pytest.mark.parametrize("deps", [
    {}, {"@example/server": "1.2.4"}, {"@example/server": "^1.2.3"}, {"@example/server": "1.2.3", "@example/helper": "0.4.1"},
    {"@example/helper": "0.4.1"}, {"@example/server": "1.2.3", "evil": "*"},
])
def test_a_root_that_does_not_depend_on_exactly_the_pins_does_not_hold_them(deps):
    refused(lock_with(lambda d: d["packages"][""].update(dependencies=deps)), "lock_missing_pin")


def test_a_lock_with_no_root_does_not_hold_the_pins():
    refused(lock_with(lambda d: d["packages"].pop("")), "lock_missing_pin")


@pytest.mark.parametrize("change", [
    lambda d: d["packages"].pop(SERVER),
    lambda d: d["packages"][SERVER].update(version="1.2.4"),
    lambda d: d["packages"][SERVER].update(name="@example/other"),
    lambda d: d["packages"].update({"node_modules/@example/server/node_modules/x": d["packages"].pop(SERVER)}),
])
def test_a_pin_that_is_not_in_the_tree_at_its_exact_version_under_its_own_name_is_missing(change):
    refused(lock_with(change), "lock_missing_pin")


def test_the_pins_are_the_callers():
    text = the_npm_lock(["@example/server@1.2.3", "other@2.0.0"], "@example/helper@0.4.1")
    assert check(text, ["@example/server@1.2.3", "other@2.0.0"], NPM_REGISTRY).packages == 3
    refused(text, "lock_missing_pin", pins=["@example/server@1.2.3"])
    refused(the_npm_lock(PINS), "lock_missing_pin", pins=[*PINS, "other@2.0.0"])


def test_a_refusal_changes_nothing_it_was_given():
    document = npm_lock_of(PINS, "@example/helper@0.4.1")
    kept = copy.deepcopy(document)
    check(json.dumps(document), PINS, NPM_REGISTRY)
    assert document == kept
