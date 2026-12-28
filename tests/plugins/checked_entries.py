"""The three plugins `docs/specs/plugins.md` scores by name, as checked-list entries."""

from __future__ import annotations

from typing import Any

FILESYSTEM_READS = ("read_text_file", "read_media_file", "read_multiple_files", "list_directory", "list_directory_with_sizes",
                    "directory_tree", "search_files", "get_file_info", "list_allowed_directories")
FILESYSTEM_WRITES = ("write_file", "edit_file", "create_directory", "move_file")


def _launch(server: str, command: str, *args: str) -> dict[str, Any]:
    return {"mcpServers": {server: {"type": "stdio", "command": command, "args": list(args), "env": {}}}}


def filesystem() -> dict[str, Any]:
    """Docker Hub's `mcp/filesystem` at one digest: no host, no secret, one folder, nine tools the list declares `read` and four it leaves
    to the server, which labels none of them."""
    return {
        "name": "filesystem", "tier": "low", "digest": "sha256:" + "1a" * 32,
        "block": {"version": 1, "servers": {"filesystem": {
            "image": {"kind": "oci", "ref": "mcp/filesystem", "digest": "sha256:" + "1a" * 32},
            "capabilities": {"memory": "none", "files": [{"path": "/mnt", "mode": "rw"}]},
            "tools": {name: {"direction": "read"} for name in FILESYSTEM_READS}}}},
        "launch": _launch("filesystem", "/mnt"),   # the broker joins the command to the image's Entrypoint, so it is the folder alone
        "upstream": {"repository": "modelcontextprotocol/servers", "last_release": "2026-10-14"},
    }


def google_workspace() -> dict[str, Any]:
    """`workspace-mcp` from pypi: two Google hosts, one oauth secret, and a draft and a send the list declares `send`."""
    return {
        "name": "google-workspace", "tier": "medium", "version": "2.2.1",
        "block": {"version": 1, "servers": {"google-workspace": {
            "image": {"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]},
            "hosts": ["gmail.googleapis.com", "www.googleapis.com"],
            "secrets": [{"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly", "gmail.compose"],
                         "path": "/tmp/creds/{{account}}.json",
                         "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}],
            "tools": {"draft_gmail_message": {"direction": "send", "card_requires": ["to"]},
                      "send_gmail_message": {"direction": "send"}}}}},
        "launch": _launch("google-workspace", "workspace-mcp", "--single-user", "--transport", "stdio"),
        "upstream": {"repository": "taylorwilsdon/google_workspace_mcp", "last_release": "2026-10-02"},
    }


def github() -> dict[str, Any]:
    """The GitHub server by digest: its one host, a token typed once, a send tool."""
    return {
        "name": "github", "tier": "medium", "version": "1.2.0",
        "block": {"version": 1, "servers": {"github": {
            "image": {"kind": "oci", "ref": "ghcr.io/github/github-mcp-server", "digest": "sha256:" + "2b" * 32},
            "hosts": ["api.github.com"],
            "secrets": [{"name": "github-token", "kind": "token", "var": "GITHUB_PERSONAL_ACCESS_TOKEN"}],
            "tools": {"create_issue": {"direction": "send"}}}}},
        "launch": _launch("github", "stdio"),     # the image's Entrypoint is the server, so the command is its argument alone
        "upstream": {"repository": "github/github-mcp-server", "last_release": "2026-10-20"},
    }


def tools_of(*names: str, **labels: dict[str, bool]) -> list[dict[str, Any]]:
    """A `tools/list` of tools with the given names, each carrying `labels[name]` as its annotations when given."""
    return [{"name": n, "description": f"{n}.", "inputSchema": {"type": "object"}, **({"annotations": labels[n]} if n in labels else {})}
            for n in names]


def filesystem_tools() -> list[dict[str, Any]]:
    """Thirteen tools and no annotation among them."""
    return tools_of(*FILESYSTEM_READS, *FILESYSTEM_WRITES)


def google_tools() -> list[dict[str, Any]]:
    return tools_of("search_gmail_messages", "get_gmail_message_content", "draft_gmail_message", "send_gmail_message",
                    "delete_gmail_message", search_gmail_messages={"readOnlyHint": True}, get_gmail_message_content={"readOnlyHint": True},
                    delete_gmail_message={"destructiveHint": True})


def github_tools() -> list[dict[str, Any]]:
    return tools_of("get_me", "create_issue", "search_code", get_me={"readOnlyHint": True}, search_code={"readOnlyHint": True})


ALL = {"filesystem": (filesystem, filesystem_tools), "google-workspace": (google_workspace, google_tools), "github": (github, github_tools)}
