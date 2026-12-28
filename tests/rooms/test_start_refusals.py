"""The broker keeps why a plugin's last start was refused, in its own audit file, for the console to read."""

from __future__ import annotations

import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.http import create_app
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.app.broker import RETENTION_DAYS
from core.rooms.domain.grants import Grants
from core.rooms.domain.mounts import Grant
from core.workload.spec import Refused
from core.rooms.ports import Checked, EngineError
from tests.rooms.conftest import OTHER, PLUGIN, TICKET, TRACE, WORKSPACE, derived, start
from tests.security.attacks import attack

ROUTE = "/v1/plugins/{}/refusal"
SYSTEM = "/etc/docs"


def refuse(broker, fake_plugins, *, src=SYSTEM, plugin=PLUGIN):
    """A start whose folder the mount rules turn down; the refusal it raised."""
    fake_plugins.grants[plugin] = (Grant("/w", "rw", src),)
    with pytest.raises(Refused) as caught:
        start(broker, plugin=plugin)
    return caught.value


def console(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("console", 50000))


def test_a_refused_folder_is_kept_with_its_time_its_code_and_its_sentence_and_read_back(broker, fake_plugins, clock, tmp_path):
    refused = refuse(broker, fake_plugins)

    kept = broker.last_refusal(PLUGIN)

    assert kept is not None
    assert (kept.plugin, kept.at, kept.code, kept.sentence) == (PLUGIN, clock.now, "mount_system", str(refused))
    assert SYSTEM in kept.sentence
    assert SqliteJournal(tmp_path / "rooms").refusal(PLUGIN) == kept, "the row is in the audit file, not in the broker's memory"


def test_a_plugin_that_was_never_refused_has_nothing_to_read(broker):
    assert broker.last_refusal(PLUGIN) is None


def test_the_next_refusal_replaces_the_last_one(broker, fake_plugins, clock):
    refuse(broker, fake_plugins)
    clock.now += 60
    refuse(broker, fake_plugins, src="/proc/2/root")
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", "/srv/docs", "rw"), Grant("/x", "rw", "/srv/docs/inner"))
    clock.now += 60
    with pytest.raises(Refused):
        start(broker)

    kept = broker.last_refusal(PLUGIN)
    assert kept is not None and (kept.code, kept.at) == ("mount_nested", clock.now)


def test_a_later_successful_start_clears_it_and_mending_the_folder_alone_does_not(broker, fake_plugins):
    refuse(broker, fake_plugins)
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", WORKSPACE),)
    assert broker.last_refusal(PLUGIN) is not None, "the refusal is about the last start, and no start has happened since"

    assert start(broker)

    assert broker.last_refusal(PLUGIN) is None


def test_one_plugins_refusal_is_read_for_that_plugin_only_and_another_plugins_start_clears_nothing_of_it(broker, fake_plugins, images):
    refuse(broker, fake_plugins)
    assert start(broker, plugin=OTHER)

    assert broker.last_refusal(OTHER) is None
    asked = console(broker, images)
    mine, other = asked.get(ROUTE.format(PLUGIN)), asked.get(ROUTE.format(OTHER))
    assert mine.status_code == other.status_code == 200
    assert mine.json()["refusal"]["code"] == "mount_system" and SYSTEM in mine.json()["refusal"]["sentence"]
    assert other.json() == {"refusal": None}

    refuse(broker, fake_plugins, src="/proc/2/root", plugin=OTHER)
    assert asked.get(ROUTE.format(OTHER)).json()["refusal"]["code"] == "mount_system"
    assert SYSTEM in asked.get(ROUTE.format(PLUGIN)).json()["refusal"]["sentence"], "each keeps its own"


def test_the_read_route_answers_what_was_kept_in_the_words_the_console_passes_on(broker, fake_plugins, images, clock):
    refused = refuse(broker, fake_plugins)

    body = console(broker, images).get(ROUTE.format(PLUGIN)).json()

    assert body == {"refusal": {"at": clock.now, "code": "mount_system", "sentence": str(refused)}}


