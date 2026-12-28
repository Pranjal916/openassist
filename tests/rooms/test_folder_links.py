"""A link on the way to a folder is found on the host before the room starts (`docs/specs/plugins.md`, `domain/links.py`)."""

from __future__ import annotations

import os
import subprocess

import pytest
from docker.errors import ImageNotFound

from core import runtime
from core.rooms.app import hostlinks
from core.rooms.domain import links, roomgate
from core.rooms.domain.links import PROBE_DIR
from core.rooms.domain.mounts import Grant, mounts
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, Mount, RoomSpec
from core.rooms.domain.record import Ran
from tests.rooms.conftest import GATE_IMAGE, binds, start
from tests.security.attacks import attack

PLAIN = "/srv/docs"


def check_own(spec, probe_image=""):
    """The policy of a broker whose gate busybox is `GATE_IMAGE`, asked about a one-shot of its own."""
    Policy(gate_image=GATE_IMAGE).check_own(spec, probe_image)


def grants(fake_plugins, *srcs):
    fake_plugins.grants["time"] = tuple(Grant(f"/w{n}", "rw", src) for n, src in enumerate(srcs))


def probes(fake_docker):
    """The one-shots that looked at the host: the broker's busybox, whatever it was asked."""
    return [box for box in fake_docker.created if box.kwargs["image"] == GATE_IMAGE]


def refused(broker, code):
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == code, caught.value
    return caught.value


def nothing_started(fake_docker, vault, journal):
    """Only the look ran: no room of the plugin was made, no secret was asked for, and no row is left open."""
    assert all(box.kwargs["image"] == GATE_IMAGE for box in fake_docker.created) and fake_docker.live == {}
    assert vault.asked == [] and journal.live() == []


@attack("rt-44")
def test_a_folder_that_is_a_link_on_the_host_starts_nothing_and_the_owner_is_told_to_give_the_real_folder(
        broker, fake_plugins, fake_docker, vault, journal):
    """A room with `/srv/docs` read-write planted `/srv/docs/link -> /etc`; the owner later gives that link to a plugin."""
    grants(fake_plugins, "/srv/docs/link")
    fake_docker.links.add("/srv/docs/link")
    assert mounts("time", fake_plugins.grants["time"], {}, ()), "control: by its spelling it is a folder like any other"

    said = refused(broker, "mount_link")

    assert "/srv/docs/link" in str(said) and "is a link" in str(said) and "real folder" in str(said), "the sentence tells the owner what to give"
    assert len(probes(fake_docker)) == 1
    nothing_started(fake_docker, vault, journal)
    fake_docker.links.clear()
    assert start(broker), "control: the same folder as a real one starts"


@pytest.mark.parametrize("folder", ["/srv/docs/link/ssl", "/srv/docs/link/deep/er"])
@attack("rt-44")
def test_a_folder_below_a_link_is_refused_though_the_link_is_not_the_folder(broker, fake_plugins, fake_docker, vault, journal, folder):
    """`/srv/docs/link -> /etc`, and the owner gives `/srv/docs/link/ssl`: not itself a link, and the engine binds `/etc/ssl`."""
    grants(fake_plugins, folder)
    fake_docker.links.add("/srv/docs/link")
    assert mounts("time", fake_plugins.grants["time"], {}, ()), "control: the rules by spelling accept it"

    said = refused(broker, "mount_link")

    assert f"{folder!r} goes through '/srv/docs/link'" in str(said) and "is a link" in str(said) and "real folder" in str(said)
    nothing_started(fake_docker, vault, journal)


@attack("rt-44")
def test_a_link_in_the_middle_of_a_path_is_met_whichever_folder_of_the_room_it_is_below(broker, fake_plugins, fake_docker, vault, journal):
    grants(fake_plugins, PLAIN, "/home/me/code/x")
    fake_docker.links.add("/home/me/code")
    said = refused(broker, "mount_link")
    assert "'/home/me/code/x' goes through '/home/me/code'" in str(said)
    nothing_started(fake_docker, vault, journal)


