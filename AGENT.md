# AGENT.md

## Track

Agentware 2026, Research & Study. Solo. MIT.

## Pitch

Pinax is a personal research librarian that watches your sources, reads each new
paper, files or quarantines it against the library you already hold, and writes a
reading brief. It runs unattended, and every action is in a replayable trace.

## Autonomy

One trigger starts a run: `uv run pinax demo`, `uv run pinax serve`, or the
watcher's schedule. After that, no human input is needed. The agent discovers,
fetches, reads, decides, files and briefs. A human can stop it with the kill
switch; the run does not need a human to continue.

## Tools and permissions

The Reader has **no tools**. It returns a schema. The Librarian returns a
decision schema. All effects go through the Policy Gateway.

| Capability | What it allows | Guardrail |
|---|---|---|
| `net.fetch` | arXiv API/PDF, allowlisted hosts | HTTPS, host allowlist, private-IP block, no redirects |
| `net.keenable` | Keenable web search | host must be `api.keenable.ai` |
| `llm.read` | Reader extraction | tool-less, schema, metered, cost cap |
| `llm.decide` | Librarian decision | structured fields only, schema, metered |
| `fs.read` | read inside `data/` | path containment |
| `fs.write_library` | write a note | inside `data/library/` |
| `fs.quarantine` | write a quarantine note | inside `data/quarantine/` |
| `brief.write` | write the brief | inside `data/briefs/` |
| `fs.delete_soft` | move to trash | inside `data/`, never unlink |

Deny by default. Tainted data cannot drive `net.fetch`, `net.keenable` or
`fs.delete_soft`.

## Model

- Provider: OpenRouter, one key.
- Default: `openai/gpt-4o-mini`, set by `PINAX_MODEL`.
- No automatic fallback: a failed call fails the item, and the run reports it.
- No Anthropic/Claude model.
- Every call is metered: model, prompt/completion tokens, cost, latency, status.

## Data

- `data/pinax.sqlite`: items, edges, runs, audit events, AI meter.
- `data/library/<shelf>/<id>.md`: filed notes.
- `data/quarantine/<id>.md`: hostile or unreadable items.
- `data/briefs/<run_id>.md`: end-of-run brief.
- `data/trash/`: soft-deleted notes.
- `data/inbox/`: local documents to ingest (including Trap Pack tests).

The library is the user's. The agent never sends library content to a third party
except the text of the item being read, which is the model call itself.

## Limits

- Live sources only. No staged paper links in the demo.
- A revision is real: the seed records v1, the arXiv watch reports the current
  version.
- If no contradiction is present, the brief says `adds`; it is never invented.
- DNS rebinding is a documented residual risk.
- The default model can misread a paper. The schema, evidence spans, quarantine
  path and audit make that visible; they do not make it impossible.
