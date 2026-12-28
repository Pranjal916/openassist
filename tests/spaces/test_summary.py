"""What a space says of itself in numbers (`core/spaces/app/summary.py`): one count for Today's row, the Spaces card and a space's own page, an alert being a failed or stale block."""

from __future__ import annotations

from core.spaces.app.summary import latest_says, summarise


def rule(rid: str, state: str, *, plugin: str = "widgets", at: int | None = None, text: str | None = None) -> dict:
    return {"id": rid, "plugin": plugin, "tool": "t", "every": "15m", "state": state, "says": "", "at": at, "tried": at, "data": {"text": text} if text is not None else None}


def block(bid: str, **kw) -> dict:
    return {"id": bid, "columns": [], "today": False, **kw}


def body(blocks: list[dict], watch: list[dict], **more) -> dict:
    return {"name": "desk", "blocks": blocks, "watch": watch, **more}


def test_an_alert_is_a_failed_or_stale_block_and_every_state_is_counted_by_the_block_that_draws_it():
    got = summarise(body(
        [block("a", **{"from": "r1"}), block("b", **{"from": "r2"}), block("c", **{"from": "r3"}), block("d", **{"from": "r4"}), block("e", **{"from": "r5"}), block("f", feed="chats")],
        [rule("r1", "ready"), rule("r2", "stale"), rule("r3", "failed"), rule("r4", "waiting"), rule("r5", "off")],
        feeds={"f": {"state": "failed", "says": "", "note": "", "at": None, "data": None}}))
    assert got["widgets"] == 6
    assert got["states"] == {"ready": 1, "stale": 1, "failed": 2, "waiting": 1, "off": 1}
    assert got["alerts"] == 3, "the stale one, the failed rule and the failed feed"


def test_two_blocks_of_one_failing_rule_are_two_alerts_and_a_rule_no_block_reads_is_none():
    got = summarise(body([block("a", **{"from": "r1"}), block("b", **{"from": "r1"})], [rule("r1", "failed"), rule("lonely", "failed")]))
    assert got["alerts"] == 2 and got["widgets"] == 2


def test_a_block_the_owner_hid_or_that_waits_on_a_plugin_not_built_is_not_counted():
    got = summarise(body([block("a", **{"from": "r1"}), block("hidden", **{"from": "r2"}), block("later", waits={"on": "x", "says": "y"})],
                         [rule("r1", "ready"), rule("r2", "failed")]), hidden=["hidden"])
    assert got["widgets"] == 1 and got["alerts"] == 0 and got["states"] == {"ready": 1}


def test_a_block_of_a_plugin_that_is_not_installed_is_left_out_of_every_number_and_the_plugin_is_named():
    got = summarise(body([block("a", **{"from": "r1"}), block("b", **{"from": "r2"})], [rule("r1", "ready"), rule("r2", "off", plugin="proxmox")], missing=["proxmox"]))
    assert got["widgets"] == 1 and got["states"] == {"ready": 1} and got["unfed"] == ["proxmox"]


def test_a_block_of_the_file_index_is_a_widget_with_no_state():
    got = summarise(body([block("files", feed="documents")], []))
    assert got["widgets"] == 1 and got["states"] == {} and got["alerts"] == 0


def test_a_space_with_nothing_in_it_says_nothing():
    assert summarise(body([], [])) == {"widgets": 0, "states": {}, "alerts": 0, "says": None, "unfed": []}


def says(text: str) -> str | None:
    return latest_says([rule("r", "ready", at=1, text=text)])


def test_what_a_space_says_is_a_sentence_with_the_markdown_a_tool_wrote_it_in_left_out():
    assert says("# Cluster resources (6)\n\n- [qemu] **apps** (vmid 100)") == "Cluster resources (6)"
    assert says("## Recent tasks (25)") == "Recent tasks (25)"
    assert says("- **apps** is `running`, see [the page](https://example.test/a)") == "apps is running, see the page"
    assert says("> *nas-backup* is 94% full") == "nas-backup is 94% full"
    assert says("1. read_file and write_file") == "read_file and write_file"


def test_it_takes_off_a_pair_of_marks_and_nothing_else_so_a_lone_star_is_a_star():
    assert says("2 * 3 hosts") == "2 * 3 hosts"
    assert says("2 * 3 * 4 hosts") == "2 * 3 * 4 hosts"
    assert says("**3** hosts, *2* down, _1_ stopped") == "3 hosts, 2 down, 1 stopped"
    assert says("5 * 2 = 10 and **bold**") == "5 * 2 = 10 and bold"
    assert says("nas-backup 94% full") == "nas-backup 94% full"
    assert says("pve_cluster_resources answered in 2 s") == "pve_cluster_resources answered in 2 s"


def test_it_is_cut_at_a_line_and_only_a_fresh_read_in_words_is_news():
    assert says("x" * 120) == "x" * 99 + "…"
    assert latest_says([rule("r", "stale", at=1, text="old news")]) is None
    assert latest_says([rule("r", "ready", at=1)]) is None, "a read that answered in fields has no sentence"
    assert latest_says([rule("a", "ready", at=1, text="older"), rule("b", "ready", at=2, text="newer")]) == "newer"
    assert latest_says([rule("a", "ready", at=1, text="older"), rule("b", "ready", at=2, text="\n\n")]) == "older", "a newer read with no words is passed over"
