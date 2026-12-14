# How it works

passageway finds the passages that answer a question and links each to its source. Nothing leaves your infrastructure: connectors read your sources, the index is a SQLite file per source in your data directory, and the embedding model runs on your CPU. This page follows a passage from the source to the answer.

## The pieces

```mermaid
flowchart LR
  subgraph Sources
    A["Bundled connectors<br/>Confluence, Trilium, Markdown,<br/>Wikipedia, llms.txt, Sitemap"]
    B[Your connector]
  end
  A -- JSON Lines --> S
  B -- JSON Lines --> S
  subgraph passageway
    S[Sync] --> I[("Index per source<br/>keywords + vectors")]
    E[Embedder] --> I
    I --> R[Ranking and gate]
    R --> M["recall tool<br/>and /recall hook"]
  end
  M --> C[Claude]
```

Each connector is one **source** with its own SQLite file in the data directory. The sync loop asks the connector what exists and what changed, the embedder turns every section into a vector, and the index keeps both the text (for keyword search) and the vectors. The server answers questions from the indexes.

A model reads only so many tokens at once (512 for the built-in presets) and would silently drop the rest. So the core cuts every section into pieces that fit, counted with the model's own tokenizer: at blank lines first, then lines, sentences and words. Every word of a source reaches the vectors, and each piece carries its title and heading, not its path: the path's words are shared by every item in a folder and would pull all of them towards any question about it. An embedder program that cannot count tokens gets pieces of at most 1,500 characters instead (see the [embedder protocol](reference/embedder-protocol.md)).

## A connector call

The core never imports a connector. It starts a process, reads its output, and stores something only if the call succeeded completely.

```mermaid
sequenceDiagram
  participant Core as passageway
  participant Conn as connector process
  Core->>Conn: start "command fetch" with an empty environment
  Core->>Conn: ids on stdin, one JSON object per line
  Conn-->>Core: one item per line on stdout
  Conn-->>Core: exit status 0
  Note over Core: only now are the items stored
  Core-xConn: on a timeout the whole process group is killed and nothing is stored
```

The environment contains only `PATH`, `HOME`, `PASSAGEWAY_PROTOCOL`, the connector's own `env` table and the secrets it names, so one connector never sees another's credentials or the server's password. A line over `max_line_bytes`, output over `max_output_bytes`, a malformed line, an id that was not requested, a non-zero exit and a timeout all fail the call. `fetch` is called with at most 50 ids at a time, so a failing call loses only its own ids: the next calls still run, the sync is reported as failed, and the missing items are asked for again at the next one. The [protocol reference](reference/connector-protocol.md) has the details.

## Keeping the index current

- **Start:** a source with no index yet (or one built with another embedder) is built in full; an existing index is reconciled instead.
- **Reconcile**, every 30 minutes (`PASSAGEWAY_RECONCILE_SECONDS`): the connector's `list` returns every item with its version. Items with a new version are fetched and re-embedded, items that disappeared are deleted.
- **Poll**, every minute (`PASSAGEWAY_POLL_SECONDS`): the connector's `changed --since` returns recent changes, so edits show up quickly. A connector that cannot answer this cheaply prints nothing and its edits wait for the next reconcile.
- **Deletion guard:** a reconcile that would remove more than `max_delete_fraction` of a source (30 % by default), or empty a source of two or more items, is refused and reported in `/health`. A broken listing therefore cannot wipe an index.

A source that fails keeps serving what it has; the other sources are not affected.

## Answering a question

```mermaid
flowchart TD
  Q[question] --> F["keyword search<br/>top 50"]
  Q --> V["embedding search<br/>top 50"]
  F --> X["fuse by rank,<br/>scale by item weight"]
  V --> X
  X --> B[best section per item]
  B --> G{"similarity at or above the gate,<br/>or three query words match?"}
  G -- yes --> T["top 3 passages<br/>and related links"]
  G -- no --> N[say nothing]
```

1. **Candidates.** Keyword search (SQLite FTS5, BM25) and embedding search (cosine similarity on the vectors) each return their 50 best sections.
2. **Fusion.** The two rankings are combined by reciprocal rank, together with the cosine similarity. The score is multiplied by the item's `weight`, which a connector can use to rank one kind of content above another. The hook adds a small boost when a word from the last two folder names of the client's working directory appears in an item's title, path or labels.
3. **One hit per item.** Only the best section of each item competes. A candidate linked to or from one of the three best hits that pass the gate gains a small boost (`link_boost`), divided by the square root of its number of links, so that pages linked from everywhere don't take over. The boost only reorders: a link never lets a candidate through the gate.
4. **The gate.** A hit must reach `min_similarity` (the cosine threshold of the embedding model) or match at least three distinct query words. Anything below returns nothing at all. Similarity scales differ between embedding models, so the threshold belongs to the model. A section with fewer than five distinct content words, such as a placeholder ("Open questions: none yet") or a short list of links, can only pass on its words, never on similarity alone: its vector holds little more than its title and heading, and it sits close to almost any loosely worded question.
5. **The answer.** Up to three passages, each next one chosen by its score less `diversity` × its highest similarity to a passage already chosen, so that a near-duplicate (the same page in two sources, a note and its export) gives way to a different passage. This applies within a source and again when the hits of several sources are merged, and only to hits that passed the gate. The three passages come with title, path, link and a short excerpt, plus up to three related items, trimmed to a budget of about 400 tokens (an estimate: words times 1.3). A single hit that is still too long loses its labels, path and the end of its title, never its link.

## The hook endpoint

Besides the MCP tool, the server has `POST /recall` for a Claude Code prompt hook. It takes `{"prompt", "session_id", "cwd"}` and returns the context to inject. It skips prompts that are not questions (slash commands, "ok", "weiter", short follow-ups without a content word) and remembers per session which items it already sent. It accepts only the static bearer password. The [Claude Code plugin](guides/claude-code.md) installs the hook.

## Authentication

- **Bearer password (always):** `Authorization: Bearer <PASSAGEWAY_LOGIN_PASSWORD>` works for every API route except `/health`. (With OAuth on, the OAuth discovery, registration, authorize and token routes are open by design, as the protocol requires.)
- **OAuth login (optional):** set `PASSAGEWAY_BASE_URL` to the public https address and `/mcp` also accepts tokens from a login page protected by the same password. This is what remote MCP clients such as claude.ai need. The hook endpoint stays on the static password.
- **`/health`** is open, but shows connector error text only to a caller with the bearer password.
