"""`pack` ships no credential and never its own output."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from core.cli import plugins as cli
from core.cli import plugins_author as author

ROOT = Path(__file__).resolve().parents[2] / "examples"


def run(action: str, target: str, **more: object) -> int:
    return cli._cmd_plugins(argparse.Namespace(**{"action": action, "target": target, "out": None, "folder": None, "mode": None, "yes": False,
                                                  "json": False, "allow_file": None, **more}))


@pytest.fixture
def folder(tmp_path):
    copy = tmp_path / "pkg"
    shutil.copytree(ROOT / "hello-skill", copy)
    return copy


def _filler(n: int) -> str:
    return "".join("Q7m" for _ in range(n))[:n]


#: What a file's text may not hold, each made here and never written out whole in this file.
HELD = {
    "a private key": "-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----\n" + _filler(64) + "\n",
    "a token-shaped value": "use " + "gh" + "p_" + _filler(36) + " to call it\n",
    "a credential set by name": "DEPLOY_" + "API_" + "TOKEN" + "=" + _filler(24) + "\n",
}


@pytest.mark.parametrize("what", sorted(HELD))
def test_pack_refuses_a_file_whose_text_looks_like_a_credential_naming_the_file_and_line_and_never_the_value(what, folder, tmp_path, capsys):
    value = HELD[what]
    (folder / "skills" / "greet" / "notes.md").write_text("# Notes\n\n" + value)
    assert run("pack", str(folder), out=str(tmp_path / "dist")) == 1 and not (tmp_path / "dist").exists()
    said = capsys.readouterr()
    assert f"skills/greet/notes.md: line 3: holds what looks like {what}, which pack never ships" in said.out
    assert _filler(24) not in said.out + said.err, "the value is never printed"
    assert any(p.file == "skills/greet/notes.md" for p in author.collect(folder).refused)


@pytest.mark.parametrize("path", ["skills/greet/openassist.db", "skills/greet/agent.sqlite3", "io.openassist/vault.json", "skills/greet/token.txt",
                                  "skills/greet/client_secret_web.json", "skills/greet/netrc", "skills/greet/backup.age"])
def test_pack_refuses_the_products_data_a_vault_or_a_token_file_by_name(path, folder, tmp_path, capsys):
    (folder / path).write_text("x")
    assert run("pack", str(folder), out=str(tmp_path)) == 1 and list(tmp_path.glob("*.tgz")) == []
    assert f"{path}: (file): has the name of a key, a secret, a database or a dependency folder" in capsys.readouterr().out


def test_allow_file_ships_one_named_file_and_says_so_loudly(folder, tmp_path, capsys):
    (folder / "skills" / "greet" / "notes.md").write_text(HELD["a credential set by name"])
    (folder / "skills" / "greet" / "token.txt").write_text("not a token: a list of word tokens")
    assert run("pack", str(folder), out=str(tmp_path), allow_file=["skills/greet/notes.md"]) == 1, "each file is named on its own"
    capsys.readouterr()
    assert run("pack", str(folder), out=str(tmp_path), allow_file=["skills/greet/notes.md", "./skills/greet/token.txt"]) == 0
    said = capsys.readouterr().out
    assert "SHIPPING skills/greet/notes.md ALTHOUGH IT LOOKS LIKE A CREDENTIAL" in said and "SHIPPING skills/greet/token.txt" in said
    with tarfile.open(next(tmp_path.glob("*.tgz"))) as tar:
        assert {"skills/greet/notes.md", "skills/greet/token.txt"} <= set(tar.getnames())


def test_allow_file_never_ships_a_link_or_an_archive(folder, tmp_path):
    (folder / "skills" / "greet" / "old.tgz").write_bytes(b"\x1f\x8b")
    (folder / "skills" / "greet" / "away.md").symlink_to(folder / "README.md")
    got = author.collect(folder, ["skills/greet/old.tgz", "skills/greet/away.md"])
    assert sorted(p.file for p in got.refused) == ["skills/greet/away.md", "skills/greet/old.tgz"] and got.allowed == ()


def test_pack_honours_ignore_files_and_never_ships_or_refuses_them(folder, tmp_path, capsys):
    (folder / ".gitignore").write_text("# build output\n*.log\n/skills/greet/cache/\n!skills/greet/debug.log\n")
    (folder / "skills" / "greet" / ".packignore").write_text("draft-*.md\n")
    (folder / "skills" / "greet" / "cache").mkdir()
    (folder / "skills" / "greet" / "cache" / "answers.json").write_text("{}")
    (folder / "skills" / "greet" / "debug.log").write_text("x")
    (folder / "skills" / "greet" / "draft-2.md").write_text("x")
    (folder / "skills" / "greet" / "kept.md").write_text("kept")
    got = author.collect(folder)
    assert got.refused == ()
    assert sorted(got.files) == ["README.md", "io.openassist/permissions.json", "mcp.json", "plugin.json", "skills/greet/SKILL.md",
                                 "skills/greet/kept.md"]
    assert {"skills/greet/cache/answers.json", "skills/greet/debug.log", "skills/greet/draft-2.md", "skills/greet/.packignore"} <= set(got.left_out)
    assert run("pack", str(folder), out=str(tmp_path)) == 0 and "an ignore file names them" in capsys.readouterr().out


def test_an_ignore_file_in_one_folder_leaves_nothing_out_of_another(folder):
    (folder / "skills" / "other").mkdir()
    (folder / "skills" / "other" / "SKILL.md").write_text("---\nname: other\ndescription: Another skill for the test.\n---\nBody.\n")
    (folder / "skills" / "greet" / ".gitignore").write_text("SKILL.md\n")
    got = author.collect(folder)
    assert "skills/other/SKILL.md" in got.files and "skills/greet/SKILL.md" not in got.files


def test_pack_refuses_an_out_folder_the_next_pack_would_take(folder, tmp_path, capsys):
    for inside in ("skills", "skills/greet", "io.openassist"):
        assert run("pack", str(folder), out=str(folder / inside)) == 1
        assert "Not packed: --out" in capsys.readouterr().out
    assert list(folder.rglob("*.tgz")) == []


def test_a_previous_output_under_the_formats_paths_refuses_the_pack_and_is_never_shipped(folder, tmp_path, capsys):
    assert run("pack", str(folder), out=str(tmp_path)) == 0
    shutil.copy(next(tmp_path.glob("*.tgz")), folder / "skills" / "greet" / "hello-skill-0.1.0.tgz")
    capsys.readouterr()
    assert run("pack", str(folder), out=str(tmp_path / "again")) == 1
    assert "skills/greet/hello-skill-0.1.0.tgz: (file): is an archive, which pack never ships" in capsys.readouterr().out


def test_packing_in_the_folder_twice_gives_the_same_bytes(folder, monkeypatch, capsys):
    monkeypatch.chdir(folder)
    assert run("pack", ".") == 0
    first = (folder / "hello-skill-0.1.0.tgz").read_bytes()
    assert run("pack", ".") == 0
    assert (folder / "hello-skill-0.1.0.tgz").read_bytes() == first
    assert run("pack", str(folder)) == 0 and hashlib.sha256((folder / "hello-skill-0.1.0.tgz").read_bytes()).digest() == hashlib.sha256(first).digest()


def test_the_tarball_holds_sorted_relative_files_and_no_parent_or_absolute_entry(folder, tmp_path):
    (folder / "skills" / "a-first").mkdir()
    (folder / "skills" / "a-first" / "SKILL.md").write_text("---\nname: a-first\ndescription: Sorts first in the tarball.\n---\nBody.\n")
    assert run("pack", str(folder), out=str(tmp_path)) == 0
    raw = next(tmp_path.glob("*.tgz")).read_bytes()
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        members = tar.getmembers()
    names = [m.name for m in members]
    assert names == sorted(names) and all(m.isfile() for m in members)
    assert not any(n.startswith("/") or ".." in n.split("/") or n.startswith("./") for n in names)


EQ, KEY = "=", "KEY"
#: A name that starts with the credential's word, in every spelling a file sets one.
BY_NAME = {
    "PASSWORD=": "PASSWORD" + EQ + _filler(24),
    "TOKEN=": "TOKEN" + EQ + _filler(24),
    "SECRET=": "SECRET" + EQ + _filler(24),
    "API_KEY=": "API_" + KEY + EQ + _filler(24),
    "SECRET_KEY=": "SECRET_" + KEY + EQ + _filler(24),
    "export API_KEY=": "export API_" + KEY + EQ + _filler(24),
    "password = quoted": "password = \"" + _filler(16) + "\"",
    "AWS secret access key": "AWS_SECRET_ACCESS_" + KEY + EQ + _filler(40),
    "json api_key": '{"api_' + 'key": "' + _filler(32) + '"}',
    "json env": '{"env": {"NOTION_API_' + KEY + '": "' + _filler(40) + '"}}',
    "yaml password": "db:\n  password: " + _filler(20),
    "yaml list item": "- api_" + "token: " + _filler(20),
}
SHAPES = {
    "a password in an address": "DATABASE_URL" + EQ + "postgres://app:" + _filler(16) + "@db.example.org/app",
    "a bearer token": "Authorization: Bear" + "er " + _filler(40),
    "hf_": "use " + "hf" + "_" + _filler(34),
    "npm_": "//registry.example.org/:_auth" + "Token" + EQ + "npm" + "_" + _filler(36),
    "base64 PEM": "client-key-data: " + base64.b64encode(("-----BEGIN " + "EC PRIVATE" + " KEY-----\n" + _filler(64)).encode()).decode(),
    "PuTTY": "PuTTY-User-" + "Key-File-2: ssh-rsa\nPrivate-Lines: 14\n" + _filler(64),
}


@pytest.mark.parametrize("case", sorted(BY_NAME))
def test_a_credential_set_by_name_is_held_whatever_word_the_name_starts_with(case, folder):
    (folder / "skills" / "greet" / "notes.md").write_text("# Notes\n" + BY_NAME[case] + "\n")
    assert [p.file for p in author.collect(folder).refused] == ["skills/greet/notes.md"]


@pytest.mark.parametrize("case", sorted(SHAPES))
def test_each_shape_of_a_credential_is_held(case, folder):
    (folder / "skills" / "greet" / "notes.md").write_text(SHAPES[case] + "\n")
    assert [p.file for p in author.collect(folder).refused] == ["skills/greet/notes.md"]


def test_a_private_key_in_a_utf16_file_is_held(folder):
    (folder / "skills" / "greet" / "notes.md").write_bytes(("-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----\n" + _filler(64)).encode("utf-16"))
    assert [p.file for p in author.collect(folder).refused] == ["skills/greet/notes.md"]


#: Ordinary files a check that fires would teach authors to pass --allow-file for: each ships without it.
ORDINARY = {
    "code reads it from the environment": "import os\ndb_password = os.environ[\"DB_PASSWORD\"]\nopenai_api_key = os.getenv(\"OPENAI_API_KEY\")\n",
    "code reads it from an answer": "access_token = response.json()[\"access_token\"]\n",
    "code counts tokens": "num_tokens = len(tokens)\nmax_tokens = 16384\nuse_tokenizer=bert-base-uncased\n",
    "a README placeholder": "GITHUB_TOKEN=your-token-here\nMY_API_KEY=<your key>\nMY_API_KEY=xxxxxxxxxxxx\nPASSWORD=changeme\n",
    "a shell reading a file": "API_TOKEN=$(cat ~/.token)\n",
    "names about a credential": "secret_name=my-app-secret-store\ntoken_endpoint=https://auth.example.org/oauth/token\n",
    "a form field": "password_field = forms.CharField(widget=PasswordInput)\n",
    "an index and a css class": "CREATE INDEX pk_customer_orders_id ON orders (id);\n.sk-spinner-container-large { display: none }\n",
    "prose": "Password: the one you chose when you set the account up.\n",
}


@pytest.mark.parametrize("case", sorted(ORDINARY))
def test_an_ordinary_file_ships_without_allow_file(case, folder):
    (folder / "skills" / "greet" / "helper.py").write_text(ORDINARY[case])
    got = author.collect(folder)
    assert got.refused == () and "skills/greet/helper.py" in got.files


@pytest.mark.parametrize("name", ["token.pickle", "vault.txt", "AuthKey_X1.p8", "deploy.ppk", "terraform.tfstate", "prod.tfvars", "kubeconfig",
                                  "backup.zip", "dump.sql", "cookies.txt"])
def test_more_names_that_hold_credentials_or_state_are_refused(name, folder):
    (folder / "skills" / "greet" / name).write_text("x")
    assert [p.file for p in author.collect(folder).refused] == [f"skills/greet/{name}"]


def test_a_hard_link_is_refused_as_a_link_is(folder, tmp_path):
    outside = tmp_path / "private.md"
    outside.write_text("the author's own notes")
    os.link(outside, folder / "skills" / "greet" / "hard.md")
    got = author.collect(folder, ["skills/greet/hard.md"])
    assert [p.file for p in got.refused] == ["skills/greet/hard.md"] and "hard link" in got.refused[0].what


def _launch(folder: Path, **server: object) -> None:
    doc = json.loads((folder / "mcp.json").read_text())
    name = next(iter(doc["mcpServers"]))
    doc["mcpServers"][name].update(server)
    (folder / "mcp.json").write_text(json.dumps(doc, indent=2))


@pytest.mark.parametrize("var", ["BRAVE_API_" + KEY, "API_" + KEY, "NOTION_" + "TOKEN", "dbPassword"])
def test_a_credential_typed_into_mcp_json_env_is_refused_even_with_allow_file_and_permissions_json_is_named(var, folder, tmp_path, capsys):
    _launch(folder, env={var: _filler(40)})
    assert run("pack", str(folder), out=str(tmp_path), allow_file=["mcp.json"]) == 1 and list(tmp_path.glob("*.tgz")) == []
    said = capsys.readouterr().out
    assert "mcp.json: mcpServers." in said and f"env.{var}: types in a value for {var}" in said
    assert f"declare a secret with var {var} in io.openassist/permissions.json" in said and _filler(40) not in said


def test_a_credential_flag_in_mcp_json_args_is_refused_and_a_plain_setting_is_not(folder):
    _launch(folder, args=["--api-" + "key=" + _filler(30)])
    assert [p.field for p in author.collect(folder).refused if p.file == "mcp.json"]
    _launch(folder, args=["--token", _filler(30)])
    assert [p.field for p in author.collect(folder).refused if p.file == "mcp.json"]
    _launch(folder, args=["--port", "8080"], env={"LOG_LEVEL": "debug", "API_" + KEY: ""})
    assert not [p for p in author.collect(folder).refused if p.file == "mcp.json"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_inside_a_git_work_tree_every_rule_git_reads_leaves_its_file_out(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "hello-skill", repo / "packages" / "hello")
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text("drafts/\n*.local.md\n")
    (repo / ".git" / "info" / "exclude").write_text("scratch.md\n")
    (tmp_path / "global-ignore").write_text("*.private.md\n")
    _git(repo, "config", "core.excludesFile", str(tmp_path / "global-ignore"))
    pkg = repo / "packages" / "hello"
    names = ["skills/greet/drafts/plan.md", "skills/greet/notes.local.md", "skills/greet/scratch.md", "skills/greet/me.private.md"]
    for name in names:
        (pkg / name).parent.mkdir(parents=True, exist_ok=True)
        (pkg / name).write_text("x")
    (pkg / "skills" / "greet" / "drafts" / ".env").write_text("x")
    got = author.collect(pkg)
    assert not set(names) & set(got.files) and got.refused == ()
    assert set(names) - {"skills/greet/drafts/plan.md"} <= set(got.left_out)


@pytest.mark.parametrize("rules, path", [
    ("\ufeffdrafts/\n", "skills/greet/drafts/plan.md"),
    ("\\!important.md\n", "skills/greet/!important.md"),
    ("\\#notes.md\n", "skills/greet/#notes.md"),
    ("**/greet/**/b.md\n", "skills/greet/b.md"),
    ("Drafts/\n", "skills/greet/drafts/plan.md"),
    ("draft[0-9].md\n", "skills/greet/draft1.md"),
], ids=["a BOM", "an escaped bang", "an escaped hash", "a double star at zero depth", "another case", "a class"])
def test_outside_git_the_hand_read_rules_leave_out_at_least_what_git_would(rules, path, folder):
    (folder / ".gitignore").write_text(rules, encoding="utf-8")
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text("x")
    got = author.collect(folder)
    assert path not in got.files and got.refused == ()


def test_pack_says_its_check_is_a_net_and_lists_every_file_first(folder, tmp_path, capsys):
    assert run("pack", str(folder), out=str(tmp_path)) == 0
    said = capsys.readouterr().out
    assert said.index("Packing:") < said.index("a net, not a guarantee") < said.index("wrote ")


def _jwt() -> str:
    part = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"sub": _filler(12), "iat": 1700000000}).encode()).decode().rstrip("=")
    return ".".join((part, body, _filler(43)))


PASS, TOK = "PASS", "TOK"
#: Each a credential set in a shape the net missed: none of them is held by master's packcheck.
MISSED = {
    "a digit-suffixed name": "api_" + KEY.lower() + "2" + EQ + _filler(24),
    "a short value": PASS + "WORD" + EQ + "hunt" + "3r7",
    "a lowercase-only value": PASS + "WORD" + EQ + "qwmzrtplkvbnhgfdsjcya",
    "a quoted passphrase": "db_" + PASS.lower() + "word = \"correct horse battery staple\"",
    "an unquoted jwt": "SESSION_" + TOK + "EN" + EQ + _jwt(),
    "a jwt under any name": "cookie = " + _jwt(),
    "a single-quoted mapping": "client = Client(**{'api_" + KEY.lower() + "': '" + _filler(24) + "'})",
    "a yaml block scalar": "db:\n  " + PASS.lower() + "word: |\n    " + _filler(20),
    "a folded yaml block scalar": "- api_" + TOK.lower() + "en: >-\n    " + _filler(20),
    "a js const": "const API_" + KEY + " = \"" + _filler(24) + "\";",
    "a go short declaration": "func main() {\n\tapiKey := \"" + _filler(24) + "\"\n}",
    "a python keyword argument": "client = Client(" + TOK.lower() + "en=\"" + _filler(24) + "\")",
    "docker -e": "docker run --rm -e API_" + KEY + EQ + _filler(24) + " example/image",
}


@pytest.mark.parametrize("case", sorted(MISSED))
def test_a_credential_in_a_shape_the_net_missed_is_held(case, folder):
    (folder / "skills" / "greet" / "notes.md").write_text("# Notes\n" + MISSED[case] + "\n")
    assert [p.file for p in author.collect(folder).refused] == ["skills/greet/notes.md"]


#: Ordinary lines in the shapes the net now reads, which still ship.
STILL_ORDINARY = {
    "type hints": "class Settings:\n    " + TOK.lower() + "en: str\n    api_" + KEY.lower() + ": SecretStr\n",
    "defaults and words": PASS.lower() + "word=None\n" + TOK.lower() + "en=DEFAULT_" + TOK + "EN\nauth: oauth2\n",
    "a sort key": "items.sort(key=lambda x: x[0])\nsorted(rows, key=itemgetter(1))\n",
    "a config about a credential": "password_encryption = scram-sha-256\n" + PASS + "WORD_HASH=$2b$12$" + _filler(20) + "\n",
    "a reference in a block scalar": "api_" + TOK.lower() + "en: |\n  ${API_" + TOK + "EN}\n",
    "an env reference": "docker run -e API_" + KEY + "=$API_" + KEY + " -e LOG_LEVEL=debug example/image\n",
    "a locale string": "{\"" + TOK.lower() + "enExpired\": \"Your session ended, sign in again\", \"" + PASS.lower() + "word\": \"Password\"}\n",
    "a label": "<input type=\"" + PASS.lower() + "word\" name=\"pwd\" aria-label=\"Your password\">\n",
    "a path": PASS + "WORD_FILE=/run/secrets/db\nPWD=/usr/local/bin\n",
}


@pytest.mark.parametrize("case", sorted(STILL_ORDINARY))
def test_an_ordinary_line_in_a_newly_read_shape_still_ships(case, folder):
    (folder / "skills" / "greet" / "helper.py").write_text(STILL_ORDINARY[case])
    got = author.collect(folder)
    assert got.refused == () and "skills/greet/helper.py" in got.files


@pytest.mark.parametrize("name, body", [
    ("notes.txt.gz", lambda: gzip.compress(("API_" + KEY + EQ + _filler(24) + "\n").encode())),
    ("backup.bin", lambda: _zipped({"notes.txt": "API_" + KEY + EQ + _filler(24)})),
    ("data", lambda: _zipped({"a.txt": "nothing to see"})),
])
def test_an_archive_is_known_by_its_bytes_whatever_its_name_and_allow_file_never_ships_it(name, body, folder):
    (folder / "skills" / "greet" / name).write_bytes(body())
    for allow in ((), (f"skills/greet/{name}",)):
        got = author.collect(folder, allow)
        assert [p.file for p in got.refused] == [f"skills/greet/{name}"] and "by its first bytes" in got.refused[0].what


def _zipped(members: dict[str, str]) -> bytes:
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as zipped:
        for member, text in members.items():
            zipped.writestr(member, text)
    return raw.getvalue()


def test_a_document_that_is_a_zip_ships_and_its_members_are_read(folder):
    (folder / "skills" / "greet" / "template.docx").write_bytes(_zipped({"word/document.xml": "<w:t>Dear customer</w:t>"}))
    got = author.collect(folder)
    assert got.refused == () and "skills/greet/template.docx" in got.files
    (folder / "skills" / "greet" / "template.docx").write_bytes(_zipped({"word/document.xml": "<w:t>" + HELD["a token-shaped value"] + "</w:t>"}))
    assert [(p.file, p.field) for p in author.collect(folder).refused] == [("skills/greet/template.docx", "word/document.xml: line 1")]


def test_allow_file_on_mcp_json_still_refuses_a_token_under_an_ordinary_name(folder, tmp_path, capsys):
    token = "sk-" + "live-" + _filler(32)
    _launch(folder, env={"DATA": token})
    assert run("pack", str(folder), out=str(tmp_path), allow_file=["mcp.json"]) == 1 and list(tmp_path.glob("*.tgz")) == []
    said = capsys.readouterr().out
    assert "env.DATA: holds what looks like a token-shaped value for DATA" in said and token not in said
    _launch(folder, env={}, args=["--data", token])
    assert [p.file for p in author.collect(folder, ["mcp.json"]).refused] == ["mcp.json"]


@pytest.mark.parametrize("value", ["${API_" + KEY + "}", "$API_" + KEY, ""])
def test_a_credential_name_in_mcp_json_may_be_set_to_a_reference(value, folder):
    _launch(folder, env={"API_" + KEY: value}, args=["--api-" + "key", value or "${X}", "API_" + KEY + "=" + (value or "$X")])
    got = author.collect(folder)
    assert got.refused == () and "mcp.json" in got.files


def test_a_positional_name_value_in_a_one_line_mcp_json_is_held(folder):
    doc = json.loads((folder / "mcp.json").read_text())
    name = next(iter(doc["mcpServers"]))
    doc["mcpServers"][name]["args"] = ["run", "-e", "API_" + KEY + EQ + _filler(24), "example/image"]
    (folder / "mcp.json").write_text(json.dumps(doc))
    got = author.collect(folder)
    assert [(p.file, p.field) for p in got.refused] == [("mcp.json", f"mcpServers.{name}.args")]
    assert [p.file for p in author.collect(folder, ["mcp.json"]).refused] == ["mcp.json"], "--allow-file never ships an mcp.json value"


def _built(folder: Path) -> bytes:
    from core.plugins.domain import tarball
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    return tarball.pack(files)


@pytest.mark.parametrize("where", ["mcp.json env", "a skill's file", "a gzipped skill file"])
def test_validate_and_pin_hold_a_hand_built_tarball_to_the_net(where, folder, tmp_path, monkeypatch, capsys):
    clean = tmp_path / "clean.tgz"
    clean.write_bytes(_built(folder))
    assert run("validate", str(clean)) == 0, "a clean tarball still validates"
    if where == "mcp.json env":
        _launch(folder, env={"DATA": "gh" + "p_" + _filler(36)})
    elif where == "a skill's file":
        (folder / "skills" / "greet" / "notes.md").write_text(HELD["a credential set by name"])
    else:
        (folder / "skills" / "greet" / "notes.txt.gz").write_bytes(gzip.compress(HELD["a credential set by name"].encode()))
    data = _built(folder)
    (tmp_path / "hand.tgz").write_bytes(data)
    capsys.readouterr()
    assert run("validate", str(tmp_path / "hand.tgz")) == 1
    assert _filler(24) not in capsys.readouterr().out
    monkeypatch.setattr(author, "_download", lambda url: data)
    assert run("pin", "https://example.org/hand.tgz") == 1
    said = capsys.readouterr().out
    assert "The source line the owner adds" not in said and ("mcp.json" in said or "skills/greet/notes" in said)


def test_pin_reads_only_the_files_the_format_defines(folder, monkeypatch, capsys):
    from core.plugins.domain import tarball
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    data = tarball.pack({**files, ".gitignore": b"dist/\n", ".github/workflows/ci.yml": b"on: push\n", "src/config.py": b"x = 1\n"})
    monkeypatch.setattr(author, "_download", lambda url: data)
    assert run("pin", "https://example.org/tag.tgz") == 0


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_pack_says_so_when_git_could_not_say_what_it_ignores(folder, tmp_path, monkeypatch, capsys):
    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 30)

    monkeypatch.setattr(author.packcheck.subprocess, "run", slow)
    assert author.collect(folder).git_unread.startswith("git took over")
    assert run("pack", str(folder), out=str(tmp_path)) == 0
    assert "git could not say what it ignores here (git took over" in capsys.readouterr().out
