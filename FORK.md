# dariokan82/mnemosyne: how this fork differs from upstream

Upstream: <https://github.com/mnemosyne-oss/mnemosyne>. This file is the single place that lists where we diverge, and why. Update it whenever the drift changes.

**Deployed branch:** `merge/upstream-2026-12`, upstream base `main` at `27b9593a` (2026-12-26, 34 commits after tag v4.2.5), package version string 4.2.5. Rehearsal and switch record: `ops/mnemosyne/upstream-review-2026-12.md` in CLAIRE. Rollback: image `mnemosyne-mcp:4.2.x-rollback` with branch `merge/upstream-4.2.x` (upstream `353214c`, live 2026-11-28 to 2026-12-26), **and `deploy/lucciola/undo_cjk_fts.py` first**: see "Rolling back" below. Before that, `merge/upstream-4.0.x` (`ead261c`, from 2026-11-07) and `merge/upstream-v4` on `v4.0.0b3`.

`main` on this fork is the old v3.15.1 line from Trevor. **Nothing runs it.** Don't read it as current.

Full review that led to this state: `ops/mnemosyne/upstream-review-2026-11.md` in the private CLAIRE repo.

## Code differences (things upstream does differently at runtime)

| where | what we changed | why | could go upstream? |
|---|---|---|---|
| `mnemosyne/mcp_oauth.py` (new), `mcp_server.py` `_build_sse_app` | An OAuth 2.1 PKCE shim on the SSE server. The /authorize "password" is `MNEMOSYNE_MCP_TOKEN`, and the access token handed back is that same token. `/sse` and `/messages/` are nested in a sub-app so the OAuth routes sit outside the bearer gate. | claude.ai and Claude Desktop only connect to OAuth remote connectors. SSE only; Streamable HTTP has no shim. | Possibly, as an opt-in |
| `mcp_tools.py` `_resolve_default_extract_entities` | `MNEMOSYNE_DEFAULT_EXTRACT_ENTITIES` makes regex entity extraction the default for MCP `remember`. LLM `extract` stays off. | Cheap (regex + Levenshtein) and feeds the entity graph. | Yes |
| `mcp_tools.py` `_handle_graph_link` | Refuses an edge if either endpoint is not a live working or episodic memory in the bank. Returns `missing_ids`. Opt out with `MNEMOSYNE_GRAPH_LINK_ALLOW_UNKNOWN=1`. | Upstream writes any string, and no tool can delete an edge. Edges to `PLACEHOLDER` happened twice (2026-09-29, 2026-10-14). Test: `tests/test_fork_graph_link_guard.py`. | Yes |
| `deploy/synology/claude_sleep.py` | Sets `local_llm.HOST_LLM_ENABLED = True` itself after registering the backend. | Since upstream #1418 (4.2) the opt-in is read with **config.yaml over env**, and our `/data/config.yaml` was seeded with `host_llm_enabled: false`. Without this the sleep container's env opt-in is ignored and `llm_available()` falls through to the local GGUF. Proven in the 4.2 rehearsal: False in the 4.2 image, True in 4.0.x. | No (our runner) |
| `core/local_llm.py` llama-cpp / ctransformers loaders | Catch `OSError`/`RuntimeError` as well as `ImportError`. | A dlopen failure escaped `llm_available()` and aborted `sleep()` mid-batch, orphaning claimed rows. | Yes |
| `tests/test_mcp_server.py`, `tests/test_s1_mcp_sse_auth.py` | Two tests adapted to the nested SSE app. | Follows from the OAuth shim. | n/a |

## Build and deploy differences

