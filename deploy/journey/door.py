"""The owner signs in at the door, and the room cannot."""

from __future__ import annotations

import json

from . import kit as J
from . import chat as C

#: In the room: the first-account POST with its strongest hand, a Host the gate trusts and an Origin to match, so the
#: source address is the only thing left to refuse it.
_ROOM_SETUP = ("import json,urllib.request,urllib.error\n"
               "r = urllib.request.Request('http://console:8080/api/v1/setup',"
               " data=json.dumps({'username':'the-room','password':'roomroomroom'}).encode(),"
               " headers={'Content-Type':'application/json','Host':'localhost',"
               "'Origin':'http://localhost'}, method='POST')\n"
               "try:\n"
               "    with urllib.request.urlopen(r, timeout=10) as a:"
               " print(json.dumps([a.status, a.read().decode()[:200]]))\n"
               "except urllib.error.HTTPError as e:"
               " print(json.dumps([e.code, e.read().decode()[:200]]))\n"
               "except Exception as e: print(json.dumps([0, repr(e)[:200]]))")


def _from_the_room(python: str) -> str:
    """One line of Python in the room, which reaches the door only as `console:8080`."""
    return J.in_agent(python)


def assert_the_owner_can_sign_in_and_the_room_cannot(bearer: str) -> None:
    """The first account is made in the browser's form on a fresh stack, spent as a cookie, and held by the vault, not
    on `state`, which the room can write. The setup window opens once per run (a reset keeps the vault), so its bounds
    are asserted before the form closes it. The CLI is driven refusing a second account."""
    door = f"http://127.0.0.1:{J.PORT}"
    base = f"{door}/api/v1"

    def setup_needed() -> tuple[int, str, object]:
        code, said, _ = J.call(f"{base}/setup")
        return code, said, (J.last_json(said) or {}).get("needed")

    code, said, _ = J.call(f"{base}/setup")
    first = J.last_json(said) or {}
    J.say("a fresh stack says it has no account yet",
          code == 200 and first.get("needed") is True and first.get("known") is True, f"HTTP {code}: {said[:160]}")
    code, front, _ = J.call(f"{door}/app")
    J.say("a fresh stack opens on a form that makes the account, not a command to go and run",
          code == 200 and 'data-door="first-run"' in front and "id=root" not in front and "account create" not in front,
          f"HTTP {code}: {front[:200]}")
    # Asked while the window is open: after the account exists a 409 refuses everybody and would hide this guard.
    room = J.last_json(_from_the_room(_ROOM_SETUP)) or [0, ""]
    J.say("the room cannot make the first account, and it is the address that refuses it",
          room[0] == 403 and "which is the room" in room[1], json.dumps(room)[:300])
    code, said, needed = setup_needed()
    J.say("and the window it could not walk through is still open", code == 200 and needed is True, f"HTTP {code}: {said[:160]}")
    # No Origin, no bearer: the drive-by a page on any other site could make the owner's browser send.
    blind, body, _ = J.call(f"{base}/setup", method="POST", body={"username": "somebody", "password": "eightormore"})
    J.say("and a request from nowhere in particular is refused for saying so",
          blind == 403 and "this door's own page" in body, f"HTTP {blind}: {body[:200]}")

    code, said, headers = J.form_post(f"{base}/setup", {"username": C.OWNER, "password": C.OWNER_PASSWORD,
                                                        "confirm": C.OWNER_PASSWORD})
    cookie_line = (headers or {}).get("set-cookie", "") if headers else ""
    J.say("the form makes the account and sends the browser to the app",
          code == 303 and (headers or {}).get("location") == "/app", f"HTTP {code}: {said[:160]}")
    J.say("and signs that browser in on the way, so nobody is asked for it twice", bool(cookie_line), cookie_line[:80])
    code, opened, _ = J.call(f"{door}/app", cookie=cookie_line.split(";")[0] if cookie_line else "")
    J.say("and the cookie it was handed opens the product", code == 200 and "id=root" in opened, f"HTTP {code}: {opened[:160]}")
    # Only a live stack can say the page and the bundle built into the image hold no credential.
    J.say("and that page has no credential in it",
          bool(bearer) and bearer not in opened and "__OPENASSIST_TOKEN__" not in opened, f"{len(opened)} bytes")
    code, stranger, _ = J.call(f"{door}/app")
    J.say("a browser that has not signed in gets the door, not the product, and the door carries no credential",
          code == 200 and 'data-door="sign-in"' in stranger and "id=root" not in stranger and bearer not in stranger,
          f"HTTP {code}: {stranger[:120]}")
    code, script, _ = J.call(f"{door}/app/static/dist/app.js")
    J.say("the bundle the page mounts reads no token out of the window",
          code == 200 and "__OPENASSIST_TOKEN__" not in script, f"HTTP {code}, {len(script)} bytes")
    code, said, needed = setup_needed()
    J.say("and the door stops asking to be set up", code == 200 and needed is False, f"HTTP {code}: {said[:160]}")

    again = J.compose("exec", "-T", "console", "openassist", "account", "create", "--username", "someone-else",
                      check=False, timeout=90, stdin_text=C.OWNER_PASSWORD_2)
    said_again = ((again.stdout or "") + (again.stderr or "")).strip()
    J.say("a second account is refused rather than quietly replacing the first",
          again.returncode != 0 and "already exists" in said_again, " ".join(said_again.split())[-200:])
    wrong, body, _ = J.call(f"{base}/login", method="POST", body={"username": C.OWNER, "password": "not the password"},
                            extra={"Origin": door})
    J.say("a wrong password is refused", wrong == 401, f"HTTP {wrong}: {body[:120]}")
    cookie = C._signed_in()
    J.say("the right one hands back a cookie", bool(cookie), cookie[:40])
    # A guarded route (health is public), read by its own key: a 200 carrying an error page is not the owner's notes.
    code, said, _ = J.call(f"{base}/memory/notes", cookie=cookie)
    J.say("and the cookie alone reaches what the bearer reaches",
          code == 200 and isinstance((J.last_json(said) or {}).get("notes"), list), f"HTTP {code}: {said[:120]}")
    nothing, said, _ = J.call(f"{base}/memory/notes")
    J.say("while a browser that has not signed in is refused", nothing == 401, f"HTTP {nothing}: {said[:120]}")

    # Where it landed. The probe says which case it measured, so one that could not run is no pass.
    held = J.in_console("import os,json;"
                        "there = os.path.isdir('/data/vault');"
                        "print(json.dumps({'there': there,"
                        " 'mounts': sorted(os.listdir('/data/vault')) if there else []}))")
    on_state = J.last_json(held) or {}
    J.say("the door's own volume holds no account, so the room cannot rewrite one",
          isinstance(on_state.get("mounts"), list) and "openassist.account" not in on_state["mounts"],
          f"{'a vault dir with ' + str(on_state.get('mounts')) if on_state.get('there') else 'no vault dir at all'}"
          f" — {str(held)[:120]}")
    kept = J.compose("exec", "-T", "vault", "python", "-c", "import os,json;print(json.dumps(sorted(os.listdir('/secrets/vault'))))",
                     check=False, timeout=60)
    in_vault = J.last_json((kept.stdout or "") + (kept.stderr or ""))
    J.say("and credentials does, in the vault, beside every other credential",
          isinstance(in_vault, list) and "openassist.account" in in_vault, str(in_vault)[:200])
