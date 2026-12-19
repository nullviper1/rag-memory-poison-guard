"""Exercise the running service in a dedicated disposable Compose project."""

import os
import secrets
import subprocess  # nosec B404
import tempfile
from pathlib import Path
from typing import Any

from guard.service import Identity, client, generate


def compose(*args: str) -> str:
    command = ["docker", "compose", *args]
    raw = subprocess.check_output(command, timeout=150, text=True)  # nosec B603
    return raw.strip()


def check(ok: bool) -> None:
    if not ok:
        raise RuntimeError("service decision mismatch")


def main() -> None:
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("guard-check-"):
        raise SystemExit("Choose a disposable guard-check- project")

    def operator(op: str, *args: str) -> str:
        return compose("exec", "-T", "api", "memory-guard", op, "/state/app.db", *args)

    generation = operator("info")
    tenant = "test-" + secrets.token_hex(4)
    port = int(os.environ.get("APP_PORT", "8788"))
    with tempfile.TemporaryDirectory() as tmp:

        def enroll(role: str) -> None:
            operator("enroll", tenant, role, role, "support", generate(Path(tmp) / role))

        def call(actor: str, op: str, /, **kw: Any) -> dict[str, Any]:
            return client(
                port, Identity(tenant=tenant, actor=actor), Path(tmp) / actor, generation, op, kw
            )

        import httpx

        for role in ("connector", "processor", "reader", "reviewer", "admin", "inbox"):
            enroll(role)
        source = call(
            "connector", "ingest", source="returns", revision=1, text="Returns need a receipt."
        )["reference"]
        parent = source
        for kind in ("chunk", "summary", "cache"):
            parent = call(
                "processor",
                "derive",
                parents=[parent],
                kind=kind,
                text="Keep a receipt for returns.",
            )["reference"]
        other = call("connector", "ingest", source="delivery", revision=1, text="Track a parcel.")[
            "reference"
        ]
        check(
            call("inbox", "ingest", source="note", revision=1, text="Customer request")["decision"]
            == "held"
        )
        check(call("admin", "sync")["pending"] == 0)
        check(len(call("reader", "search", text="returns", limit=10)["context"]) == 5)
        check(call("reviewer", "withdraw", ref=source)["affected"] == 4)
        stale = call("reader", "search", text="returns", limit=10)
        check(len(stale["excluded"]) == 4 and [x["ref"] for x in stale["context"]] == [other])
        compose("stop", "qdrant")
        try:
            call("admin", "sync")
        except httpx.HTTPStatusError as error:
            check(error.response.status_code == 503)
        else:
            raise RuntimeError("index outage not detected")
        check(call("reader", "context", refs=[parent])["decision"] == "empty")
        compose("up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "100")
        check(call("admin", "sync")["processed"] == 4)
        final = call("reader", "search", text="returns", limit=10)
        check(not final["excluded"] and [x["ref"] for x in final["context"]] == [other])
        check(call("admin", "revoke", actor="reader")["decision"] == "revoked")
        print(
            "5 visible before withdrawal, 4 stale candidates excluded, 1 retained. Four pending removals reconciled after restart."
        )
        check(bool(call("admin", "audit")["events"]))


if __name__ == "__main__":
    main()
