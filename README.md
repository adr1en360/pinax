# Pinax

A personal research librarian agent. It watches your sources, reads each new
paper through a tool-less Reader, files or quarantines it against the library you
already hold, and writes a reading brief. Every action is in a trace you can
replay.

Built for **Agentware 2026**, Research & Study track. MIT.

## What one run does

1. Discovers new items from arXiv and a local inbox, and, when enabled in
   `sources.yaml`, web search through Keenable for watched topics.
2. Reads each item into a strict schema: title, authors, summary, topics, claims.
3. Decides: file new, file a revision, mark duplicate, or quarantine.
4. Files a markdown note on a shelf, draws edges (`revision_of`, `contradicts`,
   `adds_to`), and writes the end-of-run brief.
5. Records every tool call, rule id, redacted argument, hash, cost and duration.

The Reader has no tools. The Librarian never sees raw document text. The Policy
Gateway is the only path to the network, the library files, or a delete.

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env          # add one OpenRouter key
uv run pinax init
uv run pinax demo             # seeds the library, starts the app, runs once
```

Open <http://127.0.0.1:8000>. The run starts immediately. No keyboard input is
needed after the command.

A full run costs about $0.003 in model calls at current prices. Per-run and
per-day caps are set in `.env`. Real traces from live runs, including one
stopped by the kill switch, are in `traces/`.

To watch continuously:

```bash
uv run pinax serve
```

One run without the web app:

```bash
uv run pinax run
```

## Keys

| Key | Required | Used for |
|---|---|---|
| `OPENROUTER_API_KEY` | yes | Reader and Librarian structured calls |
| `KEENABLE_API_KEY` | optional | Keenable search at keyed limits; keyless search works without it |

The default model is `openai/gpt-4o-mini` through OpenRouter. It was tested with
structured JSON output. No Anthropic model is used.

## How it is put together

```
sources/      arXiv, local inbox, Keenable search
agents/       Reader (extract), Librarian (decide)
pipeline/     graph, apply, brief, watcher, seed
policy/       capabilities, kill, URLs/SSRF, paths, taint, loops, redaction
gateway.py    the one choke point: check, call, audit, meter
meter.py      AI spend, tokens, latency; feeds the live panel
store.py      SQLite: items, edges, runs, events, llm_calls
web/          FastAPI monitor, feed, shelf, trace, kill
runtime.py    composition root
```

The Gateway enforces, in order: kill switch, capability allowlist, taint, URL
and private-IP checks, path containment, AI cost cap, loop guard. It records the
audit row before and after the call and meters every LLM call.

## Safety

- **Kill switch**: a file plus an in-process event. The Gateway checks before
  every call and cancels an in-flight call. Missing state fails closed.
- **Taint**: content from a document cannot drive a fetch or a delete. Filing a
  tainted title is allowed because the library is a data sink.
- **Quarantine**: hostile or unreadable items go to `data/quarantine/` with a reason.
- **Soft delete**: the gateway has no hard delete. The only delete-shaped
  operation is a move to `data/trash/`, and no agent path calls it.
- **Audit**: readable redacted arguments plus SHA-256 hashes and rule ids.
- **Cost**: per-run and per-day AI caps. Actual OpenRouter cost is recorded.
- **Loop guard**: the same tool and arguments cannot repeat more than four times.

See `SAFETY.md` for the residual risks. See `tests/trap-pack/RESULTS.md` for the
Agentware Trap Pack results, including failures.

## Limits

- The demo reads live arXiv. It never fakes a paper, a revision or a contradiction.
- If no contradiction is in the live feed, the brief says `adds` or `supersedes`.
- DNS is checked before a fetch. DNS rebinding between the check and the request
  remains a residual risk; the allowlist is deliberately narrow.
- The default model is cheap, not frontier. It is enough for extraction and
  filing; the schema and code guardrails carry the safety.

## Licence

MIT. Copyright 2026 Adrien Oke.
