"""`POST /v1/images`: an image is pulled by its digest, never by a name the registry can re-point; a pypi or npm package is built from a lock at one exact version."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.plugins.domain.image import Image
from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.domain.image import ImageError, parse
from core.workload.spec import Refused
from core.rooms.ports import EngineError
from tests.rooms.conftest import NPM, OCI, PYPI, REPO, lock_room_says, npm_lock_of, npm_lock_room_says

KEY = OCI["digest"].removeprefix("sha256:")


@pytest.fixture
def client(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("console", 50000))


def test_an_image_is_pulled_by_its_digest_and_tagged_for_the_broker(images, fake_docker):
    made = images.create(OCI)

    assert fake_docker.pulled == [f"mcp/filesystem@{OCI['digest']}"]
    assert (made.kind, made.digest, made.image) == ("oci", OCI["digest"], f"openassist-image:{KEY}")
    assert made.image in fake_docker.images.get(made.id).tags


@pytest.mark.parametrize(("body", "code"), [
    ({"kind": "oci", "ref": "mcp/filesystem"}, "digest_required"),
    ({"kind": "oci", "ref": "mcp/filesystem:latest"}, "digest_required"),
    ({"kind": "oci", "ref": "mcp/filesystem:latest", "digest": OCI["digest"]}, "tag_named"),
    ({"kind": "oci", "ref": f"mcp/filesystem@{OCI['digest']}", "digest": OCI["digest"]}, "tag_named"),
])
def test_a_tag_alone_refuses_and_the_engine_is_never_asked(images, fake_docker, body, code):
    with pytest.raises(Refused) as refused:
        images.create(body)
    assert refused.value.code == code
    assert fake_docker.events == []


@pytest.mark.parametrize("body", [
    "mcp/filesystem",
    {"kind": "oci", "ref": "mcp/filesystem", "digest": "sha256:abc"},
    {"kind": "oci", "ref": "MCP/Filesystem", "digest": OCI["digest"]},
    {**OCI, "platform": "linux/amd64"},
    {**OCI, "extra": ["pysocks==1.7.1"]},
    {"kind": "oci", "ref": 3, "digest": OCI["digest"]},
    {"kind": "docker", "ref": "x"},
    {"kind": "oci"},
    {**PYPI, "digest": OCI["digest"]},
    {**PYPI, "ref": "workspace-mcp"},
    {**PYPI, "ref": "workspace-mcp>=2"},
    {**PYPI, "extra": ["pysocks==1.7.1 --index-url=https://evil.example"]},
    {**PYPI, "extra": "pysocks==1.7.1"},
    {**PYPI, "extra": ["pysocks==1.7.1"] * 9},
    {**NPM, "digest": OCI["digest"]},
    {**NPM, "extra": ["pysocks==1.7.1"]},
    {**NPM, "extra": ""},
    {**NPM, "platform": "linux/amd64"},
    {"kind": "npm"},
    {"kind": "npm", "ref": 3},
    *({"kind": "npm", "ref": ref} for ref in (
        "@example/server", "server", "server@", "server@1.2", "server@1.2.x", "server@^1.2.3", "server@~1.2.3", "server@latest",
        "server@>=1.0.0", "server@1.2.3 --registry=https://evil.example", "server@1.2.3\nevil", "--registry=x@1.0.0", "-g@1.0.0",
        "Server@1.0.0", "@example/@1.0.0", "@/server@1.0.0", "@example/a/b@1.0.0", "server@git+https://evil.example/s.git",
        "server@https://evil.example/s.tgz", "file:../server@1.0.0", "github:evil/server@1.0.0", "npm:server@1.0.0",
        "server@1.2.3+build", "../server@1.0.0", " server@1.0.0")),
])
def test_a_request_that_is_not_the_closed_shape_is_a_bad_image(images, fake_docker, body):
    with pytest.raises(ImageError):
        images.create(body)
    assert fake_docker.events == []


def test_the_brokers_shape_reads_what_the_plugin_vocabulary_writes():
    for image in (Image.from_dict(OCI), Image.from_dict(PYPI), Image.from_dict({"kind": "pypi", "ref": "x==1"})):
        wanted = parse(image.to_dict())
        assert (wanted.kind, wanted.ref, wanted.digest, list(wanted.extra)) == (
            image.kind.value, image.ref, image.digest, list(image.extra))


@pytest.mark.parametrize("ref", ["server@1.2.3", "@example/server@1.2.3", "a-b.c_d~e@0.0.1", "@a/b@10.20.30-rc.1", "@a/b@1.0.0-beta.1.x",
                                 "server@1.2.3+build", "server@1.2", "server@^1.2.3", "@a/b@latest", "server@1.2.3 --x", "Server@1.0.0",
                                 "server@", "@example/server", "-g@1.0.0", "@a/b/c@1.0.0"])
def test_an_npm_ref_is_the_one_the_plugin_vocabulary_writes(ref):
    """Two homes for one grammar drift: a ref the plugin store accepts is one the broker builds, and the other way about."""
    try:
        written = Image.from_dict({"kind": "npm", "ref": ref})
    except ValueError:
        written = None
    try:
        read = parse({"kind": "npm", "ref": ref})
    except ImageError:
        read = None
    assert (written is None) == (read is None)
    if written is not None and read is not None:
        assert read.ref == written.ref and read.pins == (ref,)


def test_a_digest_pinned_reference_has_one_pattern_in_the_package():
    """The `@sha256:` shape is judged in one place; a second copy is how one door comes to accept what the other refuses."""
    holders = sorted(path.name for path in (REPO / "core" / "rooms").rglob("*.py") if "@sha256:[0-9a-f]{64}" in path.read_text("utf-8"))
    assert holders == ["policy.py"]
    from core.rooms.domain import image, policy
    assert image.PINNED_IMAGE is policy.PINNED_IMAGE


def test_a_pull_the_engine_refuses_leaves_nothing_tagged(images, fake_docker):
    fake_docker.pull_error = "manifest unknown"
    with pytest.raises(EngineError):
        images.create(OCI)
    assert fake_docker.images.held == []


def test_the_routes_make_list_and_remove_an_image(client, fake_docker):
    pulled = client.post("/v1/images", json=OCI)
    assert pulled.status_code == 201
    assert pulled.json() == {"kind": "oci", "image": f"openassist-image:{KEY}", "id": f"sha256:{1:064x}", "arch": "arm64",
                             "digest": OCI["digest"]}
    assert [i["key"] for i in client.get("/v1/images").json()["images"]] == [KEY]

    assert client.delete(f"/v1/images/{KEY}").json() == {"removed": KEY}
    assert client.get("/v1/images").json() == {"images": []}
    assert fake_docker.images.held == [] and fake_docker.image_removals == [f"sha256:{1:064x}"]
    assert client.delete(f"/v1/images/{KEY}").status_code == 404


def test_a_remove_takes_the_pulls_own_names_and_leaves_an_image_the_owner_tagged(client, fake_docker):
    client.post("/v1/images", json=OCI)
    fake_docker.images.get(f"sha256:{1:064x}").tags.append("mcp/filesystem:latest")

    assert client.delete(f"/v1/images/{KEY}").status_code == 200
    assert [i.id for i in fake_docker.images.held] == [f"sha256:{1:064x}"]
    assert fake_docker.images.held[0].tags == [f"mcp/filesystem@{OCI['digest']}", "mcp/filesystem:latest"]
    assert fake_docker.image_removals == [] and client.get("/v1/images").json() == {"images": []}


def test_a_remove_reaches_only_what_the_broker_tagged(client, fake_docker):
    fake_docker.images.pull("alpine:3")
    assert client.delete(f"/v1/images/{'f' * 64}").status_code == 404
    assert client.delete("/v1/images/alpine").status_code == 400
    assert client.delete("/v1/images/openassist-image:" + "f" * 64).status_code == 400
    assert fake_docker.image_removals == [] and len(fake_docker.images.held) == 1


@pytest.mark.parametrize(("body", "status", "code"), [
    ({"kind": "oci", "ref": "mcp/filesystem"}, 403, "digest_required"),
    ({"kind": "oci"}, 400, "bad_image"),
    ([], 400, "bad_request"),
])
def test_a_refusal_is_a_403_with_the_code_and_a_bad_image_a_400(client, body, status, code):
    reply = client.post("/v1/images", json=body)
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize(("body", "fail", "words"), [
    (OCI, lambda docker: setattr(docker, "pull_error", "manifest unknown"), "manifest unknown"),
    (NPM, lambda docker: setattr(docker, "run", npm_lock_room_says("", code=1, err="npm error notarget No matching version found")), "No matching version")],
    ids=["a pull", "an npm lock"])
def test_a_failed_pull_or_lock_is_a_502_with_the_engines_words(client, fake_docker, body, fail, words):
    fail(fake_docker)
    reply = client.post("/v1/images", json=body)
    assert reply.status_code == 502 and words in reply.json()["error"]["msg"]


@pytest.mark.parametrize(("request_", "says"), [(PYPI, lock_room_says), (NPM, npm_lock_room_says)], ids=["pypi", "npm"])
def test_the_routes_build_an_image_and_list_it_beside_a_pulled_one(client, fake_docker, request_, says):
    fake_docker.run = says()
    client.post("/v1/images", json=OCI)
    built = client.post("/v1/images", json=request_)

    assert built.status_code == 201
    body = built.json()
    assert (body["kind"], body["image"]) == (request_["kind"], f"openassist-image:{body['tree']}") and len(body["tree"]) == 64 == len(body["lock"])
    assert sorted(i["key"] for i in client.get("/v1/images").json()["images"]) == sorted([KEY, body["tree"]])
    assert client.delete(f"/v1/images/{body['tree']}").status_code == 200
    assert [i["key"] for i in client.get("/v1/images").json()["images"]] == [KEY]


def test_the_reply_names_the_npm_packages_whose_install_script_was_not_run(client, fake_docker):
    fake_docker.run = npm_lock_room_says()
    quiet = client.post("/v1/images", json=NPM)
    assert quiet.status_code == 201 and "scripts_skipped" not in quiet.json()

    def with_script(box):
        document = npm_lock_of(box.kwargs["command"][4:], "@example/helper@0.4.1")
        document["packages"]["node_modules/@example/helper"]["hasInstallScript"] = True
        return 0, json.dumps(document).encode(), b""

    fake_docker.run = with_script
    loud = client.post("/v1/images", json={"kind": "npm", "ref": "@example/other@2.0.0"})
    assert loud.status_code == 201 and loud.json()["scripts_skipped"] == ["@example/helper"]


def test_the_reply_names_the_commands_of_the_npm_package_asked_for_and_only_those(client, fake_docker):
    fake_docker.run = npm_lock_room_says()
    quiet = client.post("/v1/images", json=NPM)
    assert quiet.status_code == 201 and "bins" not in quiet.json()

    def with_bins(box):
        document = npm_lock_of(box.kwargs["command"][4:], "@example/helper@0.4.1")
        document["packages"]["node_modules/@example/server"]["bin"] = {"server": "dist/index.js"}
        document["packages"]["node_modules/@example/helper"]["bin"] = {"helper": "bin.js"}
        return 0, json.dumps(document).encode(), b""

    fake_docker.run = with_bins
    loud = client.post("/v1/images", json=NPM)
    assert loud.status_code == 201 and loud.json()["bins"] == {"server": "dist/index.js"}
    # The same closure asked for again is the image already held, and the reply still says what it runs.
    again = client.post("/v1/images", json=NPM)
    assert again.status_code == 201 and again.json()["bins"] == {"server": "dist/index.js"} and again.json()["tree"] == loud.json()["tree"]


def _second_install(broker, fake_docker, bases, tmp_path):
    """Another install's broker on the same engine: its own journal, the same Docker."""
    from core.rooms.adapters.engine import DockerEngine
    from core.rooms.adapters.journal import SqliteJournal
    from core.rooms.app.images import Images
    from tests.rooms.conftest import GATE_IMAGE, OWNER
    return Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, {}, SqliteJournal(tmp_path / "other"))