- **`Dockerfile`:** builds a wheel from this source (multistage), installs `[embeddings,mcp,sync]` plus `anthropic`, and deliberately leaves out the local-LLM extras. It adds gosu and runs `deploy/synology/entrypoint.sh`. Its healthcheck is a socket probe: upstream's probe cold-loads the embedding model and can never pass inside its 5 s timeout. Upstream's image installs from PyPI.
- **The `anthropic` SDK is pinned `>=1.8,<2` in the Dockerfile.** 2.x sends the key as `Authorization: Bearer`, and `claude-shim` only reads `x-api-key`. The 2026-11-07 rehearsal caught every sleep cycle failing with 401. Same shape as the 2026-08-05 `mcp<2` incident: a floating spec crossed a major version on rebuild.
- **Third-party deps are constrained by upstream's `deploy/docker/requirements.lock`** (`pip install -c`, since the 4.2 merge). Upstream dropped the `onnxruntime<1.29` cap in 4.2; the lock keeps a rebuild on the set upstream tested (onnxruntime 1.28.0, mcp 2.3.0, fastembed 0.9.1, which is also what 4.0.x ran). `anthropic` is not in the lock and keeps its own pin.
- **Docker files: ours, not upstream's.** Since 4.2 upstream ships its own image (`deploy/docker/`, uid 10001, Streamable HTTP with named bearer tokens, `/cache` volume, no OAuth). We keep our `Dockerfile`, `docker-compose.yml` and `.dockerignore`: the OAuth shim is SSE-only and claude.ai needs OAuth, and our `/data/home` cache layout and gosu entrypoint predate theirs. From upstream's `.dockerignore` we carried only the secret/data exclusions (`.env`, `*.db`, `*.sqlite*`, `*.pem`, `*.key`). `ORT_DISABLE_TELEMETRY=1` and the `onnxruntime>=1.21` floor arrive through the package itself, not the Dockerfile.
- **`deploy/synology/entrypoint.sh`:** reconciles PUID/PGID at start. Its `sleep-loop` mode drives periodic consolidation from a second container. It calls `sleep_all_sessions()`, because every MCP write is tagged `mcp_<bank>`, so session-scoped sleep consolidates nothing and the 168 h trim then deletes unconsolidated rows.
- **`deploy/synology/claude_sleep.py`:** registers a host LLM backend (`CallableLLMBackend`) that summarises through the Anthropic SDK. It drops `temperature`, which Claude Opus 5 rejects, floors the timeout at 120 s, and preflights so it never silently falls back to the local GGUF.
- **`deploy/lucciola/`:** the production compose (mcp + sleep + cloudflared), 6-hourly online backups through SQLite's backup API (`backup.py`, systemd timer, Syncthing to Trevor, 60-day copy on the internal HDD), and `claude_shim.py` (a host service that answers the Anthropic API shape with headless `claude -p`, so sleep runs on the subscription).
- **`docker-compose.yml` (root), `deploy/synology/README.md`:** the retired Trevor/Portainer stack, kept only as a documented rollback.

## Configuration choices that differ from upstream defaults

Set in `deploy/lucciola/docker-compose.yml` or `/srv/mnemosyne/data/config.yaml`.

