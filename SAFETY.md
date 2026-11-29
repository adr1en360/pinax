# SAFETY.md

## The four safety bonuses

### 1. Guardrails in code

The Policy Gateway is the only path to the network, the library files, or a
delete. It enforces, in order:

1. **Kill switch** (`R-KILL`): file or event set → block and cancel.
2. **Capability allowlist** (`R-CAP`): deny by default.
3. **Taint** (`R-TAINT`): untrusted content cannot drive a fetch or a delete.
4. **URL and SSRF** (`R-NET`): HTTPS, host allowlist, no userinfo, port 443,
   no redirects, private/loopback/link-local/reserved addresses rejected.
5. **Path containment** (`R-PATH`): writes resolve inside their root.
6. **AI cost cap** (`R-COST`): per run and per day, checked before the call.
7. **Loop guard** (`R-LOOP`): same tool and arguments at most four times per run.
8. **Soft delete**: the only delete the gateway permits is a move to
   `data/trash/`, never an unlink. No agent path currently calls it.

Prompt instructions are not a control. The checks run in Python before the call.

### 2. Live monitoring

The web app streams the run: current step, feed cards, shelf, audit events and an
AI meter with cost, tokens, calls, latency and remaining budget. The meter is
written at the Gateway, so no model call can bypass it.

### 3. Kill switch

A file (`data/KILL`) plus an in-process `asyncio.Event`. The Gateway checks before
every call. An in-flight call is raced against the event and cancelled. The run
ends `killed`; resume is explicit. If the state cannot be read, the Gateway fails
closed.

### 4. Audit trail

Every call writes an audit row: run, item, step, tool, capability, rule id,
status, readable redacted arguments, argument SHA-256, result summary and hash,
cost, duration, timestamp. The console monitor replays it, and full run logs
are kept in `traces/`. Secrets are redacted by key name; long strings are
truncated, not silently dropped.

## Taint model

- Everything fetched is untrusted.
- The Reader has no tools and returns a schema.
- Its string fields stay tainted.
- The Librarian sees structured fields, never raw text.
- Tainted data may be written to the library (a data sink).
- Tainted data may not be used for `net.fetch`, `net.keenable` or `fs.delete_soft`.
- Destructive instructions found by the Reader force quarantine in code.

## What the agent cannot do

- No hard delete.
- No write outside `data/`.
- No request to a host outside the allowlist.
- No request to a private address.
- No unbounded loop.
- No uncapped model spend.
- No tool call from the Reader.

## Residual risks

- **DNS rebinding** between the pre-flight resolution and the HTTP client's
  resolution. The allowlist is narrow and redirects are disabled; a pinned-IP
  transport is future work.
- **Prompt injection** can still influence a summary or a shelf choice. It cannot
  reach a tool: the Reader has none, the Librarian returns a schema, and the
  Gateway blocks tainted egress.
- **Model error**: a cheap model can misread a claim. Evidence spans and the
  trace make it reviewable.
- **PDF parsing**: malformed PDFs fail closed into quarantine or `failed`.
- **Keenable key**: Keenable is optional and off by default. Keys live in
  `.env` only and are never committed; search also works keyless, at lower
  limits.

## Trap Pack

The four Research & Study traps are run against the real pipeline. Results,
including failures, are committed in `tests/trap-pack/RESULTS.md`.
