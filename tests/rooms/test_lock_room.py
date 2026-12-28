"""The lock room: a pypi or npm image's closure is written by a room that reaches the registry's hosts and nothing else, and its lock is read as data."""

from __future__ import annotations


import pytest

from core.rooms.app.images import LOCK_SCRIPT, NPM_LOCK_SCRIPT
from core.rooms.domain.lock import check
from core.workload.spec import Refused
from core.rooms.ports import EngineError
from tests.rooms.conftest import (HASH, LOCK_BASE, NPM, NPM_LOCK_BASE, NPM_REGISTRY, PYPI, REGISTRY, acl_of, lock_room_says,
                                  npm_lock_room_says, the_lock, the_npm_lock)

PINS = ["workspace-mcp==2.2.1", "pysocks==1.7.1"]
FILES = "https://files.pythonhosted.org/packages/ab/cd/pkg-1.0-py3-none-any.whl"


def _lock_rooms(fake_docker, base=LOCK_BASE):
    return [b for b in fake_docker.created if b.kwargs["image"] == base]


KINDS = pytest.mark.parametrize(("request_", "base", "says"), [(PYPI, LOCK_BASE, lock_room_says), (NPM, NPM_LOCK_BASE, npm_lock_room_says)], ids=["pypi", "npm"])


def test_the_lock_room_reaches_the_registry_hosts_alone_under_every_room_wall(images, fake_docker):
    images.create(PYPI)

    (box,) = _lock_rooms(fake_docker)
    assert acl_of(fake_docker) == list(REGISTRY)
    assert box.kwargs["mounts"] == []
    assert box.kwargs["user"] == "65520:65520" and box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["read_only"] is True
    assert box.kwargs["network"].startswith("oa-room-") and "network_mode" not in box.kwargs
    assert box.kwargs["environment"]["HTTPS_PROXY"].endswith("-proxy:4750")
    assert box.kwargs["environment"]["OA_PYTHON"] == "3.13"


@KINDS
def test_the_lock_rooms_image_is_pulled_by_its_digest_before_the_room_is_made(images, fake_docker, request_, base, says):
    fake_docker.run = says()
    images.create(request_)

    events = fake_docker.events
    assert fake_docker.pulled == [base]
    assert events.index(f"image.pull {base}") < next(i for i, e in enumerate(events) if e.startswith("container.create"))


def test_the_script_is_constant_and_the_pins_ride_as_arguments(images, fake_docker):
    images.create(PYPI)
    images.create({"kind": "pypi", "ref": "other-package==9.9.9"})

    first, second = _lock_rooms(fake_docker)
    assert first.kwargs["command"][:4] == second.kwargs["command"][:4]
    assert first.kwargs["command"][4:] == PINS and second.kwargs["command"][4:] == ["other-package==9.9.9"]
    script = first.kwargs["command"][2]
    assert "workspace-mcp" not in script and "--index-url" not in script and "$@" in script


def test_the_room_is_audited_and_removed_whatever_it_answered(images, fake_docker, journal):
    for run in (lock_room_says(), lock_room_says("", code=1, err="x"),
                lock_room_says(f"evil @ https://evil.example/e.whl {HASH}\n")):
        fake_docker.run = run
        try:
            images.create(PYPI)
        except (EngineError, Refused):
            pass

    assert journal.live() == []
    assert [n for n in fake_docker.nets if n != "bridge"] == []
    rows = [journal.get(f"{n:016x}") for n in range(1, 4)]
    assert all(r and r.hosts == REGISTRY and r.stopped is not None and r.plugin == "" for r in rows)


def test_the_script_runs_uv_without_building_anything_or_reading_a_stray_config():
    for flag in ("--no-build", "--no-config", "--generate-hashes", "--universal", "--no-annotate"):
        assert flag in LOCK_SCRIPT, flag
    assert "$@" in LOCK_SCRIPT and "$OA_PYTHON" in LOCK_SCRIPT


@KINDS
def test_a_lock_room_that_never_finishes_is_an_engine_error_and_is_removed(images, fake_docker, request_, base, says):
    fake_docker.run = None
    with pytest.raises(EngineError, match="did not finish"):
        images.create(request_)
    assert _lock_rooms(fake_docker, base)[0].name not in fake_docker.live and fake_docker.builds == []


@pytest.mark.parametrize(("request_", "says", "err", "match"), [
    (PYPI, lock_room_says, "warning: x\nNo solution found when resolving dependencies\n", r"exited 1.*No solution found"),
    (NPM, npm_lock_room_says, "npm warn x\nnpm error code ETARGET\nnpm error notarget No matching version\n", r"exited 1.*notarget No matching version")],
    ids=["pypi", "npm"])