- `MNEMOSYNE_SLEEP_MODEL_REFRESH_ENABLED=false` (since 2026-11-07). Proposals had grown to 57% of working memory at about 0.81 importance and were never applied. Upstream now caps new proposal importance at 0.5 (#506). We also turned generation off. At the switch, the existing rows were capped to 0.5 and **retired from recall** by setting `valid_until` to a fixed marker (`RETIRE_MARKER` below). The rows are still in the DB; recall filters expired rows. The cap alone was not enough: in the rehearsal, proposals still took the top recall slots, because they were written recently (recency ~1.0) and are FTS-dense paraphrases. Spot-checked: the facts in them also exist in the original memories they were distilled from. To undo: `UPDATE working_memory SET valid_until = NULL WHERE source = 'sleep_model_refresh_proposal' AND valid_until = '<RETIRE_MARKER>';` with both containers stopped.
- `MNEMOSYNE_LLM_ENABLED=false` on the server, `true` only on the sleep container, through the host backend.
- `MNEMOSYNE_VEC_TYPE=int8`.
- Things we never use: `MNEMOSYNE_POLYPHONIC_RECALL` stays off until it is re-measured on post-4.0.0 code. MCP `extract=True` is never passed: since #840 it also writes `kg` triples, and the recall path doesn't read triples. Triples are never written by hand either.

## Upstream behaviour we took on at the 2026-11-07 merge, knowingly

- New sleep summaries enter at tier 3 (0.25× ranking weight). `MNEMOSYNE_CONSOLIDATION_TIER=1` reverts this.
- MCP `remember` defaults scope to `global` (#653).
- The regex `memoria_kg` writer is now opt-in (`MNEMOSYNE_REGEX_KG`). We leave it off.
- MCP `CallToolResult.is_error` is now set whenever a result carries `error`.

## Upstream behaviour we take on at the 4.2 merge, knowingly

- **Exact dedup skips retired rows** (#1410). Re-remembering the exact text of a row whose `valid_until` has passed now creates a fresh active row; before, it returned the retired id and the write vanished from recall. That includes the 922 retired proposals, if anything ever re-sends one (nothing does: generation is off).
- **Sleep drains the fact-level conflict ledger** (1be1d136): each non-dry sleep supersedes up to a budget of conflicting `consolidated_facts` (the regex fact table, not working or episodic memory). The first rehearsal sleep resolved 10, all junk regex facts ("River is coming" over "River is WINTER").
- **Consolidation refuses incomplete summaries** (#1370): if a batch can't be chunked in full, or any chunk summary fails, the batch falls back to AAAK over the complete input instead of publishing a partial LLM summary. In the rehearsal, a forced sleep over 41 rows produced 6 summaries, all 6 through Claude.
- `sleep_all_sessions` reclaims orphaned claims itself (#1322); `claude_sleep.py`'s own `reclaim_orphans` call is now belt and braces.
- A per-call `bank` no longer becomes the process default (#1358); `vec_working` is no longer scanned on every `BeamMemory` init (#1404).

## Upstream behaviour we take on at the 2026-12 merge, knowingly

- **The full-text index is migrated on first open** (#1402). The six FTS triggers now call `cjk_bigram()`, a Python function registered per connection, and both indexes are rebuilt once. Memory rows are not touched. Two consequences: an older image can no longer write to the file (see "Rolling back"), and **a plain `sqlite3` client can no longer insert or edit the text of memories, or delete episodic ones** ("no such function: cjk_bigram"). Reading, and updates that leave `content` alone, still work. By-hand SQL on those tables must run inside the image through mnemosyne's own connection. Gain: searches in kanji find more.
- **`mnemosyne_recall` takes `from_date`, `to_date` and `source`** (#1448). Dates are when the memory was written; source is an exact match.
- **Forget really erases** (#1441): `secure_delete`, index compaction and a WAL checkpoint. Text forgotten before this merge can still sit in free pages until a one-time `VACUUM`; not run.
- **Sleep groups by (source, scope)** (#1432), so session rows no longer leak into global summaries. All our writes are global.
- **Invalidating a memory retires a summary made only from it** (#1424).
- **Embedding calls are serialised** (#1544): concurrent searches queue instead of possibly hanging.
- `llm_base_url`, `llm_model` and `llm_api_key` moved to config.yaml-over-env (#1443). All three are empty in ours, so env still decides.
- The conflict resolver changes (#1553, #1557) sit behind `llm_conflict_detection`, which is off here.

## Rolling back across the 2026-12 merge

1. Stop `mnemosyne-mcp` and `mnemosyne-sleep`.
2. Run `deploy/lucciola/undo_cjk_fts.py` (command in its docstring). It restores the 4.2.0 triggers, rebuilds the indexes, keeps every memory written since. Rehearsed 2026-12-26: without it the old image reads but every write fails; with it, remember, recall and forget all work.
3. Retag `4.2.x-rollback` as `lucciola`, check out `merge/upstream-4.2.x`, `up -d --no-build`.

## Known gaps, upstream and ours

- No MCP tool deletes a graph edge, and the delete cascade never touches `graph_edges`. On 2026-11-07, 22 user edges pointed at memories that no longer exist. They are harmless to recall and were left in place.

## Merging upstream again

Merge, don't rebase or cherry-pick. Our delta is small and mostly sits outside upstream's code. The only conflict at the 2026-11-07 merge was a comment in `pyproject.toml`; at 4.2 it was the three Docker files, resolved to ours; at 2026-12 there was none. After any merge, grep upstream for settings that moved from env to `config.peek`: `config.yaml` beats env, and ours is old. Before switching, run `tests/test_mcp_server.py`, `tests/test_s1_mcp_sse_auth.py`, `tests/test_local_llm.py`, `tests/test_fork_graph_link_guard.py` and the concurrency/sleep tests. Then rehearse the image on a copy of the data on a spare port, including one real sleep (forced) through claude-shim. Diff `sqlite_master` before and after the new image opens the copy: a changed trigger or table decides whether the old image is still a rollback.
