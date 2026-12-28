"""`contracts/permissions.schema.json` held to its authority: what an install by package refuses."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import posixpath
import re
import tarfile
from typing import Any

import pytest

from core.plugins.app import bypackage
from core.plugins.domain import block
from core.plugins.domain.image import NPM_PIN, OCI_MAX, OCI_PART, PIN, ImageKind
from core.plugins.domain.secret import SCOPE, SecretKind
from core.plugins.domain.workload_spec import ARGUMENT, HOST, NAME, TOOL_PIN
from core.workload import egress, lan, layout
from tests.contract import derived
from tests.contract.lockstep import anchored, corpus, ids, rules, sweep, sweep_ids
from tests.contract.schema_oracle import check, load

SCHEMA = "permissions.schema.json"
VECTORS = corpus("permissions")
UNKNOWN = sweep(VECTORS["accept"], lambda at: False)


def _packed(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for path, body in sorted(files.items()):
            member = tarfile.TarInfo(path)
            member.size = len(body)
            tar.addfile(member, io.BytesIO(body))
    return gzip.compress(out.getvalue(), mtime=0)


def install(document: Any) -> Any:
    """The entry an install by package makes of `document`, or its `ValueError`. The `mcp.json` launches each server the document names."""
    servers = document.get("servers") if isinstance(document, dict) else None
    names = list(servers) if isinstance(servers, dict) and servers else ["server"]
    files = {"plugin.json": json.dumps({"name": "example-plugin"}).encode(),
             "mcp.json": json.dumps({"mcpServers": {name: {"command": "example-server"} for name in names}}).encode(),
             "io.openassist/permissions.json": json.dumps(document).encode()}
    data = _packed(files)
    source = f"package:https://packages.example.com/example-plugin.tgz#sha256={hashlib.sha256(data).hexdigest()}"
    return bypackage.listed(bypackage.read(source, lambda url: data, bypackage.Neighbours()))


def test_every_rule_of_the_schema_is_the_parsers_constant():
    server, tool = "/$defs/server/properties", "/$defs/tool/properties"
    image, secret, row = f"{server}/image/allOf", f"{server}/secrets/items/properties", f"{server}/lan/items/properties"
    assert rules(load(SCHEMA)) == {
        "/properties/version/const": block.BLOCK_VERSION,
        "/properties/servers/minProperties": 1,
        # `bypackage.read`: one server, since several have no install room yet (`block.SEVERAL_SERVERS`).
        "/properties/servers/maxProperties": 1,
        "/properties/servers/propertyNames/pattern": anchored(NAME),
        f"{image}/1/if/properties/kind/const": ImageKind.NPM.value,
        f"{image}/1/then/properties/ref/pattern": anchored(NPM_PIN),
        f"{image}/2/if/properties/kind/const": ImageKind.PYPI.value,
        f"{image}/2/then/properties/ref/pattern": anchored(PIN),
        f"{image}/3/if/properties/kind/const": ImageKind.OCI.value,
        # `image.py`'s own lookahead reads `.` with DOTALL; the repository's class is the same set here and portable.
        f"{image}/3/then/properties/ref/allOf/0/pattern": rf"^(?=[a-z0-9._/-]{{1,{OCI_MAX}}}$){OCI_PART}(?:/{OCI_PART})*$",
        f"{image}/3/then/properties/ref/allOf/1/pattern": derived.package_registry(),
        # `bypackage._own_images`: never the product's own `bundled` source.
        f"{server}/image/properties/kind/enum": [k.value for k in ImageKind if k is not ImageKind.BUNDLED],
        f"{server}/hosts/maxItems": egress.MAX_HOSTS,
        f"{server}/hosts/items/pattern": anchored(HOST),
        f"{server}/hosts/items/allOf/0/pattern": derived.acl_host(),
        # `bypackage._own_secrets`: a package signs in to nothing as the owner.
        f"{secret}/kind/enum": [k.value for k in SecretKind if k is not SecretKind.OAUTH],
        f"{secret}/var/not/pattern": derived.any_case(egress.PROXY_VARIABLES),
        f"{secret}/path/pattern": derived.package_secret_path(),
        f"{secret}/template/pattern": derived.only_placeholders(layout.FIELDS[SecretKind.TOKEN.value]),
        f"{server}/capabilities/properties/files/items/allOf/0/then/properties/path/pattern": derived.SLOT_PATH,
        f"{server}/tools/propertyNames/pattern": anchored(TOOL_PIN),
        f"{server}/lan/maxItems": lan.MAX_LAN,
        f"{server}/session/const": block.SESSION_CHAT,
        f"{row}/host/pattern": derived.lan_host(),
        # `parse_list(ssh=False)`: a package's block never names an ssh host.
        f"{row}/scheme/enum": [s for s in lan.SCHEMES if s != "ssh"],
        # `parse_list(secrets=True)`: a server that holds a secret never speaks plain http to the owner's network.
        "/$defs/server/allOf/0/if/properties/secrets/minItems": 1,
        "/$defs/server/allOf/0/then/properties/lan/items/properties/scheme/not/const": lan.SCHEMES[0],
        "/$defs/service/properties/provider/pattern": anchored(NAME),
        f"{tool}/direction/enum": [d.value for d in block.PACKAGE_DIRECTIONS],
        f"{tool}/default/const": block.TOOL_DEFAULT,
        f"{tool}/card_requires/items/pattern": anchored(ARGUMENT),
        f"{tool}/ask_only/const": True,
        "/$defs/scope/pattern": anchored(SCOPE),
    }


def test_the_schema_names_exactly_the_keys_the_parser_reads():
    schema = load(SCHEMA)
    assert schema["required"] == ["version", "servers"] and list(schema["properties"]) == ["version", "servers"]
    server = schema["$defs"]["server"]
    assert server["required"] == ["image"] and list(server["properties"]) == ["image", *block.SERVER_KEYS]
    assert list(schema["$defs"]["tool"]["properties"]) == list(block.TOOL_KEYS)


def test_the_shared_shapes_are_the_specs_and_no_other_file_is_referenced():
    refs = re.findall(r'"\$ref": "([^"#]+#[^"]*)"', json.dumps(load(SCHEMA)))
    assert sorted(set(refs)) == [f"workload-spec.schema.json#/$defs/{name}" for name in ("capabilities", "image", "lan", "secretRow")]


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_installs_and_passes_the_schema(entry):
    install(entry["document"])
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_install_and_the_schema_unless_parser_only(entry):
    with pytest.raises(ValueError, match=re.escape(entry["field"])):
        install(entry["document"])
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_object_fails_both(vector, at, document):
    with pytest.raises(ValueError):
        install(document)
    assert check(document, SCHEMA)


@pytest.mark.parametrize("path", ["/", "//", "///", "//a", "///a", "/a", "/a/", "/a//b", "/a/./b", "/a/../b", "/.", "/..", "/a.", "/.a", "/a/.", "//.", "/a b"])
def test_the_slot_path_pattern_is_the_slot_rule(path):
    """`slots.check`'s rule is `normpath` and not `/`, which keeps POSIX's two leading slashes: the pattern says the same of each spelling."""
    assert bool(re.search(derived.SLOT_PATH, path)) is (path != "/" and posixpath.normpath(path) == path)
