#!/usr/bin/env python
"""Smoke real opcional P6 (no corre en CI ni por defecto)."""

from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "src") not in sys.path:
    sys.path.insert(0, str(RAIZ / "src"))

from docagent.harness.smoke_real import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
