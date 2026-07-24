"""
app/db/session.py
Thin re-export shim — the canonical async engine/session/Base live in
app/core/database.py. This module exists so `from app.db.session import get_db`
keeps working for any code (or docs) that references the conventional path.
"""
from __future__ import annotations

from app.core.database import AsyncSessionLocal, Base, engine, get_db, init_db

__all__ = ["AsyncSessionLocal", "Base", "engine", "get_db", "init_db"]