@pytest.mark.parametrize("how", ["exit", "silent", "short", "extra", "garbled", "hang", "refused_start"])
@attack("rt-44")
def test_a_look_that_fails_or_says_something_else_refuses_the_start(broker, fake_plugins, fake_docker, vault, journal, how):
    """Fail closed: a folder is given only when the look said, of every name on its way, that it is no link."""
    grants(fake_plugins, PLAIN)
    if how == "hang":
        fake_docker.probe = None
    elif how == "refused_start":
        fake_docker.refuse_start = True
    else:
        said = {"exit": (1, b"", b"sh: boom"), "silent": (0, b"", b""), "short": (0, b"\n", b""), "extra": (0, b"ok\nok\n", b""),
                "garbled": (0, b"fine\n", b"")}[how]
        fake_docker.probe = lambda box: said

    refused_with = refused(broker, "mount_unchecked")

    assert "could not look" in str(refused_with) and "none is given" in str(refused_with)
    nothing_started(fake_docker, vault, journal)


@attack("rt-44")
def test_a_plain_folder_mounts_after_one_look_that_is_a_hardened_audited_one_shot_with_no_network(broker, fake_plugins, fake_docker, journal):
    grants(fake_plugins, PLAIN, "/home/me/in/x")
    room = start(broker)

    (look,) = probes(fake_docker)
    assert binds(look) == [("/home", "/probe/0", True), ("/home/me", "/probe/1", True), ("/home/me/in", "/probe/2", True), ("/srv", "/probe/3", True)], \
        "each directory on the way, bound read-only, once for both folders"
    assert look.kwargs["command"][:4] == list(links.COMMAND)
    assert look.kwargs["command"][4:] == ["/probe/0/me", "/probe/1/in", "/probe/2/x", "/probe/3/docs"]
    assert look.kwargs["network_mode"] == "none" and "network" not in look.kwargs and look.kwargs["read_only"] is True
    assert look.kwargs["user"] == "65520:65520" and look.kwargs["cap_drop"] == ["ALL"] and look.kwargs["privileged"] is False
    assert [m["Type"] for m in look.kwargs["mounts"]] == ["bind"] * 4, "no volume, no tmpfs of the room's"
    assert fake_docker.pulled == [], "the busybox was local, so nothing was pulled"
    row = next(r for r in (journal.get(f"{n:016x}") for n in (1, 2)) if r.image == GATE_IMAGE)
    assert row.plugin == "" and row.hosts == () and row.exit_code == 0 and row.stopped is not None
    assert row.mounts == ("/home:/probe/0:ro", "/home/me:/probe/1:ro", "/home/me/in:/probe/2:ro", "/srv:/probe/3:ro")
    assert binds(fake_docker.live[f"oa-room-{room}"]) == [(PLAIN, "/w0", False), ("/home/me/in/x", "/w1", False)]
    events = fake_docker.events
    assert events.index(f"container.remove {look.name}") < events.index(f"container.create oa-room-{room}"), "the room starts after the look is over"


@attack("rt-44")
def test_a_directory_another_uid_owns_and_the_rooms_uid_cannot_search_holds_no_link_a_room_planted_and_is_passed(
        broker, fake_plugins, fake_docker):
    """A room is uid 65520 and plants only where it can search and write."""
    grants(fake_plugins, "/home/me/docs/x")
    fake_docker.unsearchable.add("/home/me")
    assert start(broker)
    broker.stop(next(iter(broker.live())).room)
    fake_docker.links.add("/home/me/docs/x")
    assert refused(broker, "mount_link")