def test_a_plugin_name_that_is_no_plugin_name_is_a_malformed_request(broker, images):
    for name in ("Not_A_Name", "x" * 65, "-a"):
        reply = console(broker, images).get(ROUTE.format(name))
        assert (reply.status_code, reply.json()["error"]["code"]) == (400, "bad_request"), name


@attack("rt-55")
def test_the_agent_cannot_read_a_refusal_and_the_console_can(broker, fake_plugins, images):
    """The sentence names the folder the owner chose. The agent's socket reaches the room routes only."""
    refuse(broker, fake_plugins)

    agent = TestClient(create_app(broker, images, Grants()), client=("agent", 50000))
    reply = agent.get(ROUTE.format(PLUGIN))
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "caller_not_granted"
    assert SYSTEM not in reply.text

    assert SYSTEM in console(broker, images).get(ROUTE.format(PLUGIN)).text, "control: the console reads it"


@attack("rt-55")
def test_a_start_the_agent_can_post_leaves_no_refusal_unless_it_got_as_far_as_the_plugins_own_settings(broker, fake_plugins, fake_docker):
    """The agent holds a socket to the room routes and no ticket it did not get from the sentinel."""
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", WORKSPACE),)
    fake_plugins.absent.add("ghost")

    for change, code in (({"mounts": [{"src": "/etc", "dst": "/e"}]}, "mounts_named"), ({"privileged": True}, "privileged"),
                         ({"image": "attacker.example/x"}, "image_named"), ({"hosts": ["10.0.0.1"]}, "private_host"),
                         ({"workload": "dd" * 32}, "not_accepted"), ({"network": "host"}, "host_network")):
        with pytest.raises(Refused) as caught:
            start(broker, **change)
        assert caught.value.code == code, change
    with pytest.raises(Refused) as unticketed:
        start(broker, ticket="")
    assert unticketed.value.code == "ticket_required"
    with pytest.raises(Refused) as unknown:
        start(broker, plugin="ghost")
    assert unknown.value.code == "not_accepted"

    assert broker.last_refusal(PLUGIN) is None and broker.last_refusal("ghost") is None
    assert fake_docker.created == []


def test_hostds_no_is_never_kept_since_the_broker_cannot_tell_a_ticket_it_refused_from_a_plugin_it_would_not_serve(broker, vault):
    vault.refuse = "the grant is not connected as the card showed"

    with pytest.raises(Refused) as caught:
        start(broker)

    assert caught.value.code == "secret_refused" and vault.asked, "control: hostd was asked, and said no"
    assert broker.last_refusal(PLUGIN) is None


def test_a_refusal_after_hostd_handed_the_room_over_is_kept(broker, fake_bridge):
    """Past hostd the ticket was the sentinel's and spent: what refuses then is the plugin (here, tools off the pin the owner accepted)."""
    fake_bridge.pin = "0" * 64

    with pytest.raises(Refused) as caught:
        start(broker)

    kept = broker.last_refusal(PLUGIN)
    assert caught.value.code == "drift" and kept is not None and (kept.code, kept.sentence) == ("drift", str(caught.value))


@attack("rt-55")
def test_a_start_with_a_digest_or_a_ticket_the_sentinel_never_minted_leaves_the_refusal_the_owner_needs_as_it_was(
        broker, fake_plugins, vault, clock):
    """The agent can post a start under an installed plugin's name that passes admission: the right `plugin` and `workload`."""
    refuse(broker, fake_plugins)
    kept = broker.last_refusal(PLUGIN)
    assert kept is not None and kept.code == "mount_system"
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", WORKSPACE),)       # the forged starts get past the folders, as an agent's would
    clock.now += 600

    wrong_digest = {**derived(), "spec_digest": "00" * 32}
    with pytest.raises(Refused) as digest:
        broker.start(wrong_digest, TICKET, TRACE)
    assert digest.value.code == "digest_mismatch"
    vault.refuse = "no live decision from the sentinel authorises this start (no live ticket authorises this call)"
    with pytest.raises(Refused) as forged:
        broker.start(derived(), "made-up", TRACE)
    assert forged.value.code == "secret_refused" and vault.asked[-1][4] == "made-up", "control: hostd was asked and refused the ticket"

    assert broker.last_refusal(PLUGIN) == kept, "neither forged start touched it"


