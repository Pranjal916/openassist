# core.connectors

The consent side of an outside account: the manifest the owner agrees to, the one door that starts a sign-in, and which OAuth
client it uses. **Nothing here fetches mail or writes notes**: a plugin's room reads for itself with a token hostd mints; core
never holds the credential.

- `manifest.py` — consent manifests (`config/connectors/<slug>.json`): read by core for the card, by hostd for scopes, vendor and hosts
- `consent.py` — the one door to a consent flow (a plugin's connect and accept, the Settings sign-in, the terminal): a link hostd
  hands back for any scopes other than those the owner was shown is withheld
- `clients.py` — which OAuth client a consent signs in with, and which other consents share it
- `setup.py` — the Google Cloud Console walkthrough and the two values it computes

**Tests:** `tests/connectors/`, `tests/cli/test_connect_consent.py`, `tests/hostd/test_connect_routes.py`,
`tests/repo/test_connector_custody.py`. Rules: `docs/specs/2-tools.md`, `docs/specs/plugins.md` ("Google Workspace sign-in").
