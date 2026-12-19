# Run a controlled support pilot

Use Python 3.12 on a trusted host. The SQLite volume holds article text, references, review decisions, identities and an audit log. Qdrant stores vectors, tenant identifiers and references. Keep both volumes under the same access, encryption and retention policy. The supported boundary is one host per client. The optional group restriction is exact equality. For a hosted workflow, put authentication, TLS, rate limiting, restricted egress and a separate signing identity per connector at the customer gateway.

## Offline and team installation

Use an isolated Python environment. Verify release hashes before installing a downloaded wheel. The release wheel needs Python dependencies. The Linux amd64 image includes the application dependencies for a disconnected demonstration.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation .
memory-guard demo
docker compose build
docker compose run --rm -T --no-deps api memory-guard init /state/app.db
docker compose up -d --no-build --wait
curl -fsS http://127.0.0.1:8788/healthz
```

On Windows activate with `.venv\Scripts\Activate.ps1`. The initial command prints the public database generation. Record it over a trusted channel. Initialization requires a new volume. The API is on loopback. The vector index has no published host port. The health check covers the registry. Use a signed sync and search as index checks. A fresh deployment contains no accounts.

## Exercise the entire path

Run this in a POSIX shell from the checkout, using a separate project and an unused port. The smoke test temporarily stops its Qdrant service and recreates both containers. It installs only temporary public keys, checks a stale search before cleanup, exercises index failure, then verifies recovery. The final command removes the test volumes.

```sh
export COMPOSE_PROJECT_NAME=guard-check-staging APP_PORT=19788
docker compose run --rm -T --no-deps api memory-guard init /state/app.db
docker compose up -d --no-build --wait
python -m scripts.smoke
docker compose down -v
```

## Operator enrollment

Back in the original shell, each holder runs keygen in a private directory. Transfer only the printed public hex to a trusted administrator. Confirm possession and tenant binding out of band. The following local example places two demonstration keys together. Separate them for real workloads.

```sh
umask 077
PRIVATE=$(mktemp -d)
GEN=$(docker compose exec -T api memory-guard info /state/app.db)
WRITE=$(memory-guard keygen "$PRIVATE/connector.key")
OPS=$(memory-guard keygen "$PRIVATE/admin.key")
docker compose exec -T api memory-guard enroll /state/app.db shop docs connector help "$WRITE"
docker compose exec -T api memory-guard enroll /state/app.db shop ops admin help "$OPS"
echo '{"source":"article-7","revision":1,"text":"Refunds take ten days."}' | memory-guard call shop docs ingest "$PRIVATE/connector.key" "$GEN"
echo '{}' | memory-guard call shop ops sync "$PRIVATE/admin.key" "$GEN"
echo '{}' | memory-guard call shop ops audit "$PRIVATE/admin.key" "$GEN"
```

The connector identity is part of the source namespace. Before rotation, withdraw any obsolete revisions under its old name. Revoking a key prevents its future commands. Previously admitted content remains subject to its explicit review and retirement state. Create a new identity for a replacement key. Use a privileged local service account for enrollment and log all access to state files.

## Wire contract

The SDK in `guard.service.client` signs one operation and takes port, Identity, private key path, trusted generation, operation and payload. For a file-backed connector, use `guard.files.document(path, source, revision)` with an explicitly selected local .md or .txt file. Choose the identifier and strictly increasing revision from the host. Bound each chunk to 16,384 characters. Send the payload as JSON to the SDK. For exact models see [service.py](../guard/service.py) and [domain.py](../guard/domain.py).

| Actor role | Operation | Payload and result |
| --- | --- | --- |
| connector or inbox | ingest | source, revision, text → immutable reference. Inbox always starts held |
| processor | derive | kind, parents, text → chunk, translation, summary or cache. Every recorded parent must qualify |
| reviewer | review, approve, withdraw | ref → escaped preview and digest, acceptance or retirement. Verify full text against the digest in the source system first |
| reader | context | refs → approved text with excluded reference reasons |
| reader | search | text, optional limit of 1–16 → Qdrant candidates checked against SQLite |
| admin | review, withdraw | ref → inspection or permanent retirement |
| admin | sync, rebuild | Optional batch size of 1–32 for sync. Rebuild queues the full tenant for reconciliation |
| admin | revoke, audit | actor to disable, or optional after sequence for a page of 100 non-audit events |

The service accepts POST /v1/challenge, /v1/exchange and /v1/call. The caller signs a service-specific canonical challenge with Ed25519. A 30-second nonce binds tenant, actor, generation, operation and SHA-256 of sorted compact JSON. The resulting opaque 45-second ticket is single use. Enforce trusted loopback access. The protocol authenticates the caller, while service authentication and confidentiality depend on the host. Check both HTTP status and decision. A 400 indicates invalid input, a 403 refused authority, and a 503 unavailable state. On uncertain completion, reconcile by reference. Repeating the same source revision and digest returns its original reference.

## Operations and recovery

- Run signed sync repeatedly until pending reaches zero, then on a schedule or after each change. The outbox stores desired work by reference. The worker recomputes current eligibility for each retry. Keep batches small because each sync holds a SQLite writer lock during vector operations. Measure actual connector lag, index lag, high-water marks, response sizes, refusal rates, holds per reviewer and disk growth. The lock serializes writes and protected reads.
- With Qdrant offline, direct reference checks use the local registry. Search fails closed. On restart retry sync. Rebuild and drain after index loss. Query candidates may be sparse when many stale items occupy the limited overfetch window. Every route into context must call this gate. A separate cache bypassing the gate is outside its protection.
- Back up with `docker compose exec -T api memory-guard backup /state/backup.db` using a new filename, then copy the snapshot out to restricted storage. Keep the active service, database and index together on one host. Stop writers before restoring. Use `memory-guard restore recovered/app.db backup.db` in a protected folder. Recovery retires every old node, disables identities and rotates the generation. Reenroll under fresh names. Verify authoritative sources, rebuild in a fresh index and regenerate derivatives before reopening. A privileged user can roll back raw volumes. Protect and checkpoint them independently.
- Drain before upgrades. Verify a new build on a disposable copy and compare active revisions and effects. Change binaries only with the compatible schema. Revert the image on failure while preserving withdrawals. Same-version restore and restart are covered. A cross-version migration and multi-host availability require client-specific work.
- Run `docker compose down` to stop and preserve state. Uninstall with `python -m pip uninstall rag-memory-poison-guard`. Enforce retention on original content, local database, index, logs, keys and snapshots. Withdrawal controls reuse. Physical erasure requires a separate retention procedure.
