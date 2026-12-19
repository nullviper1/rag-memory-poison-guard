"""Offline provisioning and authenticated operations on a local trusted host."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx

from .domain import ROLES, demo
from .service import (
    Identity,
    Principal,
    Service,
    client,
    generate,
    open_db,
    provision,
    unique_pairs,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="op", required=True)
    for name in ("init", "enroll", "info", "backup", "restore", "keygen", "call", "demo"):
        p = commands.add_parser(name)
        if name in ("init", "enroll", "info", "backup", "restore"):
            p.add_argument("db", type=Path)
        if name in ("keygen", "backup", "restore"):
            p.add_argument("file", type=Path)
        if name in ("enroll", "call"):
            p.add_argument("tenant")
            p.add_argument("actor")
        if name == "enroll":
            p.add_argument("role", choices=sorted(ROLES))
            p.add_argument("audience")
            p.add_argument("public_key")
        if name == "call":
            p.add_argument("operation")
            p.add_argument("key", type=Path)
            p.add_argument("generation")
            p.add_argument("--port", type=int, default=8788)

    args = parser.parse_args()
    try:
        if args.op == "demo":
            demo()
        elif args.op == "keygen":
            print(generate(args.file))
        elif args.op in ("init", "restore"):
            print(provision(args.db, args.file if args.op == "restore" else None))
        elif args.op == "info":
            print(Service(args.db).generation)
        elif args.op == "enroll":
            Service(args.db).enroll(
                Principal(
                    tenant=args.tenant, actor=args.actor, role=args.role, audience=args.audience
                ),
                args.public_key,
            )
        elif args.op == "backup":
            Service(args.db)
            args.file.touch(mode=0o600, exist_ok=False)
            with closing(open_db(args.db)) as src, closing(open_db(args.file)) as dst:
                src.backup(dst)
        elif args.op == "call":
            payload = json.load(sys.stdin, object_pairs_hook=unique_pairs)
            value = client(
                args.port,
                Identity(tenant=args.tenant, actor=args.actor),
                args.key,
                args.generation,
                args.operation,
                payload,
            )
            print(json.dumps(value, indent=2))

    except (OSError, ValueError, sqlite3.Error, httpx.HTTPError, KeyError) as exc:
        print(
            f"Operation failed ({type(exc).__name__}). Check input, identity and service health.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
