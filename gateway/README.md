# The gateway

The sentinel: a standalone Go service that answers one question, **may this tool call run?** Allow, deny or
hold for a person, plus the chained audit row the decision leaves. It holds no prompts, no model client and no
credential but its own bearer. One module; its only dependency beyond the standard library is the shell parser
`mvdan.cc/sh/v3`.

Everything about it lives in [`docs/specs/3-gateway.md`](../docs/specs/3-gateway.md): the routes, the
rule chain, taint, capabilities, provenance, the interface contract, how to run and check it, the two goldens and
the house rules for this tree. The security model is [`docs/security.md`](../docs/security.md).

```sh
go -C gateway test ./... -count=1   # -count=1: shipped_test.go reads config/policy.json outside the module
```

Never regenerate a golden to make a change pass: the diff is the finding.