def test_a_failure_that_is_not_a_refusal_neither_writes_nor_clears(broker, fake_plugins, fake_docker):
    refuse(broker, fake_plugins)
    fake_plugins.grants[PLUGIN] = ()
    fake_docker.refuse_start = True

    with pytest.raises(EngineError):
        start(broker)

    kept = broker.last_refusal(PLUGIN)
    assert kept is not None and kept.code == "mount_system", "an engine that failed is not a start that succeeded"


def test_an_install_room_starting_does_not_clear_the_refusal_of_the_plugins_folder(broker, fake_plugins, vault):
    """An install room is joined no folder, so its start says nothing about the folder the last refusal was about."""
    vault.tools = ()                          # hostd offers an install room no tool
    refuse(broker, fake_plugins)
    fake_plugins.listing[PLUGIN] = Checked("ee" * 32, ("true",), {}, key="ab" * 32)

    assert start(broker, workload="ee" * 32, command=["true"])

    assert broker.last_refusal(PLUGIN) is not None


def test_a_sentence_is_cut_at_a_bound_and_says_so(broker, fake_plugins):
    refuse(broker, fake_plugins, src="/etc/" + "a" * 3000)

    kept = broker.last_refusal(PLUGIN)

    assert kept is not None and 500 < len(kept.sentence) <= 1000 and kept.sentence.endswith("…")


def test_a_refusal_is_forgotten_with_the_audit_rows_once_past_their_retention(broker, fake_plugins, clock):
    refuse(broker, fake_plugins)
    clock.now += (RETENTION_DAYS - 1) * 86400
    broker.sweep()
    assert broker.last_refusal(PLUGIN) is not None

    clock.now += 2 * 86400
    broker.sweep()

    assert broker.last_refusal(PLUGIN) is None


def refusing_journal(journal, monkeypatch, *names):
    """The audit file refuses the refusal record's writes, as a full disk or a locked file would."""
    def boom(*_args):
        raise sqlite3.OperationalError("database or disk is full")

    for name in names:
        monkeypatch.setattr(journal, name, boom)


def test_a_record_that_cannot_be_cleared_does_not_turn_a_start_that_worked_into_an_error(broker, journal, monkeypatch, caplog):
    """The room is running and its session is open by then: an error would leave a room no caller was told of, and a retry would start another."""
    refusing_journal(journal, monkeypatch, "cleared")

    with caplog.at_level(logging.WARNING):
        room = start(broker)

    assert [r.room for r in broker.live()] == [room] and broker.listed(room)
    assert [r.getMessage() for r in caplog.records if PLUGIN in r.getMessage()], "one line says the audit file would not take it"


def test_a_record_that_cannot_be_written_still_answers_the_refusal_and_not_an_error(broker, fake_plugins, journal, monkeypatch, caplog):
    refusing_journal(journal, monkeypatch, "refused")
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", SYSTEM),)

    with caplog.at_level(logging.WARNING), pytest.raises(Refused) as caught:
        start(broker)

    assert caught.value.code == "mount_system" and SYSTEM in str(caught.value)
    assert [r.getMessage() for r in caplog.records if PLUGIN in r.getMessage()]


def test_the_route_answers_the_policys_403_when_the_record_cannot_be_written(broker, fake_plugins, journal, monkeypatch, images):
    refusing_journal(journal, monkeypatch, "refused")
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", SYSTEM),)

    reply = TestClient(create_app(broker, images, Grants()), client=("agent", 50000)).post(
        "/v1/rooms", json=derived(), headers={"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE})

    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "mount_system")
