#!/usr/bin/env python3
"""Backfill existing SQLite audits, risk flags, and message facts into ClickHouse Cloud OLAP tables.

Usage:
    backend/.venv/bin/python backend/scripts/backfill_clickhouse.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.services.clickhouse_olap import ClickHouseOLAPSync
from app.store import SQLiteStore


def main() -> int:
    settings = Settings.from_env()
    store = SQLiteStore(settings.db_path)
    olap = ClickHouseOLAPSync()
    try:
        result = olap.backfill_from_sqlite(store)
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("ok") else 1
    finally:
        olap.close()
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