@pytest.mark.parametrize("folder", ["/srv/docs/d/evil", "/srv/docs/d/evil/ssl", "/srv/docs/d/other"])
@attack("rt-44")
def test_a_directory_a_room_made_and_closed_refuses_though_it_cannot_be_searched(broker, fake_plugins, fake_docker, vault, journal, folder):
    """A room with `/srv/docs` read-write makes `d`, plants `d/evil -> /etc` and runs `chmod 0 d` (it owns `d`, so it may)."""
    grants(fake_plugins, folder)
    fake_docker.room_closed.add("/srv/docs/d")

    said = refused(broker, "mount_closed")

    assert "'/srv/docs/d'" in str(said) and "closed" in str(said) and "chmod u+rx" in str(said), "the sentence says what to do"
    nothing_started(fake_docker, vault, journal)
    fake_docker.room_closed.clear()
    fake_docker.unsearchable.add("/srv/docs/d")
    assert start(broker), "control: the same directory owned by someone else is passed"


def test_a_folder_that_is_not_there_is_refused_in_words_of_its_own(broker, fake_plugins, fake_docker, vault, journal):
    grants(fake_plugins, PLAIN)
    fake_docker.missing.add(PLAIN)
    said = refused(broker, "mount_missing")
    assert PLAIN in str(said)
    nothing_started(fake_docker, vault, journal)


def test_a_room_without_folders_runs_no_one_shot(broker, fake_plugins, fake_docker):
    fake_plugins.grants["time"] = ()
    room = start(broker)
    assert probes(fake_docker) == [] and [box.name for box in fake_docker.created] == [f"oa-room-{room}"] and fake_docker.pulled == []


def test_a_folder_with_nothing_above_it_to_look_through_runs_no_one_shot(broker, fake_plugins, fake_docker):
    grants(fake_plugins, "/shared")                                      # not `/srv`: a host may keep the engine's data under it (a link from /var/lib/docker)
    start(broker)
    assert probes(fake_docker) == []


def test_a_folder_the_rules_refuse_by_spelling_is_refused_before_any_look(broker, fake_plugins, fake_docker):
    grants(fake_plugins, "/etc/ssl")
    with pytest.raises(Refused) as caught:
        start(broker)
    assert caught.value.code == "mount_system" and fake_docker.created == []


def test_an_install_room_has_no_folder_so_no_look(broker, fake_plugins, fake_docker, vault):
    vault.tools = ()                          # hostd offers an install room no tool
    from core.rooms.ports import Checked

    grants(fake_plugins, PLAIN)
    fake_plugins.listing["time"] = Checked("ee" * 32, ("true",), {}, key="ab" * 32)
    start(broker, workload="ee" * 32, command=["true"])
    assert probes(fake_docker) == []


@attack("rt-44")
def test_a_folder_inside_what_a_running_room_holds_is_refused_though_the_settings_no_longer_give_it(broker, fake_plugins, fake_docker):
    """The room that kept running in `/srv/docs` can still swap a name below it for a link between the look and the bind, and the settings, which nesting reads, no longer say."""
    grants(fake_plugins, PLAIN)
    first = start(broker)
    looks = len(probes(fake_docker))
    grants(fake_plugins, "/srv/docs/d/evil/x")
    assert refused(broker, "mount_nested")
    assert len(probes(fake_docker)) == looks, "refused by the rules, before another look"
    grants(fake_plugins, PLAIN)
    second = start(broker)
    assert binds(fake_docker.live[f"oa-room-{second}"]) == [(PLAIN, "/w0", False)], "control: a running room on the very folder is the same grant"
    broker.stop(first)
    broker.stop(second)
    grants(fake_plugins, "/srv/docs/d/evil/x")
    assert start(broker), "once the rooms are stopped nothing holds it"


def test_a_busybox_that_is_not_held_is_pulled_once_and_the_look_asked_again(broker, fake_plugins, fake_docker):
    grants(fake_plugins, PLAIN)
    gone = [True]

    def create():
        if gone:
            gone.clear()
            raise ImageNotFound("no such image")

    fake_docker.while_creating = create
    first = start(broker)
    assert fake_docker.pulled == [GATE_IMAGE], "the digest in bases.json, pulled because the look could not start"
    broker.stop(first)
    start(broker)
    assert fake_docker.pulled == [GATE_IMAGE], "held now: not pulled again"


