"""The LAN exception (`docs/specs/plugins.md`): the exception is logged, and it goes when the room does."""

from __future__ import annotations

import sqlite3

import pytest

from core.rooms.adapters.journal import FILE, VERSION, SqliteJournal
from core.rooms.domain.policy import Policy
from tests.rooms.conftest import GATE_IMAGE, make_broker, start
from tests.rooms.test_lan_proxy import PVE
from tests.rooms.test_lan_trust import CERT_A, NODE, PIN_A, der_of, says

LINE = "node1.home.arpa at 10.123.0.10:8006 (http)"
PINNED_LINE = "node1.home.arpa at 10.123.0.10:8006 (https)"


@pytest.fixture
def broker(fake_docker, journal, clock, vault, fake_bridge, fake_plugins):
    return make_broker(fake_docker, journal, clock, Policy(gate_image=GATE_IMAGE, cert_image=NODE), vault, bridge=fake_bridge, plugins=fake_plugins,
                       cert_image=NODE)


def test_the_audit_row_names_the_room_and_each_entry_it_was_started_with(broker, journal):
    with_entry, without = start(broker, lan=[PVE]), start(broker)
    row = journal.get(with_entry)
    assert row is not None and row.lan == (LINE,) and row.plugin == "time" and row.hosts == ()
    other = journal.get(without)
    assert other is not None and other.lan == ()


def test_the_row_stays_when_the_room_stops_and_so_says_the_entry_was_there(broker, journal):
    room = start(broker, lan=[PVE])
    broker.stop(room)
    row = journal.get(room)
    assert row is not None and row.stopped is not None and row.lan == (LINE,)


def test_the_probe_that_read_a_certificate_is_a_row_of_its_own_with_the_entry(broker, fake_docker, journal):
    """The ids count up from 1: the plugin's room is 1, and the one-shot that read the host's certificate while it started is 2."""
    fake_docker.run = says(der_of(CERT_A))
    room = start(broker, lan=[{**PVE, "scheme": "https", "tls": {"pin": PIN_A}}])
    one_shot = journal.get("0000000000000002")
    assert room == "0000000000000001" and one_shot is not None and one_shot.plugin == "" and one_shot.lan == (PINNED_LINE,)
    assert one_shot.image == NODE and one_shot.stopped is not None


def test_stopping_the_room_leaves_nothing_of_the_entry_on_the_engine(broker, fake_docker):
    fake_docker.run = says(der_of(CERT_A))
    room = start(broker, lan=[{**PVE, "scheme": "https", "tls": {"pin": PIN_A}}])
    assert fake_docker.live and fake_docker.volumes, "the room, its proxy and the volume the certificate went to are there"
    broker.stop(room)
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"] and fake_docker.volumes == set()


def test_a_file_from_before_the_lan_column_gains_it_and_keeps_its_rows(tmp_path):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute("""CREATE TABLE rooms (room TEXT PRIMARY KEY, digest TEXT NOT NULL, image TEXT NOT NULL, mounts TEXT NOT NULL,
        network TEXT, hosts TEXT NOT NULL DEFAULT '[]', started REAL NOT NULL, stopped REAL, exit_code INTEGER,
        secrets TEXT NOT NULL DEFAULT '[]', plugin TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '', runtime TEXT NOT NULL DEFAULT 'runc')""")
    old.execute("INSERT INTO rooms (room, digest, image, mounts, started) VALUES ('r1', 'd', 'img', '[]', 5.0)")
    old.execute("PRAGMA user_version = 7")
    old.commit()
    old.close()
    row = SqliteJournal(tmp_path).get("r1")
    assert row is not None and row.lan == () and row.started == 5.0
    assert sqlite3.connect(tmp_path / FILE).execute("PRAGMA user_version").fetchone()[0] == VERSION == 10
