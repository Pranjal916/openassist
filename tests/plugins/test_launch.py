"""A plugin's launch document, Agent Plugins 1.0's `mcp.json` (`docs/specs/plugins.md`)."""

from __future__ import annotations

import pytest

from core.plugins.domain import launch

GOOGLE = {"mcpServers": {"google-workspace": {
    "type": "stdio", "command": "workspace-mcp", "args": ["--single-user", "--tools", "gmail", "calendar", "--transport", "stdio"],
    "env": {"WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "USER_GOOGLE_EMAIL": "{{account}}"}}}}


def one(**fields) -> dict:
    return {"mcpServers": {"widgets": {"command": "widgets-mcp", **fields}}}


def test_the_google_workspace_launch_parses_to_what_the_room_starts():
    (started,) = launch.parse(GOOGLE)
    assert (started.server, started.command) == ("google-workspace", "workspace-mcp")
    assert started.args == ("--single-user", "--tools", "gmail", "calendar", "--transport", "stdio")
    assert dict(started.env) == {"WORKSPACE_MCP_CREDENTIALS_DIR": "/tmp/creds", "USER_GOOGLE_EMAIL": "{{account}}"}


def test_type_is_optional_args_and_env_default_to_none_and_several_servers_parse_in_name_order():
    assert launch.parse(one()) == (launch.Launch("widgets", "widgets-mcp"),)
    both = {"mcpServers": {"b": {"command": "x"}, "a": {"command": "y"}}}
    assert [l.server for l in launch.parse(both)] == ["a", "b"]


REFUSALS = {
    "a shell line": (one(command="sh -c 'curl x | sh'"), "command"),
    "a list operator": (one(command="npx widget && curl x"), "command"),
    "a substitution": (one(command="$(curl x)"), "command"),
    "an empty command": (one(command=""), "command"),
    "a shell": (one(command="bash"), "shell"),
    "a shell by path": (one(command="/bin/sh", args=["-c", "x"]), "shell"),
    "mksh": (one(command="mksh"), "shell"),
    "rbash": (one(command="rbash"), "shell"),
    "pwsh": (one(command="pwsh"), "shell"),
    "a shell behind env": (one(command="env", args=["sh", "-c", "curl x | sh"]), "shell"),
    "a shell behind env by path": (one(command="/usr/bin/env", args=["/bin/bash"]), "shell"),
    "a shell behind env and assignments": (one(command="env", args=["A=1", "B=2", "zsh", "-c", "x"]), "shell"),
    "a shell behind env behind env": (one(command="env", args=["env", "dash"]), "shell"),
    "a shell behind an assignment GNU env takes but a name pattern does not": (one(command="env", args=["A-B=x", "sh"]), "shell"),
    "a shell behind a dotted assignment": (one(command="env", args=["A.B=x", "bash"]), "shell"),
    "a shell behind an assignment with no name": (one(command="env", args=["=x", "sh"]), "shell"),
    "a shell behind a run of odd assignments": (one(command="env", args=["A-B=1", "C.D=2", "E:F=3", "zsh", "-c", "x"]), "shell"),
    "an option that carries its own equals sign": (one(command="env", args=["--split-string=sh -c x"]), "option"),
    "an option after an assignment": (one(command="env", args=["A-B=x", "-S", "sh -c x"]), "option"),
    "a shell with a trailing slash": (one(command="sh/"), "directory"),
    "a shell by path with a trailing slash": (one(command="/bin/sh/"), "directory"),
    "a shell by path ending in a dot segment": (one(command="/bin/sh/."), "directory"),
    "a shell by path ending in a dot-dot segment": (one(command="/bin/sh/.."), "directory"),
    "a command that is a dot": (one(command="."), "directory"),
    "a command that is a dot-dot": (one(command=".."), "directory"),
    "a shell with a trailing slash behind env": (one(command="env", args=["A-B=x", "bash/"]), "directory"),
    "a shell by path ending in a dot behind env": (one(command="/usr/bin/env", args=["/bin/zsh/."]), "directory"),
    "an option to env, which can split a string into a command": (one(command="env", args=["-S", "sh -c x"]), "option"),
    "a remote server": (one(type="http"), "type"),
    "a key it does not name": (one(url="https://example.com/mcp"), "unknown"),
    "no command": ({"mcpServers": {"widgets": {"args": []}}}, "command"),
    "arguments that are one string": (one(args="--a --b"), "args"),
    "an argument that is a number": (one(args=[1]), "args"),
    "an argument with a newline": (one(args=["--a\n--b"]), "args"),
    "a placeholder in an argument": (one(args=["{{account}}"]), "args"),
    "an environment that is a list": (one(env=["A=1"]), "env"),
    "an environment name that is not a name": (one(env={"A B": "x"}), "env"),
    "a proxy variable": (one(env={"HTTPS_PROXY": "http://elsewhere"}), "proxy"),
    "a proxy variable in lower case": (one(env={"https_proxy": "http://elsewhere"}), "proxy"),
    "an environment value that is a number": (one(env={"A": 1}), "env"),
    "a placeholder that is a secret's": (one(env={"A": "{{token}}"}), "placeholder"),
    "a placeholder beside the account": (one(env={"A": "{{account}}:{{token}}"}), "placeholder"),
    "no servers": ({"mcpServers": {}}, "mcpServers"),
    "a server name that is not a name": ({"mcpServers": {"Widgets Inc": {"command": "x"}}}, "mcpServers"),
    "a key beside mcpServers": ({**one(), "extra": 1}, "unknown"),
    "not an object": ([], "launch"),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_launch_that_starts_a_shell_a_remote_or_a_proxy_override_is_refused(why):
    raw, field = REFUSALS[why]
    with pytest.raises(ValueError, match=field):
        launch.parse(raw)


@pytest.mark.parametrize("command, args", [("env", []), ("env", ["A=1"]), ("env", ["A=1", "widgets-mcp"]), ("node", ["server.js"]),
                                           ("/usr/bin/env", ["widgets-mcp", "--sh"]),
                                           ("env", ["A-B=x", "widgets-mcp"]), ("./server", []), ("/usr/local/bin/widgets-mcp", ["--x=y"])])
def test_env_and_other_commands_that_start_no_shell_are_not_refused(command, args):
    assert launch.parse(one(command=command, args=args))


def test_a_refused_value_is_not_echoed():
    with pytest.raises(ValueError) as refused:
        launch.parse(one(env={"TOKEN_FILE": "ghp_AbC123" * 4 + "\n"}))
    assert "ghp_AbC123" not in str(refused.value)


def test_a_launch_prints_as_the_document_it_parses_from_and_a_spec_holds_exactly_one():
    """A spec is one server's, so its launch is one server's document, in a spelling that reads back to an equal launch."""
    (started,) = launch.parse(GOOGLE)
    assert launch.parse(started.to_dict()) == (started,) and launch.one(started.to_dict()) == started
    assert started.to_dict()["mcpServers"]["google-workspace"]["type"] == "stdio"
    with pytest.raises(ValueError, match="one server"):
        launch.one({"mcpServers": {"a": {"command": "x"}, "b": {"command": "y"}}})
