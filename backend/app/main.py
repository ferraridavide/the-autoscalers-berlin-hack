"""FastAPI entrypoint for Remote Site Check (Phase 0 skeleton)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.models import Check

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"

app = FastAPI(
    title="Remote Site Check API",
    version="0.1.0",
    description="Site Visit Copilot backend (Reonic Track, Big Berlin Hack 2026)",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "remote-site-check", "phase": 0}


@app.get("/fixtures/{name}")
def get_fixture(name: str) -> Any:
    """Serve validated Phase 0 fixtures so the frontend can build against them immediately."""
    allowed = {"check_in_progress", "check_submitted", "eval_latest"}
    if name not in allowed:
        raise HTTPException(status_code=404, detail=f"Unknown fixture: {name}")
    path = FIXTURES_DIR / f"{name}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Fixture file missing: {path.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if name.startswith("check_"):
        return Check.model_validate(data).model_dump(mode="json")
    return data
