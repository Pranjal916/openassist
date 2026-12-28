"""The pypi and npm builds: one template per kind, constant bytes, with the lock beside it as a file of the build context."""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
from dataclasses import replace

import pytest

from core.workload import egress
from core.rooms.domain.image import ImageError, parse_bases
from core.workload.spec import Refused
from core.rooms.domain.tree import tree_sha256
from core.rooms.ports import EngineError
from core.rooms.domain.image import reference, request_id
from tests.rooms.conftest import (BUILD_BASE, INTEGRITY, NPM, NPM_BUILD_BASE, OCI, PYPI, REPO, lock_room_says, npm_lock_room_says,
                                  the_lock, the_npm_lock)
from tests.rooms.fakes import closure_tar

TEMPLATE = REPO / "config" / "plugins" / "pypi.Dockerfile"
NPM_TEMPLATE = REPO / "config" / "plugins" / "npm.Dockerfile"
VECTOR = REPO / "tests" / "fixtures" / "mcp" / "closure-vector"


def test_the_dockerfile_is_the_shipped_template_whatever_was_asked(images, fake_docker):
    images.create(PYPI)
    images.create({"kind": "pypi", "ref": "another-server==3.0.0", "extra": ["pysocks==1.7.1", "extra-lib==0.1"]})

    first, second = fake_docker.builds
    assert first["files"]["Dockerfile"] == second["files"]["Dockerfile"] == TEMPLATE.read_bytes()
    for name in ("workspace-mcp", "another-server", "pysocks", "extra-lib", "certifi"):
        assert name.encode() not in first["files"]["Dockerfile"] + second["files"]["Dockerfile"]


def test_the_lock_is_a_file_of_the_build_context_byte_for_byte(images, fake_docker):
    text = the_lock(["workspace-mcp==2.2.1", "pysocks==1.7.1"], "certifi==2026.1.1")
    fake_docker.run = lock_room_says(text)
    images.create(PYPI)

    (build,) = fake_docker.builds
    assert sorted(build["files"]) == ["Dockerfile", "lock"]
    assert build["files"]["lock"] == text.encode()


def test_the_base_is_a_build_argument_and_the_build_runs_with_no_cache_on_a_context_of_ours(images, fake_docker):
    images.create(PYPI)

    (build,) = fake_docker.builds
    assert build["buildargs"] == {"BASE": BUILD_BASE}
    assert build["custom_context"] is True and build["nocache"] is True and build["pull"] is True
    assert build["rm"] is True and build["forcerm"] is True


def test_the_template_pins_by_hash_builds_no_sdist_writes_no_bytecode_and_sweeps_setuid():
    lines = [line for line in TEMPLATE.read_text().splitlines() if line.strip() and not line.startswith("#")]
    text = "\n".join(lines)

    assert lines[0] == "ARG BASE" and re.findall(r"^FROM (\S+)", text, re.M) == ["${BASE}"], "one stage: a second leaves an image behind"
    install = next(line for line in lines if "pip install" in line)
    for flag in ("--require-hashes", "--only-binary :all:", "--no-compile", "--no-deps", "--no-cache-dir", "--target /mcp", "-r /lock"):
        assert flag in install
    assert "-perm -4000" in text and "-perm -2000" in text and "chmod ug-s" in text
    assert "COPY lock /lock" in text and "--from" not in text
    assert not re.findall(r"\$\{(?!BASE\})", text) and "%s" not in text and "{{" not in text


def test_the_shipped_bases_pin_every_image_by_digest_and_the_lock_room_reaches_registry_hosts():
    bases = parse_bases(json.loads((REPO / "config" / "plugins" / "bases.json").read_text()))

    for ref in (bases.pypi.build, bases.pypi.lock, bases.npm.build, bases.npm.lock):
        assert re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", ref), ref
    assert bases.pypi.build.startswith(f"python:{bases.pypi.python}-")
    assert bases.pypi.hosts == ("files.pythonhosted.org", "pypi.org") and bases.npm.hosts == ("registry.npmjs.org",)
    assert bases.npm.build.startswith("node:") and bases.npm.lock.startswith("node:")
    assert all(egress.problem(host) is None for host in (*bases.pypi.hosts, *bases.npm.hosts))