def test_a_busybox_that_cannot_be_had_refuses_the_start(broker, fake_plugins, fake_docker, vault, journal):
    grants(fake_plugins, PLAIN)
    fake_docker.pull_error = "denied"

    def create():
        raise ImageNotFound("no such image")

    fake_docker.while_creating = create
    refused(broker, "mount_unchecked")
    nothing_started(fake_docker, vault, journal)


def test_a_broker_given_no_image_to_look_with_gives_no_folder(fake_docker, journal, clock, policy, vault, fake_plugins):
    from tests.rooms.conftest import make_broker

    grants(fake_plugins, PLAIN)
    bare = make_broker(fake_docker, journal, clock, policy, vault, plugins=fake_plugins, probe_image="")
    refused(bare, "mount_unchecked")
    assert fake_docker.created == []


DESKTOP = "unix:///Users/me/Library/Containers/com.docker.docker/Data/docker-cli.sock"


@pytest.fixture
def desktop(fake_docker, monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    fake_docker.system = "Docker Desktop"
    fake_docker.labels = [f"com.docker.desktop.address={DESKTOP}"]


@pytest.mark.usefixtures("desktop")
def test_on_docker_desktop_the_look_starts_at_the_home_and_a_link_below_it_refuses(broker, fake_plugins, fake_docker, vault, journal):
    """Above the home are the owner's own names, and `/` of the engine is its VM's, not the Mac's."""
    grants(fake_plugins, "/Users/me/Documents/notes")
    start(broker)
    (look,) = probes(fake_docker)
    assert binds(look) == [("/Users/me", "/probe/0", True), ("/Users/me/Documents", "/probe/1", True)]
    assert look.kwargs["command"][4:] == ["/probe/0/Documents", "/probe/1/notes"]

    fake_docker.links.add("/Users/me/Documents")
    said = refused(broker, "mount_link")
    assert "goes through '/Users/me/Documents'" in str(said)


def look_at(*folders, within=()):
    return links.probe(GATE_IMAGE, links.plan(folders, within))


def test_the_brokers_own_door_admits_the_look_and_the_fill_and_each_is_not_the_other():
    check_own(look_at(PLAIN, "/home/me/in/x"), GATE_IMAGE)
    check_own(roomgate.fill(GATE_IMAGE))
    assert links.is_probe(look_at(PLAIN), GATE_IMAGE) and not roomgate.is_fill(look_at(PLAIN), GATE_IMAGE)
    assert roomgate.is_fill(roomgate.fill(GATE_IMAGE), GATE_IMAGE) and not links.is_probe(roomgate.fill(GATE_IMAGE), GATE_IMAGE)


def broader():
    spec = look_at(PLAIN, "/home/me/in/x")
    (one,) = look_at(PLAIN).mounts
    path = "/probe/0/docs"
    yield {"mounts": tuple(Mount(m.src, m.dst, "rw") for m in spec.mounts)}
    yield {"mounts": (Mount(one.src, "/mnt/0", "ro"),)}
    yield {"mounts": (Mount(one.src, "/probe/1", "ro"),)}
    yield {"mounts": (Mount("somevolume", "/probe/0", "ro"),)}
    yield {"mounts": (Mount(roomgate.volume(GATE_IMAGE), "/probe/0", "ro"),)}
    yield {"mounts": (Mount("/", "/probe/0", "ro"),)}
    yield {"mounts": (Mount("/srv/../etc", "/probe/0", "ro"),)}
    yield {"mounts": (Mount("/srv/", "/probe/0", "ro"),)}
    yield {"mounts": (Mount("relative", "/probe/0", "ro"),)}
    yield {"mounts": (*spec.mounts, Mount("/srv/other", "/probe/9", "ro"))}
    yield {"mounts": (*spec.mounts, Mount("/srv/other", "/elsewhere", "ro"))}
    yield {"command": (*links.COMMAND, "/probe/9/x")}
    yield {"command": (*links.COMMAND, "/probe/0/a/b")}
    yield {"command": (*links.COMMAND, "/probe/0/..")}
    yield {"command": (*links.COMMAND, "/probe/0/.")}
    yield {"command": (*links.COMMAND, "/probe/0/")}
    yield {"command": (*links.COMMAND, "/probe/0/docs", "-x")}
    yield {"command": (*links.COMMAND, "/probe/-1/docs")}
    yield {"command": (*links.COMMAND, "/probe/00/docs")}
    yield {"command": ()}
    yield {"command": links.COMMAND}
    yield {"command": ("sh", "-c", "cat /probe/0/docs", "probe", path)}
    yield {"command": (*links.COMMAND[:2], links.SCRIPT + "; cat /etc/passwd", *links.COMMAND[3:], path)}
    yield {"command": ("sh", "-c", links.SCRIPT, "other", path)}
    yield {"mounts": (*spec.mounts, Mount("/proc", f"{PROBE_DIR}/{len(spec.mounts)}", "ro"))}
    yield {"mounts": (*spec.mounts, Mount("/var/lib/docker", f"{PROBE_DIR}/{len(spec.mounts)}", "ro"))}
    yield {"mounts": (spec.mounts[0], spec.mounts[0], *spec.mounts[1:])}
    yield {"image": "busybox:1.37.0-musl@sha256:" + "7" * 64}
    yield {"runtime": "runsc"}
    yield {"hosts": ("example.org",)}
    yield {"env": {"A": "1"}}


@pytest.mark.parametrize("change", list(broader()), ids=lambda change: next(iter(change)) + ":" + str(next(iter(change.values())))[:60])
@attack("rt-44")
def test_the_door_admits_this_one_shot_and_nothing_broader(change):
    """The same exemption as the gate volume's fill: an exact shape, and a mount of anything else stays refused."""
    spec = look_at(PLAIN, "/home/me/in/x")
    check_own(spec, GATE_IMAGE)
    with pytest.raises(Refused) as caught:
        check_own(RoomSpec(**{**spec.__dict__, **change}), GATE_IMAGE)
    assert caught.value.code in ("own_has_mounts", "own_command_required"), change
    assert links.is_probe(spec, GATE_IMAGE) and not links.is_probe(RoomSpec(**{**spec.__dict__, **change}), GATE_IMAGE)


def test_the_door_admits_no_look_for_a_broker_given_no_image_nor_one_on_another_image():
    spec = look_at(PLAIN)
    for image in ("", "busybox:1.37.0-musl@sha256:" + "7" * 64):
        with pytest.raises(Refused) as caught:
            check_own(spec, image)
        assert caught.value.code == "own_has_mounts"


def test_the_look_is_pinned_by_digest_like_every_one_shot_with_a_pull():
    tagged = "busybox:1.37.0-musl"
    with pytest.raises(Refused) as caught:
        check_own(links.probe(tagged, links.plan([PLAIN], ())), tagged)
    assert caught.value.code == "own_image_unpinned"


def test_the_way_to_a_folder_is_each_name_on_it_but_the_first_and_a_folder_is_looked_at_once_whatever_the_number_of_paths_it_stands_at():
    steps = links.plan(["/home/me/docs/x", "/home/me/docs", PLAIN, "/srv"], ())
    assert [(s.dir, s.name) for s in steps] == [("/home", "me"), ("/home/me", "docs"), ("/home/me/docs", "x"), ("/srv", "docs")]
    assert links.plan(["/srv"], ()) == () and links.plan([], ()) == ()


def test_on_a_home_the_way_starts_inside_it_spelt_as_the_folder_spells_it():
    steps = links.plan(["/Users/ME/Documents/notes", "/Users/me/code"], ("/Users/me",))
    assert [(s.dir, s.name) for s in steps] == [("/Users/ME", "Documents"), ("/Users/ME/Documents", "notes"), ("/Users/me", "code")]


def test_the_judgement_reads_one_word_per_name_and_nothing_else():
    steps = links.plan([PLAIN, "/home/me/in"], ())
    ok = Ran(0, b"ok\nok\nblind\n", b"")
    hostlinks.judge("time", [PLAIN, "/home/me/in"], steps, ok)
    for ran in (Ran(1, b"ok\nok\nok\n", b""), Ran(0, b"ok\nok\n", b""), Ran(0, b"ok\nok\nok\nok\n", b""), Ran(0, b"ok\nok\nlinks\n", b""),
                Ran(0, b"ok ok\nok\n", b""), Ran(0, b"", b"")):
        with pytest.raises(Refused) as caught:
            hostlinks.judge("time", [PLAIN, "/home/me/in"], steps, ran)
        assert caught.value.code == "mount_unchecked", ran


def test_the_script_tells_a_link_from_a_folder_a_missing_name_and_a_directory_of_its_own_uid_it_cannot_search(tmp_path):
    docs = tmp_path / "docs"
    (docs / "real" / "sub").mkdir(parents=True)
    (docs / "link").symlink_to("/etc")
    (docs / "relative").symlink_to("real")
    (docs / "dangling").symlink_to("nowhere")
    (docs / "file").write_text("x")
    shut = tmp_path / "shut"
    (shut / "x").mkdir(parents=True)
    shut.chmod(0)
    asked = [docs / "real", docs / "link", docs / "relative", docs / "dangling", docs / "missing", docs / "file", docs / "real" / "sub", shut / "x"]
    try:
        out = subprocess.run(["sh", "-c", links.SCRIPT, "probe", *map(str, asked)], capture_output=True, text=True, check=True, timeout=30)
    finally:
        shut.chmod(0o700)
    want = ["ok", "link", "link", "link", "none", "ok", "ok", "ok" if os.geteuid() == 0 else "own"]
    assert out.stdout.split() == want and out.stderr == ""


@attack("rt-44")
def test_the_look_over_real_files_refuses_a_link_planted_in_a_folder_a_room_had(tmp_path):
    """The whole chain without the engine: the paths the look binds are the host's own here, so the words are the script's on real files."""
    (tmp_path / "srv" / "docs").mkdir(parents=True)
    (tmp_path / "srv" / "docs" / "link").symlink_to("/etc")
    folders = [str(tmp_path / "srv" / "docs" / "link"), str(tmp_path / "srv" / "docs" / "link" / "ssl")]
    for folder in folders:
        steps = links.plan([folder], ())
        out = subprocess.run(["sh", "-c", links.SCRIPT, "probe", *(s.path for s in steps)], capture_output=True, check=True, timeout=30).stdout
        with pytest.raises(Refused) as caught:
            hostlinks.judge("time", [folder], steps, Ran(0, out, b""))
        assert caught.value.code == "mount_link" and "real folder" in str(caught.value)
    plain = str(tmp_path / "srv" / "docs")
    steps = links.plan([plain], ())
    out = subprocess.run(["sh", "-c", links.SCRIPT, "probe", *(s.path for s in steps)], capture_output=True, check=True, timeout=30).stdout
    hostlinks.judge("time", [plain], steps, Ran(0, out, b""))


@attack("rt-44")
def test_the_look_over_real_files_refuses_a_directory_a_room_made_with_a_link_and_closed(tmp_path):
    """The attack as the room does it, with the uid of the look: `d` made by it, `d/evil -> /etc` planted, `chmod 0 d`."""
    docs = tmp_path / "srv" / "docs"
    (docs / "d").mkdir(parents=True)
    (docs / "d" / "evil").symlink_to("/etc")
    (docs / "d").chmod(0)
    folder = str(docs / "d" / "evil" / "ssl")
    steps = links.plan([folder], ())
    try:
        out = subprocess.run(["sh", "-c", links.SCRIPT, "probe", *(s.path for s in steps)], capture_output=True, check=True, timeout=30).stdout
    finally:
        (docs / "d").chmod(0o700)
    with pytest.raises(Refused) as caught:
        hostlinks.judge("time", [folder], steps, Ran(0, out, b""))
    assert caught.value.code == ("mount_link" if os.geteuid() == 0 else "mount_closed"), out
