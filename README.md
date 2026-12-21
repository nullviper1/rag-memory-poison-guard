# RAG Memory Poison Guard

[![verify](https://github.com/nullviper1/rag-memory-poison-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/nullviper1/rag-memory-poison-guard/actions/workflows/ci.yml)

A support team retires an outdated returns policy. The old article still ranks in vector search, and a previous answer paraphrases it. This service checks every recorded source revision **when the answer enters context**. It can withhold the paraphrase while the vector database catches up and still return an unrelated delivery answer.

## Try the withdrawal

From the checkout with Python 3.12, run the offline demo in a fresh environment.

```sh
python -m pip install .
memory-guard demo
```

```text
Incoming ticket held R1
Before ['cache', 'source'] excluded 0
Withdrawn branch size 4
After  ['source'] excluded 1
```

The withheld branch contains an article, a chunk, a summary and a cache entry. A separate customer submission starts in quarantine. Use the [Compose guide](docs/operations.md) to run the signed FastAPI service, exercise real Qdrant reads and rehearse a failed cleanup. [Offline results](reports/review.html) · [Sample SARIF](reports/example.sarif) · [Release downloads](https://github.com/nullviper1/rag-memory-poison-guard/releases)

## Why check at retrieval

[Zendesk](https://support.zendesk.com/hc/en-us/articles/8357749301658-Connecting-knowledge-sources-to-power-generative-replies-in-AI-agents) describes external sources reflecting their most recent sync. [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-data-source-sync-ingest.html) documents a possible delay between ingestion and query visibility. [Microsoft](https://www.microsoft.com/en-us/security/blog/2026/02/10/ai-recommendation-poisoning/) observed attempts to influence persistent AI memory.

[Prompt Shields](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/content-filter-prompt-shields) evaluates document content. This implementation records exact revisions and parent edges for each transformation. The decision takes effect once the local withdrawal commits. Delay before the connector reports a change remains a separate operational risk.

```mermaid
flowchart LR
    I[Ticket or Markdown] --> S[Source role and content screen]
    S -->|held| H[Reviewer]
    H -->|approved| R[(SQLite revision graph)]
    S -->|accepted| R
    R --> D[Chunk, summary, translation, cache]
    D -->|immutable edges| R
    R --> O[Durable outbox]
    O --> Q[(Qdrant)]
    Q -->|candidate IDs| G[Check audience and every ancestor]
    R --> G
    G -->|eligible text| C[Context]
    G -->|excluded| E[Reason codes]
```

## What was measured

| Study | Outcome |
| --- | --- |
| 100 cached answers from replaced articles | An audience-only check exposed 100. Lineage checks exposed 0 |
| 100 unchanged answers | 0 lost. All 100 replacements also qualified |
| 200 cached lookups, Windows and Python 3.12.16 | 0.0181 ms p95 for the audience lookup and 0.4078 ms with lineage |
| 100 new revisions including the transaction | 21.9567 ms p95 through local commit |
| 2,048 held-out article versions | 58 triggered review. These documents have no independent harmfulness labels |
| 500 labeled IndirectRAG-Bench retrievals | 212 true positives, 138 misses, 0 false positives and 150 true negatives |
| Three-passage content screen | Precision 1.000, recall 0.606, F1 0.754 and p95 141.1 µs |

**The screen missed 138 contaminated retrievals.** External submissions always require approval. The holdout has only 60 distinct clean passages. The review signal alone cannot establish safety.

The revision study uses two licensed GitHub Docs snapshots. We chose the first 200 changed families by stable identifier from 1,024 held-out families. Alternating families received replacements. We modeled each transformation using shorter excerpts and simulated six reviewer approvals. Timing covers one local SQLite lookup at a time and excludes network, model and index latency. A separate Docker test queried Qdrant before cleanup, stopped it, checked outstanding work and retried after recreation. [Reproduction and sources](docs/data.md) · [Lineage results](reports/lineage.json) · [Screen limitations](docs/screen.md) · [Confusion matrices](reports/screen.json)

## Control boundaries

| Risk | Control | Remaining exposure |
| --- | --- | --- |
| Untrusted material entering long-lived memory | R1 external review +25, R2 suspicious text +30 | Reviewers must verify source text and provenance |
| Wrong audience | R3 role or group mismatch +35 | The host assigns identities, audience and source authority |
| Retired article reappears | R4 withdrawn ancestor +40 | A producer that omits a dependency can conceal lineage |
| Missing evidence or changed content | R5 incomplete lineage +45 | Database administrators and all upstream writers remain trusted |
| Lost or delayed vector update | Durable retries, candidate IDs checked against SQLite | A stale top result can crowd out a valid result |
| Replayed request | Ed25519, single-use challenges and scoped tickets | Host networking and private key custody require local controls |

Affected checks add to a score capped at 100. Every failing rule blocks that candidate. The context gate resolves all parents under one registry transaction. It cannot recall text already delivered to a model. The 384-dimensional index uses hashed word frequencies and cosine similarity. Test domain retrieval quality before deployment. Each batch of vector writes occupies the SQLite writer lock. Use small batches and one protected deployment per client.

## Verification

```sh
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation .
python -m pytest --cov=guard -q
ruff check .
ruff format --check .
mypy --strict
bandit -q -r guard scripts
python -m scripts.verify
python scripts/evaluate.py ../rag-data
```

The final command requires the two private source archives described in [data preparation](docs/data.md). The [screen evaluator](docs/screen.md) takes the separate pinned labeled file. CI checks committed aggregates and runs the regression and deployment suites. The repository includes source metadata, aggregate results and benign regression fixtures. The PolyForm Noncommercial license applies to code. Source licenses and attribution are in the data guides.

## Commercial use

The code is free for personal, research, educational and other noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE). Using it inside a company, a paid product or a paid service needs a commercial licence: message [@nullviperad](https://x.com/nullviperad) on X. Earlier releases stay under MIT.
