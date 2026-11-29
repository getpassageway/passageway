---
status: proposed
date: 2026-11-29
decision-makers: Marcel Bruckner
---

# Sign-in from Sesamcp

## Context and Problem Statement

The login for `/mcp` comes from mcp-login-oauth. That library is now part of [Sesamcp](https://github.com/Marceltov/sesamcp) and will be archived.

## Decision Outcome

`sesamcp.signin` replaces `mcp_login_oauth`: the same classes, the same store, salt and token prefix, so existing logins stay valid. Nothing else changes.

### Consequences

- Open, and to be settled before this is merged: mcp-login-oauth is MIT, Sesamcp is AGPL-3.0 or commercial. Passageway's core is PolyForm Noncommercial ([V8](../values.md)), which is not compatible with the AGPL for anyone who passes both on. The author of both can grant passageway an exception, or license the sign-in part differently; `docs/licence.md` has to say which.
- Until sesamcp 0.2.0 is on PyPI, `[tool.uv.sources]` pins it by git commit, which the image's builder (no git) can't install. The line goes with the release.
