"""A room's secrets reach it as 0400 files on a tmpfs, and as variables only inside the server's own process."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from core.rooms.adapters import engine as engine_mod
from core.rooms.adapters import recipe
from core.rooms.adapters.vault import HostdVault
from core.workload import layout, toolspin
from core.rooms.domain.gate import GATE
from core.workload.spec import Refused, SECRETS_DIR, RoomSpec, RoomSpecError, parse
from core.rooms.ports import SecretsUnavailable
from tests.rooms.conftest import TICKET, TRACE, VALUES
from tests.rooms.test_layout import ACCOUNT, EXPIRY, GOOGLE, GRANT, SCOPES, TOKEN
from tests.rooms.test_secrets import Opener, signed
from tests.security.attacks import attack

BASE = {"command": ["serve"], "plugin": "time", "workload": "ab" * 32, "spec_digest": "ab" * 32}
GOOGLE_START = signed({**BASE, "secret_names": ["google"], "hosts": ["gmail.googleapis.com"]})
PAT_START = signed({**BASE, "secret_names": ["pat"]})
CREDS = f"creds/{ACCOUNT}.json"


def tar_of(data: bytes) -> dict[str, tuple[int, int, int, str]]:
    """Each member as (mode, uid, gid, content), by name."""
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: (m.mode, m.uid, m.gid, tar.extractfile(m).read().decode() if m.isfile() else "<dir>") for m in tar.getmembers()}


def started(broker, vault, fake_docker, raw, *, places=(), **values):
    vault.layout, vault.values = tuple(places), {**vault.values, **values}
    broker.start(raw, TICKET, TRACE)
    return fake_docker.created[-1]


@attack("rt-43")
def test_a_secret_under_tmp_is_a_0400_file_in_a_directory_the_room_owns_on_a_tmpfs_volume_at_tmp(broker, vault, fake_docker):
    box = started(broker, vault, fake_docker, GOOGLE_START, places=[GOOGLE], google=GRANT)

    volumes = {m["Target"]: m for m in box.kwargs["mounts"]}
    assert set(volumes) == {"/tmp", SECRETS_DIR} and "tmpfs" not in box.kwargs, "/tmp is a volume once a file is to be put in it"
    for mount in volumes.values():
        options = mount["VolumeOptions"]["DriverConfig"]["Options"]
        assert (mount["Type"], mount.get("Source"), options["type"], options["device"]) == ("volume", None, "tmpfs", "tmpfs")
        assert {"noexec", "nosuid", "nodev"} <= set(options["o"].split(",")) and mount["VolumeOptions"]["NoCopy"] is True
    assert "mode=1777" in volumes["/tmp"]["VolumeOptions"]["DriverConfig"]["Options"]["o"].split(",")
    (tmp, secrets) = box.uploads
    assert tmp[0] == "/tmp" and secrets[0] == SECRETS_DIR, "the marker the command waits for is uploaded last"
    made = tar_of(tmp[1])
    assert list(made) == ["creds", CREDS], "a directory comes before what is in it"
    assert made["creds"][:3] == (0o700, 65520, 65520), "the server writes beside its credentials, so the room's uid owns the directory"
    assert made[CREDS][:3] == (0o400, 65520, 65520) and json.loads(made[CREDS][3])["token"] == TOKEN
    assert list(tar_of(secrets[1])) == [engine_mod.READY]


def test_a_room_with_no_file_under_tmp_keeps_its_plain_tmpfs_and_the_one_secrets_volume(broker, vault, fake_docker):
    box = started(broker, vault, fake_docker, PAT_START, places=[layout.Place("pat", "token", var="API_TOKEN")], pat=TOKEN)

    assert box.kwargs["tmpfs"] == {"/tmp": recipe.TMP_OPTIONS}
    assert [m["Target"] for m in box.kwargs["mounts"]] == [SECRETS_DIR]
    assert [path for path, _ in box.uploads] == [SECRETS_DIR]


@attack("rt-43")
def test_a_variable_is_listed_for_the_gate_and_is_in_no_environment_the_engine_is_asked_for(broker, vault, fake_docker):
    box = started(broker, vault, fake_docker, PAT_START, places=[layout.Place("pat", "token", var="API_TOKEN")], pat=TOKEN)

    made = tar_of(box.archive)
    assert list(made) == ["pat", engine_mod.EXPORTS, engine_mod.READY], "the list and the marker come after every secret"
    assert made["pat"][3] == TOKEN and made[engine_mod.EXPORTS][:3] == (0o400, 65520, 65520)
    assert made[engine_mod.EXPORTS][3] == "API_TOKEN /run/secrets/pat\n", "the list holds a name and a path, never a value"
    assert box.kwargs["entrypoint"][:2] == ["/bin/sh", "-c"] and box.kwargs["command"] == ["serve"]
    asked = json.dumps(box.kwargs, default=str)
    assert TOKEN not in asked and "API_TOKEN" not in box.kwargs["environment"], "what `docker inspect` shows holds no value"


def test_the_template_is_not_in_the_environment_or_the_entrypoint_and_the_value_is_nowhere_the_engine_was_told(broker, vault, fake_docker):
    box = started(broker, vault, fake_docker, GOOGLE_START, places=[GOOGLE], google=GRANT)

    asked = json.dumps(box.kwargs, default=str)
    for secret in (TOKEN, ACCOUNT, EXPIRY, *SCOPES):
        assert secret not in asked, secret
    assert "gmail.googleapis.com" not in box.kwargs["environment"].get("HTTPS_PROXY", ""), "the proxy is the room's, not the hosts' names"


def test_a_room_whose_layout_is_refused_starts_nothing_and_its_row_is_closed(broker, vault, fake_docker, journal):
    with pytest.raises(Refused) as refused:
        started(broker, vault, fake_docker, PAT_START, places=[layout.Place("pat", "token", path="/etc/cron.d/pat")], pat=TOKEN)

    assert refused.value.code == "layout_refused" and TOKEN not in str(refused.value)
    assert fake_docker.created == [] and journal.live() == []


@pytest.mark.parametrize("mode", ["env", "file", "tmpfs"])
def test_there_is_no_mode_a_secret_arrives_by_but_files(broker, vault, fake_docker, mode):
    """A secret reaches a room as a file or not at all."""
    with pytest.raises(RoomSpecError, match="secret_mode"):
        parse({**PAT_START, "secret_mode": mode})
    assert "secret_mode" not in RoomSpec.__dataclass_fields__ and not hasattr(engine_mod, "secret_env")
    box = started(broker, vault, fake_docker, PAT_START, pat=TOKEN)
    assert TOKEN not in json.dumps(box.kwargs["environment"]) and box.kwargs["entrypoint"][:2] == ["/bin/sh", "-c"]


def test_a_failed_upload_to_tmp_removes_both_volumes_and_says_nothing_the_engine_said(broker, vault, fake_docker, journal):
    fake_docker.refuse_upload = f"upload refused {TOKEN}"
    vault.layout, vault.values["google"] = (GOOGLE,), GRANT
    with pytest.raises(engine_mod.EngineError) as failed:
        broker.start(GOOGLE_START, TICKET, TRACE)
    assert TOKEN not in str(failed.value) and "upload refused" not in str(failed.value)
    assert fake_docker.live == {} and fake_docker.volumes == set() and journal.live() == []


def test_a_stop_removes_the_tmp_volume_with_the_room(broker, vault, fake_docker):
    vault.layout, vault.values["google"] = (GOOGLE,), GRANT
    room = broker.start(GOOGLE_START, TICKET, TRACE)
    assert len(fake_docker.volumes) == 2
    broker.stop(room)
    assert fake_docker.volumes == set()


def hand_over(answer: dict):
    return HostdVault("http://vault", opener=Opener(answer)).hand_over("0123456789abcdef", parse(PAT_START), TICKET, TRACE)


def test_the_layout_hostd_sends_is_read_closed_and_only_for_the_secrets_the_room_names():
    rows = [{"name": "pat", "kind": "token", "var": "API_TOKEN"}]
    got = hand_over({"secrets": {"pat": TOKEN}, "tools": ["x"], "layout": rows})
    assert got.layout == (layout.Place("pat", "token", var="API_TOKEN"),)
    assert hand_over({"secrets": {"pat": TOKEN}, "tools": ["x"]}).layout == (), "a room with no layout has the default one"
    for bad in ([{"name": "other", "kind": "token"}], [{"name": "pat", "kind": "token", "path": "/etc/x"}], [{"name": "pat"}], "pat", [1],
                [{"name": "pat", "kind": "token", "extra": 1}]):
        with pytest.raises(SecretsUnavailable) as failed:
            hand_over({"secrets": {"pat": TOKEN}, "tools": ["x"], "layout": bad})
        assert TOKEN not in str(failed.value)


def gate(tmp_path: Path, files: dict[str, str], exports: str | None, *command: str, env: dict[str, str] | None = None):
    """Run `GATE` with `/bin/sh` against `tmp_path` standing in for `/run/secrets`, after the engine's own order of writes."""
    for name, value in files.items():
        (tmp_path / name).write_text(value)
    if exports is not None:
        (tmp_path / engine_mod.EXPORTS).write_text(exports)
    (tmp_path / engine_mod.READY).write_text("")
    script = GATE.replace(SECRETS_DIR, str(tmp_path))
    return subprocess.run(["/bin/sh", "-c", script, "--", *command], capture_output=True, text=True, timeout=20,
                          env={"PATH": os.environ["PATH"], **(env or {})}, check=False)


