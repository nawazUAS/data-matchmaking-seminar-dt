"""Vercel-Entry-Point (Root Directory = Repo-Root).

Das Backend bleibt das Paket `backend` (relative Imports); `data/`, `frontend/` und `images/`
liegen neben dem Paket und werden über `vercel.json` ins Function-Bundle aufgenommen.
Lokaler Start bleibt `.venv/bin/python -m backend`.
"""

from __future__ import annotations

from backend.main import app

__all__ = ["app"]
