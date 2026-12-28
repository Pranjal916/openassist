-- Two kinds of approval no longer exist: `MCP:install` (a server launched on this machine) and `PLUGIN:spec` (the second card after an
-- install). A plugin is now added from the Plugins page and its one card is `PLUGIN:install`.
--
-- WHAT THE TRIGGER IS FOR. Nothing in the code files either kind any more, but the approvals table is written by more than the code that
-- reads it, and a card of a kind nothing acts on is a card the owner is asked to approve for nothing. After this no INSERT can produce
-- one, whoever writes it. Rows already there are left as history; a pending one is withdrawn when the console starts
-- (`core/security/audit.withdraw_retired_cards`). The list is `core.security.audit.RETIRED_RULES`, and a test holds the two together.

CREATE TRIGGER IF NOT EXISTS approvals_retired_kinds
BEFORE INSERT ON approvals
WHEN NEW.rule IN ('MCP:install', 'PLUGIN:spec')
BEGIN
  SELECT RAISE(ABORT, 'this kind of approval is retired: a plugin is added from the Plugins page');
END;
