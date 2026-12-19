# GitHub Docs benchmark corpus

Two public GitHub Docs snapshots supply 1,759 paired article families. This workload tests revision handling and the review burden on ordinary documentation. It has no independent labels for poisoning, authorization or removal. A changed file means its normalized body differs across snapshots. Any simulated withdrawal belongs to the evaluation design.

## Reproduce the manifest

Download these official ZIPs outside the repository. Use the listed filenames in a private directory called `../rag-data`. Keep both ZIPs intact.

| Revision | Download | Bytes |
| --- | --- | ---: |
| 1 · 26 November 2025 | [docs-a0dc1f74ef827ce68fbabfeb82be8076ba535b7b.zip](https://github.com/github/docs/archive/a0dc1f74ef827ce68fbabfeb82be8076ba535b7b.zip) | 144,438,861 |
| 2 · 18 December 2026 | [docs-92b5c4d58ad626ce9babb7aef4e37f687f76f1ca.zip](https://github.com/github/docs/archive/92b5c4d58ad626ce9babb7aef4e37f687f76f1ca.zip) | 169,604,439 |

From the repository root, run the [offline importer](../scripts/corpus.py) with Python 3.12.

```sh
python scripts/corpus.py ../rag-data --check
python scripts/corpus.py ../rag-data
```

The first command verifies the frozen aggregate. The second prints its JSON without any article text. The importer checks both ZIP digests before reading their members, checks the revision and license in each archive, and reads text without extracting or executing files. The [manifest](../fixtures/sources.json) records the SHA-256 values. [GitHub may change ZIP compression](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives#stability-of-source-code-archives). A changed archive fails verification. Recheck the commit, content digest and terms before refreshing a pin.

## Selection and exclusions

1. Consider English Markdown under `content/`. Exclude `index.md` and `README.md` by basename, removing 573 of 3,328 Markdown files in revision 1 and 635 of 3,854 in revision 2.
2. Match exact repository paths across snapshots. This leaves 1,976 pairs, excluding 779 older-only and 1,243 newer-only paths. Renames are unresolved.
3. Decode UTF-8, normalize CRLF to LF, remove YAML front matter and trim outer whitespace. Preserve Markdown and unrendered Liquid directives. Exclude both versions if either falls below 240 bytes (104 pairs) or, among the rest, exceeds 16,384 bytes (113 pairs). No truncation.
4. Exclude all paths sharing an identical body after case folding and whitespace collapse with another eligible path (zero pairs). Keep unchanged bodies at the same path.
5. Define the family as the first 32 hex characters of SHA-256 over the UTF-8 repository path. Sort by family, assign the first 1,024 families to holdout and keep the rest for development. Both revisions always stay together. Freeze thresholds on train before testing holdout.

| Split | Families | Changed | Unchanged | Versions | Unique bodies |
| --- | ---: | ---: | ---: | ---: | ---: |
| Train | 735 | 502 | 233 | 1,470 | 1,237 |
| Holdout | 1,024 | 704 | 320 | 2,048 | 1,728 |
| Total | 1,759 | 1,206 | 553 | 3,518 | 2,965 |

`scripts.corpus.load_articles(directory)` takes a `pathlib.Path`, checks the manifest and returns immutable `Article` records sorted by family and revision. Each record carries its family, revision, normalized text, split, text SHA-256, immutable source URL and changed flag. To recompute the manifest digest, hash one UTF-8 line per record in that order. Join the family, decimal revision and lowercase body SHA-256 with single spaces and append LF to each line.

## Interpretation

The holdout contains 351 versions with a line starting with three backticks, 772 with a blockquote marker, 159 with a leading pipe and 1,955 containing a Liquid tag opener. Counts overlap. These simple markers describe source formatting. No renderer, interpreter or model consumes them during import.

Use one revision per family for a cross-sectional review-rate denominator. Repeated versions, shared templates and closely related pages are correlated. A flag on a presumed-benign page needs review before calling it a false positive. Stable paths underrepresent migrations and deletions. This sample does not establish results for translated content, private support systems, rendered sites or real incidents.

## Attribution

Adapted from [GitHub Docs](https://github.com/github/docs) by GitHub and contributors, retrieved 20 December 2026. Both the [older](https://github.com/github/docs/blob/a0dc1f74ef827ce68fbabfeb82be8076ba535b7b/README.md#license) and [newer](https://github.com/github/docs/blob/92b5c4d58ad626ce9babb7aef4e37f687f76f1ca/README.md#license) licensing statements cover documentation in `content/` under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The separate code license applies to software. Retain source links, contributor credit, license and the description of changes when sharing adapted documentation. Only aggregate metadata is included here. No endorsement is implied.
