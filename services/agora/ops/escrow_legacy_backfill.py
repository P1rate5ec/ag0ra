"""Review (and, with --apply, run) the legacy group-wallet escrow backfill (agora/modules/escrow/legacyfund.py).

    python -m agora.ops.escrow_legacy_backfill                 # dry run: what would be backfilled / quarantined
    python -m agora.ops.escrow_legacy_backfill --apply         # write it (idempotent: done deals are skipped)

The migration d9e0f1a2b3c4 runs the same function once; this script is for review before the upgrade and for
re-running after staff fixed a quarantined deal (clear its `meta.legacy_funding` first). Output: ids, amounts and
reasons only (no names or memos).
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Legacy group-wallet escrow backfill (dry run by default)")
    parser.add_argument("--apply", action="store_true", help="write the postings and quarantine marks")
    args = parser.parse_args(argv)
    from agora.core.db import get_engine
    from agora.modules.escrow.legacyfund import backfill

    engine = get_engine()
    with engine.connect() as conn:
        report = backfill(conn, apply=args.apply)
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
    sys.stdout.write(json.dumps({"applied": args.apply, **report}, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