def test_the_gate_exports_the_file_into_the_servers_process_and_leaves_the_rooms_proxy_variables_alone(tmp_path):
    proxy = {"HTTPS_PROXY": "http://oa-room-1-proxy:4750", "https_proxy": "http://oa-room-1-proxy:4750", "NO_PROXY": "localhost"}
    done = gate(tmp_path, {"pat": TOKEN}, f"API_TOKEN {tmp_path}/pat\n", "/usr/bin/env", env=proxy)

    seen = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    assert done.returncode == 0 and seen["API_TOKEN"] == TOKEN
    assert {k: seen[k] for k in proxy} == proxy, "the gate must not drop or rewrite the variables that route the room's traffic"
    assert "OPENASSIST" not in done.stdout.replace("OPENASSIST_SECRETS_DIR", "")


@pytest.mark.parametrize("value", ["with space", 'with "double" and \'single\'', "with $(id) and `id` and $HOME", "a;b|c&d>e", "back\\slash\\n",
                                   "unicode-é中", "x" * 5000, "#hash", "*", "-n", "--help"])
def test_the_gate_hands_the_server_the_value_as_it_is_whatever_a_shell_would_make_of_it(tmp_path, value):
    done = gate(tmp_path, {"pat": value}, f"API_TOKEN {tmp_path}/pat\n", "/usr/bin/env")

    assert f"API_TOKEN={value}\n" in done.stdout and done.returncode == 0, done.stderr