def test_a_lock_room_that_fails_says_its_exit_code_and_last_stderr_line(images, fake_docker, request_, says, err, match):
    fake_docker.run = says("", code=1, err=err)
    with pytest.raises(EngineError, match=match):
        images.create(request_)
    assert fake_docker.builds == []


@pytest.mark.parametrize(("request_", "says", "text"), [(PYPI, lock_room_says, "# " + "x" * 600_000), (NPM, npm_lock_room_says, '{"packages": {"": {}}}' + " " * 600_000)],
                         ids=["pypi", "npm"])
def test_a_lock_larger_than_the_cap_refuses(images, fake_docker, request_, says, text):
    fake_docker.run = says(text)
    with pytest.raises(Refused) as refused:
        images.create(request_)
    assert refused.value.code == "lock_too_large" and fake_docker.builds == []


OFF = {
    "an entry on another host": f"evil @ https://evil.example/evil-1.0-py3-none-any.whl \\\n    {HASH}\n",
    "a host that only starts like the registry": f"evil @ https://files.pythonhosted.org.evil.example/e.whl {HASH}\n",
    "a host with the registry as userinfo": f"evil @ https://files.pythonhosted.org@evil.example/e.whl {HASH}\n",
    "a registry host on a port": f"evil @ https://files.pythonhosted.org:8443/e.whl {HASH}\n",
    "a registry host over http": f"evil @ http://files.pythonhosted.org/e.whl {HASH}\n",
    "an address that does not parse as a url": f"evil @ https://[::1/e.whl {HASH}\n",
    "a vcs url": "evil @ git+https://github.com/example/evil.git\n",
    "a file url": f"evil @ file:///etc/passwd {HASH}\n",
    "an index url": "--index-url https://evil.example/simple\n",
    "an extra index url": "--extra-index-url https://evil.example/simple\n",
    "a find-links url": "-f http://evil.example/wheels\n",
}


@pytest.mark.parametrize("extra", OFF.values(), ids=OFF.keys())
def test_a_lock_entry_off_the_registry_host_refuses_and_nothing_is_built(images, fake_docker, extra):
    fake_docker.run = lock_room_says(the_lock(PINS) + extra)
    with pytest.raises(Refused) as refused:
        images.create(PYPI)
    assert refused.value.code == "lock_off_registry"
    assert fake_docker.builds == []


MALFORMED = {
    "an editable path": "-e ./local\n",
    "a local wheel": f"./evil-1.0-py3-none-any.whl {HASH}\n",
    "an entry with no hash": "certifi==2026.1.1\n",
    "an entry with a range": f"certifi>=2026 {HASH}\n",
    "an option": "--no-binary :all:\n",
    "a requirements include": "-r other.txt\n",
    "a comment inside an entry": f"certifi==2026.1.1 # x {HASH}\n",
    "control bytes": f"certifi==2026.1.1 {HASH}\x00\n",
    "a comment that ends in a backslash": "# a note \\\n--no-binary :all:\n",
    "an option after a marker": f"six==1.16.0 ; python_version >= '3' --no-binary=six {HASH}\n",
    "an option as a marker word": f"six==1.16.0 ; python_version >= '3' and -x {HASH}\n",
    "a direct url to an sdist": f"evil @ https://files.pythonhosted.org/packages/ab/cd/evil-1.0.tar.gz {HASH}\n",
    "a direct url with a query": f"evil @ https://files.pythonhosted.org/e-1.0-py3-none-any.whl?x=1 {HASH}\n",
    "a backslash in the middle of a line": f"evil @ https://files.pythonhosted.org\\@evil.example/e.whl {HASH}\n",
    "a backslash in a marker": f"six==1.16.0 ; python_version >= '3\\' {HASH}\n",
    "a continuation with nothing after it": "six==1.16.0 \\\n",
    "an environment variable": f"six==${{VERSION}} {HASH}\n",
}


@pytest.mark.parametrize("extra", MALFORMED.values(), ids=MALFORMED.keys())
def test_a_lock_that_is_not_pinned_hashed_requirements_alone_refuses(images, fake_docker, extra):
    fake_docker.run = lock_room_says(the_lock(PINS) + extra)
    with pytest.raises(Refused) as refused:
        images.create(PYPI)
    assert refused.value.code == "lock_malformed" and fake_docker.builds == []


@pytest.mark.parametrize("text", [the_lock(["workspace-mcp==2.2.0", "pysocks==1.7.1"]), the_lock(["workspace-mcp==2.2.1"]), ""])
def test_a_lock_that_lacks_a_pin_the_request_named_refuses(images, fake_docker, text):
    fake_docker.run = lock_room_says(text)
    with pytest.raises(Refused) as refused:
        images.create(PYPI)
    assert refused.value.code == "lock_missing_pin" and fake_docker.builds == []