@pytest.mark.parametrize(("kind", "change"), [
    ("pypi", {"build": "python:3.13-slim"}), ("pypi", {"lock": "ghcr.io/astral-sh/uv:latest"}),
    ("pypi", {"hosts": ["*.pythonhosted.org"]}), ("pypi", {"hosts": []}), ("pypi", {"python": "latest"}), ("pypi", {"unknown": 1}),
    ("npm", {"build": "node:24-slim"}), ("npm", {"lock": "node:24-slim@sha256:abc"}), ("npm", {"build": 3}),
    ("npm", {"hosts": ["*.npmjs.org"]}), ("npm", {"hosts": ["registry.npmjs.org:443"]}), ("npm", {"hosts": []}),
    ("npm", {"hosts": "registry.npmjs.org"}), ("npm", {"unknown": 1}), ("npm", {"python": "3.13"}),
])
def test_a_base_that_is_not_digest_pinned_or_names_a_wildcard_host_is_refused(kind, change):
    raw = json.loads((REPO / "config" / "plugins" / "bases.json").read_text())
    raw[kind].update(change)
    with pytest.raises(ImageError):
        parse_bases(raw)


@pytest.mark.parametrize("change", [
    lambda raw: raw.pop("npm"), lambda raw: raw.pop("pypi"), lambda raw: raw.update(oci={}), lambda raw: raw["npm"].pop("hosts"), lambda raw: raw.update(npm=[]),
    lambda raw: raw.pop("gate"), lambda raw: raw["gate"].update(image="busybox:1.37.0-musl"), lambda raw: raw["gate"].update(image="busybox@sha256:abc"),
    lambda raw: raw["gate"].update(image=3), lambda raw: raw["gate"].update(hosts=["pypi.org"]), lambda raw: raw["gate"].pop("image"), lambda raw: raw.update(gate=[])])
def test_a_bases_file_without_every_kind_or_with_another_or_an_unpinned_gate_is_refused(change):
    raw = json.loads((REPO / "config" / "plugins" / "bases.json").read_text())
    change(raw)
    with pytest.raises(ImageError):
        parse_bases(raw)


def test_the_tree_hash_is_the_closure_vectors_definition():
    expected = (VECTOR / "closure.tree_sha256").read_text().strip()
    with open(VECTOR / "closure.tar", "rb") as handle:
        assert tree_sha256(iter(lambda: handle.read(64), b"")) == expected


