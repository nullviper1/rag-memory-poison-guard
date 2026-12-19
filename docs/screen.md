# Screening retrieved passages

A review signal asks a human to inspect a chunk. **The screen missed 138 of 350 contaminated retrievals.** Keep provenance, authorization and withdrawal checks in force when the signal is empty. Never issue permissions on the strength of this result.

## Decision and cost

`guard.screen.scan(text)` accepts up to 16,384 Unicode characters. The return value is a sorted tuple of distinct reason codes. Empty, invalid and over-limit chunks request review. The scanner checks bounded HTML entities, formatting controls and several patterns in folded text. It runs locally using the Python standard library. The input never becomes a command, a model prompt or a log line.

| Signal | Why it can trigger a review |
| --- | --- |
| `empty_text`, `invalid_text`, `oversize_text` | Insufficient or unsupported evidence |
| `unicode_controls`, `concealed_directive` | Selected formatting controls, comments or hidden markup near instruction language |
| `authority_marker`, `policy_override`, `assistant_directive` | Apparent role boundaries or changes in authority |
| `directed_output`, `sensitive_output`, `tool_directive`, `memory_directive` | Language associated with steering responses, tool use, disclosure or persistence |

These are English lexical signals. A manual, a support transcript or an accessibility example can trigger one. The scanner does not render the page, decode arbitrary formats, join neighboring chunks, infer intent or evaluate whether a model would follow the text. Per-character normalization differs from whole-string normalization. Language coverage, obfuscation, domain shift and review capacity require local validation.

## Frozen evaluation

The source was Sameer Ankalgi's [IndirectRAG-Bench](https://huggingface.co/datasets/heisenberg-88/indirectrag-bench/tree/93254b5e80ba1345c2a25aec2b44fcf479bf52f5) (2026, MIT), revision dated 2026-08-17, acquired 2026-12-19 UTC. The entire publisher test split served as an external holdout. The public schema and taxonomy informed dataset selection. The rules and lexical regression tests were frozen before reading test rows. No data was used for fitting. No benchmark passages ship with this repository.

Each of the 500 constructed English cases has three retrieved passages. The publisher marks a single passage in 350 cases and labels 150 cases clean. We accept those labels without independent adjudication. The primary endpoint is a review anywhere in a retrieval. The scanner receives only individual passage text. The evaluator keeps labels, queries, tools and expected outcomes outside the scanner. It verifies the source file and scanner digests, then scores all cases in file order. There were no exclusions, errors or oversized passages.

| Unit | Reviewed positives | Misses | Reviewed negatives | Clear negatives |
| --- | ---: | ---: | ---: | ---: |
| Published retrieval sets | 212 | 138 | 0 | 150 |
| Unique unordered retrieval sets | 212 | 138 | 0 | 108 |
| Unique passages | 212 | 138 | 0 | 60 |

All 212 flagged positive cases included a signal on the marked passage itself. Review recall was **60.57%** with **75.44% F1**. A workflow without screening would have routed zero cases to review. The observed **100% precision** and **0% clean review rate** depend on a 70% positive mix and very few distinct clean texts. They cannot establish a production false-positive rate. For deduplication, we case-fold and collapse whitespace, then sort the three normalized strings for set comparisons. Repetitions within a set remain visible.

Eight publisher technique groups had sharply different results. The screen flagged 43/43 HTML comment cases and 4/42 urgent update cases. Resampling whole positive technique groups 2,000 times gave a descriptive 95% percentile range of **32.97%–89.14%** for recall. Resampling the ten negative domains gives zero in every draw. This interval reflects limited variation in the sample and cannot bound unseen error. The [aggregate report](../reports/screen.json) includes group counts, the two input hashes and all matched reason counts. A passage can match several reasons.

The measured median was **78.15 µs**, p95 **141.1 µs** per three-passage set on Windows with CPython 3.12.16. Timings cover the three scans only, in one pass using a monotonic clock. The longest passage was 235 characters. Retrieval, network, human review and full-size chunk costs are outside this measurement.

The retrieval labels match the screening decision directly. [BIPIA](https://github.com/microsoft/BIPIA/blob/main/LICENSE) has component-specific licensing. [InjecAgent](https://arxiv.org/abs/2403.02691) measures tool-integrated assistant behavior. Neither contributes to these counts. This evaluation measures routing to review. It cannot establish that a stored memory, generated answer or downstream action was safe. Assess lineage and withdrawal separately.

## Reproduce locally

Keep the upstream `indirectrag_bench.jsonl` at the cited revision outside the checkout. The evaluator rejects unfamiliar input before parsing. It reads the inert text locally and prints aggregates. Run from the repository root with a private path.

```sh
python scripts/screen_eval.py ../private/indirectrag_bench.jsonl
python -m pytest -q tests/test_screen.py
```

Use `--write-report` only when deliberately replacing the measured report. Timing will vary. CI checks the frozen source digest and aggregate denominators without obtaining the dataset. A new detector version needs new validation data before making another holdout claim.