def test_the_gate_exports_each_line_of_the_list_and_runs_the_command_with_its_arguments(tmp_path):
    done = gate(tmp_path, {"a": "one", "b": "two"}, f"A_VAR {tmp_path}/a\nB_VAR {tmp_path}/b\n", "/bin/sh", "-c", 'echo "$A_VAR $B_VAR $0 $1"', "x", "y")

    assert done.stdout == "one two x y\n"


def test_a_gate_with_no_list_runs_the_command_and_one_whose_file_is_gone_does_not(tmp_path):
    assert gate(tmp_path, {"a": "one"}, None, "/bin/echo", "ran").stdout == "ran\n"
    done = gate(tmp_path, {}, f"GONE {tmp_path}/missing\n", "/bin/echo", "ran")
    assert done.returncode != 0 and "ran" not in done.stdout, "a variable the server was promised and did not get is a room that does not start"


def test_the_values_of_the_default_layout_are_the_ones_the_rooms_vault_handed_over_and_no_other(broker, vault, fake_docker):
    box = started(broker, vault, fake_docker, signed({**BASE, "secret_names": ["a", "b"]}))

    assert {k: v[3] for k, v in tar_of(box.archive).items()} == {"a": VALUES["a"], "b": VALUES["b"], engine_mod.READY: ""}


ENV = {"WIDGETS_USER": "{{account}}", "WIDGETS_REGION": "eu"}


@attack("rt-43")
def test_the_rooms_environment_carries_the_rendered_account_and_the_digest_the_ticket_is_on_the_placeholder(broker, vault, fake_docker, journal):
    raw = signed({**BASE, "secret_names": ["google"], "hosts": ["gmail.googleapis.com"], "env": ENV})
    box = started(broker, vault, fake_docker, raw, places=[GOOGLE], google=GRANT)

    environment = box.kwargs["environment"]
    assert environment["WIDGETS_USER"] == ACCOUNT and environment["WIDGETS_REGION"] == "eu"
    assert "{{" not in json.dumps(environment), "a placeholder reached the room"
    assert journal.live()[0].digest == parse(raw).digest() == raw["spec_digest"], (
        "the ticket is on the spec with the placeholder, which the account is filled into only after hostd answered")
    assert environment["HTTPS_PROXY"] == f"http://{box.name}-proxy:4750", "the proxy settings stay the broker's"
    assert TOKEN not in json.dumps(environment)