def test_a_registry_url_with_a_hash_and_a_marker_is_a_lock_entry():
    text = (f"# a comment\n\nworkspace-mcp==2.2.1 \\\n    {HASH} \\\n    {HASH}\n"
            f"pysocks==1.7.1 ; python_version >= '3.8' and sys_platform != 'win32' \\\n    {HASH}\n"
            f"Some_Pkg.x @ {FILES} \\\n    {HASH}\n")
    found = check(text, ("workspace-mcp==2.2.1", "PySocks==1.7.1"), REGISTRY)
    assert found.text == text and found.packages == 3 and len(found.sha256) == 64


def test_the_lock_the_check_reads_is_the_text_it_returns_byte_for_byte():
    text = the_lock(PINS)
    assert check(text, PINS, REGISTRY).text is text


NPM_PINS = ["@example/server@1.2.3"]


def test_the_npm_lock_room_reaches_the_npm_registry_alone_under_every_room_wall(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    images.create(NPM)

    (box,) = _lock_rooms(fake_docker, NPM_LOCK_BASE)
    assert acl_of(fake_docker) == list(NPM_REGISTRY)
    assert box.kwargs["mounts"] == [] and box.kwargs["runtime"] == "runc"
    assert box.kwargs["user"] == "65520:65520" and box.kwargs["cap_drop"] == ["ALL"] and box.kwargs["read_only"] is True
    assert box.kwargs["network"].startswith("oa-room-") and "network_mode" not in box.kwargs
    assert box.kwargs["environment"]["HTTPS_PROXY"].endswith("-proxy:4750")
    assert box.kwargs["environment"]["HOME"] == "/tmp" and box.kwargs["environment"]["npm_config_cache"].startswith("/tmp/")


def test_the_npm_script_is_constant_and_the_pins_ride_as_arguments(images, fake_docker):
    fake_docker.run = npm_lock_room_says()
    images.create(NPM)
    images.create({"kind": "npm", "ref": "other-package@9.9.9"})

    first, second = _lock_rooms(fake_docker, NPM_LOCK_BASE)
    assert first.kwargs["command"][:4] == second.kwargs["command"][:4] == ["sh", "-c", NPM_LOCK_SCRIPT, "lock"]
    assert first.kwargs["command"][4:] == NPM_PINS and second.kwargs["command"][4:] == ["other-package@9.9.9"]
    assert "example" not in NPM_LOCK_SCRIPT and "other-package" not in NPM_LOCK_SCRIPT and "$@" in NPM_LOCK_SCRIPT


def test_the_npm_script_writes_a_lock_and_nothing_else_runs_no_script_and_prints_it_alone():
    for flag in ("--package-lock-only", "--ignore-scripts", "--save-exact", "--no-audit", "--no-fund", "--no-update-notifier"):
        assert flag in NPM_LOCK_SCRIPT, flag
    assert ">&2" in NPM_LOCK_SCRIPT and NPM_LOCK_SCRIPT.endswith("""node -p 'JSON.stringify(require("./package-lock.json"))'"""), \
        "stdout is the lock alone, compact on one line: the room's capped log wraps every line it holds"
    assert "cat " not in NPM_LOCK_SCRIPT
    assert "--registry" not in NPM_LOCK_SCRIPT and "npm ci" not in NPM_LOCK_SCRIPT


def test_the_npm_room_is_audited_and_removed_whatever_it_answered(images, fake_docker, journal):
    evil = the_npm_lock(NPM_PINS).replace("https://registry.npmjs.org/", "https://evil.example/")
    for run in (npm_lock_room_says(), npm_lock_room_says("", code=1, err="x"), npm_lock_room_says(evil)):
        fake_docker.run = run
        try:
            images.create(NPM)
        except (EngineError, Refused):
            pass

    assert journal.live() == [] and [n for n in fake_docker.nets if n != "bridge"] == []
    rows = [journal.get(f"{n:016x}") for n in range(1, 4)]
    assert all(r and r.hosts == NPM_REGISTRY and r.stopped is not None and r.plugin == "" for r in rows)


def test_an_npm_lock_that_lacks_the_pin_the_request_named_refuses(images, fake_docker):
    fake_docker.run = npm_lock_room_says(the_npm_lock(["@example/server@1.2.4"]))
    with pytest.raises(Refused) as refused:
        images.create(NPM)
    assert refused.value.code == "lock_missing_pin" and fake_docker.builds == []