def test_a_remove_never_takes_an_image_this_broker_did_not_make(images, broker, fake_docker, bases, tmp_path):
    """Two installs on one Docker, both running Filesystem."""
    images.create(OCI)
    other = _second_install(broker, fake_docker, bases, tmp_path)
    other.create(OCI)
    assert other.remove(KEY) is False, "the second install did not make it"
    assert [held.key for held in images.held()] == [KEY] and fake_docker.image_removals == []
    assert images.remove(KEY) is True
    assert images.held() == []


def test_a_kept_image_is_said_on_the_route_and_a_pull_after_a_loss_makes_it_here(client, images, broker, fake_docker, bases, tmp_path):
    other = _second_install(broker, fake_docker, bases, tmp_path)
    other.create(OCI)
    assert client.post("/v1/images", json=OCI).status_code == 201
    assert client.delete(f"/v1/images/{KEY}").json() == {"kept": KEY}
    assert other.remove(KEY) is True and fake_docker.images.held == []
    assert client.post("/v1/images", json=OCI).status_code == 201, "pulled again once it is gone, by the same path an install uses"
    assert client.delete(f"/v1/images/{KEY}").json() == {"removed": KEY}


def test_an_image_made_here_and_then_pruned_is_no_longer_this_brokers_once_another_install_pulls_it(images, broker, fake_docker, bases, tmp_path):
    """A `made` row outlives a prune of the engine; the broker forgets it once it sees the key gone, so it never removes the other install's pull."""
    images.create(OCI)
    fake_docker.images.held.clear()                                      # the owner pruned the engine
    assert images.held() == []
    other = _second_install(broker, fake_docker, bases, tmp_path)
    other.create(OCI)
    assert images.remove(KEY) is False and [held.key for held in other.held()] == [KEY]