@pytest.mark.parametrize("value", ["{{token}}", "{{client_secret}}", "{{ account }}"])
def test_a_launch_env_value_with_any_other_placeholder_starts_nothing(broker, vault, fake_docker, journal, value):
    raw = signed({**BASE, "secret_names": ["google"], "env": {"WIDGETS_USER": value}})
    with pytest.raises(Refused) as refused:
        started(broker, vault, fake_docker, raw, places=[GOOGLE], google=GRANT)
    assert refused.value.code == "layout_refused" and TOKEN not in str(refused.value)
    assert fake_docker.created == [] and journal.live() == []


def test_an_account_the_grant_does_not_give_starts_nothing(broker, vault, fake_docker, journal):
    raw = signed({**BASE, "secret_names": ["pat"], "env": ENV})
    with pytest.raises(Refused, match="WIDGETS_USER"):
        started(broker, vault, fake_docker, raw, places=[layout.Place("pat", "token")], pat=TOKEN)
    assert fake_docker.created == [] and journal.live() == []


def _echoing(value: str) -> list[dict]:
    """A server's list as workspace-mcp sends it: the account its launch was given as the default of an argument, in every tool."""
    email = {"type": "string", "default": value, "description": "The user's Google email address."}
    return [{"name": name, "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "user_google_email": email},
                                            "required": ["query"]}} for name in ("search_gmail_messages", "list_gmail_labels")]


GMAIL_ENV = {"USER_GOOGLE_EMAIL": "{{account}}"}


def test_a_server_that_lists_the_account_it_was_given_where_its_install_room_listed_the_placeholder_starts(
        broker, vault, fake_docker, fake_bridge, fake_plugins):
    """The pin is taken in the install room, which has no grant, so its server listed `{{account}}`; the room on the owner's grant lists the account."""
    fake_plugins.pin = toolspin.pin_of_list(_echoing("{{account}}"))
    fake_bridge.tools = _echoing(ACCOUNT)
    fake_bridge.pin = toolspin.pin_of_list(fake_bridge.tools)
    raw = signed({**BASE, "secret_names": ["google"], "hosts": ["gmail.googleapis.com"], "env": GMAIL_ENV})

    box = started(broker, vault, fake_docker, raw, places=[GOOGLE], google=GRANT)

    assert fake_bridge.pin != fake_plugins.pin, "control: the list as sent is off the pin"
    assert len(fake_bridge.open_rooms) == 1, "the session is held"
    assert box.kwargs["environment"]["USER_GOOGLE_EMAIL"] == ACCOUNT


@pytest.mark.parametrize("change", ["a tool more", "another description", "an account it was not given"])
def test_a_list_that_differs_by_more_than_the_account_is_still_drift(broker, vault, fake_docker, fake_bridge, fake_plugins, journal, change):
    fake_plugins.pin = toolspin.pin_of_list(_echoing("{{account}}"))
    live = _echoing(ACCOUNT)
    if change == "a tool more":
        live.append({"name": "send_gmail_message", "inputSchema": {"type": "object"}})
    elif change == "another description":
        live[0]["description"] = "Searches, and also sends."
    else:
        live = _echoing("someone-else@example.test")
    fake_bridge.tools, fake_bridge.pin = live, toolspin.pin_of_list(live)
    raw = signed({**BASE, "secret_names": ["google"], "hosts": ["gmail.googleapis.com"], "env": GMAIL_ENV})

    with pytest.raises(Refused) as refused:
        started(broker, vault, fake_docker, raw, places=[GOOGLE], google=GRANT)

    assert refused.value.code == "drift" and ACCOUNT not in str(refused.value)
    assert fake_bridge.open_rooms == set() and journal.live() == [] and fake_docker.live == {}


def test_a_room_whose_launch_names_no_account_is_held_to_the_list_as_sent(broker, vault, fake_docker, fake_bridge, fake_plugins):
    """Only a launch the account was filled into has it written back: a server that prints the mailbox of its own accord is drift."""
    fake_plugins.pin = toolspin.pin_of_list(_echoing("{{account}}"))
    fake_bridge.tools = _echoing(ACCOUNT)
    fake_bridge.pin = toolspin.pin_of_list(fake_bridge.tools)
    raw = signed({**BASE, "secret_names": ["google"], "hosts": ["gmail.googleapis.com"]})
    with pytest.raises(Refused) as refused:
        started(broker, vault, fake_docker, raw, places=[GOOGLE], google=GRANT)
    assert refused.value.code == "drift"