def _tar(*members: tuple[str, bytes, int, int, int]) -> list[bytes]:
    """Files as `(name, data, mode, mtime, uid)`, in one archive."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data, mode, mtime, uid in members:
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime, member.uid = len(data), mode, mtime, uid
            tar.addfile(member, io.BytesIO(data))
    return [out.getvalue()]


def test_the_tree_hash_moves_with_content_name_and_the_execute_bit_and_not_with_time_owner_or_other_modes():
    plain = tree_sha256(_tar(("x", b"1", 0o644, 1, 0)))
    assert plain == tree_sha256(_tar(("x", b"1", 0o600, 99, 7)))
    assert plain == tree_sha256(_tar(("x", b"1", 0o666, 5, 1234)))
    assert len({plain, tree_sha256(_tar(("x", b"2", 0o644, 1, 0))), tree_sha256(_tar(("y", b"1", 0o644, 1, 0))),
                tree_sha256(_tar(("x", b"1", 0o755, 1, 0))), tree_sha256(_tar(("x", b"1", 0o744, 1, 0)))}) == 4


def test_the_root_of_the_archive_is_not_part_of_the_hash():
    files = {"a.py": b"1", "b/c.py": b"2"}
    assert tree_sha256([closure_tar(files, "mcp")], root="mcp") == tree_sha256([closure_tar(files, "other")], root="other")


def _odd(kind: bytes) -> list[bytes]:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        member = tarfile.TarInfo("mcp/odd")
        member.type, member.linkname = kind, "/etc/passwd"
        tar.addfile(member)
    return [out.getvalue()]


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE])
def test_a_closure_that_holds_anything_but_files_and_directories_has_no_hash(kind):
    with pytest.raises(Refused) as refused:
        tree_sha256(_odd(kind), root="mcp")
    assert refused.value.code == "closure_not_plain"


def test_the_reply_carries_the_tree_the_lock_and_the_architecture_and_the_image_is_tagged_by_its_tree(images, fake_docker):
    text = the_lock(["workspace-mcp==2.2.1", "pysocks==1.7.1"], "certifi==2026.1.1")
    fake_docker.run = lock_room_says(text)
    made = images.create(PYPI)

    tree = tree_sha256([fake_docker.closure], root="mcp")
    assert (made.kind, made.tree, made.arch) == ("pypi", tree, "arm64")
    assert made.lock == hashlib.sha256(text.encode()).hexdigest() and made.image == f"openassist-image:{tree}"
    assert fake_docker.images.get(made.image).tags == [made.image]
    assert made.id == f"sha256:{2:064x}"


def test_the_closure_is_read_from_a_container_that_is_never_started_and_is_removed(images, fake_docker):
    images.create(PYPI)

    events = fake_docker.events
    export = next(e for e in events if e.startswith("container.get_archive"))
    name = export.split()[1]
    assert f"container.start {name}" not in events and f"container.remove {name}" in events
    order = [next(i for i, e in enumerate(events) if e.startswith(prefix))
             for prefix in ("container.wait", "image.build", "container.get_archive", "image.tag")]
    assert order == sorted(order)


def test_the_same_closure_built_again_on_the_same_base_keeps_the_older_image_under_its_tag(images, fake_docker):
    first, second = images.create(PYPI), images.create(PYPI)

    assert (second.image, second.id, second.tree) == (first.image, first.id, first.tree)
    assert fake_docker.image_removals == [f"sha256:{3:064x}"]
    assert [i.id for i in images.held()] == [first.id]


def test_a_base_that_moved_rebuilds_the_closure_and_the_new_image_takes_the_tag(images, fake_docker):
    first = images.create(PYPI)
    images._bases = replace(images._bases, pypi=replace(images._bases.pypi, build="python:3.13-slim@sha256:" + "f" * 64))
    second = images.create(PYPI)

    assert second.tree == first.tree and second.image == first.image and second.id != first.id
    assert [(i.id, i.key, i.base) for i in images.held()] == [(second.id, first.tree, "python:3.13-slim@sha256:" + "f" * 64)]
    assert fake_docker.image_removals == [first.id]


def test_a_build_the_engine_exports_badly_drops_the_image_it_built(images, fake_docker):
    fake_docker.closure = closure_tar({"big.bin": b"z" * 3000})[:1300]      # cut inside the file's data
    with pytest.raises(EngineError, match="not a tar"):
        images.create(PYPI)
    assert fake_docker.image_removals == [f"sha256:{2:064x}"] and [i.id for i in fake_docker.images.held] == [f"sha256:{1:064x}"]


def test_any_failure_after_the_build_drops_the_image_it_built(images, fake_docker, monkeypatch):
    def boom(_image):
        raise RuntimeError("something nobody planned for")

    monkeypatch.setattr(images, "_tree", boom)
    with pytest.raises(RuntimeError):
        images.create(PYPI)
    assert fake_docker.image_removals == [f"sha256:{2:064x}"]


def test_every_build_is_labelled_with_its_kind_its_lock_and_its_base(images, fake_docker):
    images.create(PYPI)
    (build,) = fake_docker.builds
    assert build["labels"] == {"openassist.image.kind": "pypi", "openassist.image.base": BUILD_BASE,
                               "openassist.image.lock": images.held()[0].lock}


def test_a_build_the_engine_refuses_is_an_engine_error_and_leaves_nothing_tagged(images, fake_docker):
    fake_docker.build_error = "pip could not find a matching hash"
    with pytest.raises(EngineError, match="matching hash"):
        images.create(PYPI)
    assert not [e for e in fake_docker.events if e.startswith("image.tag")]


@pytest.mark.parametrize(("request_", "says"), [(PYPI, lock_room_says), (NPM, npm_lock_room_says)], ids=["pypi", "npm"])
def test_a_closure_that_cannot_be_hashed_drops_the_image_it_built(images, fake_docker, request_, says):
    """`npm ci --no-bin-links` leaves no link; one that appears anyway is a closure the hash does not cover."""
    fake_docker.run = says()
    fake_docker.closure = _odd(tarfile.SYMTYPE)[0]

    with pytest.raises(Refused) as refused:
        images.create(request_)
    assert refused.value.code == "closure_not_plain"
    assert fake_docker.image_removals == [f"sha256:{2:064x}"]
    assert not [e for e in fake_docker.events if e.startswith("image.tag")]


@pytest.mark.parametrize(("request_", "says", "template"), [(PYPI, lock_room_says, TEMPLATE), (NPM, npm_lock_room_says, NPM_TEMPLATE)], ids=["pypi", "npm"])
def test_serve_builds_its_images_from_the_shipped_bases_and_template(broker, fake_docker, journal, request_, says, template):
    from core.rooms.adapters.engine import DockerEngine
    from core.rooms.adapters.serve import bases_from, images_from

    fake_docker.run = says()
    engine = DockerEngine(client=fake_docker, owner="broker-a")
    assert images_from(broker, engine, journal, bases_from()).create(request_).kind == request_["kind"]
    (build,) = fake_docker.builds
    assert build["files"]["Dockerfile"] == template.read_bytes()
    assert build["buildargs"]["BASE"] == getattr(parse_bases(json.loads((REPO / "config" / "plugins" / "bases.json").read_text())), request_["kind"]).build


def test_the_npm_dockerfile_is_the_shipped_template_whatever_was_asked(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    images.create(NPM)
    images.create({"kind": "npm", "ref": "another-server@3.0.0"})

    first, second = fake_docker.builds
    assert first["files"]["Dockerfile"] == second["files"]["Dockerfile"] == NPM_TEMPLATE.read_bytes()
    for name in (b"example", b"server", b"another", b"helper", b"1.2.3"):
        assert name not in first["files"]["Dockerfile"] + second["files"]["Dockerfile"]


def test_the_npm_build_context_is_the_template_a_package_json_of_the_pins_and_the_rebuilt_lock(images, fake_docker):
    text = the_npm_lock(["@example/server@1.2.3"], "@example/helper@0.4.1")
    fake_docker.run = npm_lock_room_says(text)
    made = images.create(NPM)

    (build,) = fake_docker.builds
    assert sorted(build["files"]) == ["Dockerfile", "package-lock.json", "package.json"]
    assert json.loads(build["files"]["package.json"])["dependencies"] == {"@example/server": "1.2.3"}
    packages = json.loads(build["files"]["package-lock.json"])["packages"]
    assert sorted(packages) == ["", "node_modules/@example/helper", "node_modules/@example/server"]
    assert packages["node_modules/@example/server"]["integrity"] == INTEGRITY
    assert made.lock == hashlib.sha256(build["files"]["package-lock.json"]).hexdigest()


def test_the_npm_base_is_a_build_argument_and_the_build_runs_with_no_cache_on_a_context_of_ours(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    images.create(NPM)

    (build,) = fake_docker.builds
    assert build["buildargs"] == {"BASE": NPM_BUILD_BASE}
    assert build["custom_context"] is True and build["nocache"] is True and build["pull"] is True
    assert build["rm"] is True and build["forcerm"] is True
    assert build["labels"] == {"openassist.image.kind": "npm", "openassist.image.base": NPM_BUILD_BASE,
                               "openassist.image.lock": images.held()[0].lock}


def test_the_npm_template_installs_from_the_lock_runs_no_script_makes_no_link_honours_the_proxy_and_sweeps_setuid():
    lines = [line for line in NPM_TEMPLATE.read_text().splitlines() if line.strip() and not line.startswith("#")]
    text = " ".join(line.strip().rstrip("\\") for line in lines)

    assert lines[0] == "ARG BASE" and re.findall(r"^FROM (\S+)", "\n".join(lines), re.M) == ["${BASE}"], "one stage"
    assert "ENV NODE_USE_ENV_PROXY=1" in text, "Node's fetch honours the room's proxy variables only with this"
    assert "WORKDIR /mcp" in text and "COPY package.json package-lock.json ./" in text
    install = next(line for line in text.split("RUN ") if "npm ci" in line)
    for flag in ("--ignore-scripts", "--no-bin-links", "--no-audit", "--no-fund", "--no-update-notifier", "--cache /tmp/npm-cache"):
        assert flag in install, flag
    assert "rm -rf /tmp/npm-cache" in install, "the cache is not left in a layer"
    assert "npm install" not in text and "--force" not in text and "--legacy-peer-deps" not in text
    assert "-perm -4000" in text and "-perm -2000" in text and "chmod ug-s" in text
    assert "--from" not in text and not re.findall(r"\$\{(?!BASE\})", text) and "%s" not in text and "{{" not in text


def test_an_npm_image_is_tagged_by_its_tree_and_its_reply_carries_the_tree_and_the_lock(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    made = images.create(NPM)

    tree = tree_sha256([fake_docker.closure], root="mcp")
    assert (made.kind, made.tree, made.arch) == ("npm", tree, "arm64") and made.image == f"openassist-image:{tree}"
    assert fake_docker.images.get(made.image).tags == [made.image] and made.digest == ""
    events = fake_docker.events
    export = next(e for e in events if e.startswith("container.get_archive"))
    assert f"container.start {export.split()[1]}" not in events, "the closure is read from a container that never ran"


def test_an_npm_closure_is_one_function_of_its_lock_and_its_base(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    first, second = images.create(NPM), images.create(NPM)
    assert (second.image, second.id) == (first.image, first.id) and [i.id for i in images.held()] == [first.id]

    images._bases = replace(images._bases, npm=replace(images._bases.npm, build="node:24-slim@sha256:" + "f" * 64))
    third = images.create(NPM)
    assert third.image == first.image and third.id != first.id and fake_docker.image_removals[-1] == first.id


def test_an_npm_lock_that_refuses_builds_nothing(images, fake_docker):
    evil = the_npm_lock(["@example/server@1.2.3"]).replace("https://registry.npmjs.org/", "https://evil.example/")
    fake_docker.run = npm_lock_room_says(evil)
    with pytest.raises(Refused) as refused:
        images.create(NPM)
    assert refused.value.code == "lock_off_registry" and fake_docker.builds == []


def test_a_build_writes_its_request_and_key_to_the_journal_and_a_remove_drops_the_row(images, journal):
    """The broker's own word for which image a pypi request became: the install room of a checked entry runs it."""
    made = images.create(PYPI)
    asked = request_id(PYPI["ref"], PYPI["extra"])
    assert journal.built_key(asked) == made.tree
    images.create({**PYPI, "extra": ["pysocks==1.7.1", "extra-lib==0.1"]})
    assert journal.built_key(asked) == made.tree, "another request does not move this one's row"
    images.remove(made.tree)
    assert journal.built_key(asked) is None


def test_a_pull_writes_no_row_since_its_key_is_its_digest(images, journal, fake_docker):
    made = images.create(OCI)
    assert made.image == reference(OCI["digest"].removeprefix("sha256:")) and journal.built_key(request_id(OCI["ref"], ())) is None
