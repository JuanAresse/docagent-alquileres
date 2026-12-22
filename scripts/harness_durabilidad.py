#!/usr/bin/env python
"""Punto de entrada del harness de durabilidad P6 (ticket 21)."""

from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "src") not in sys.path:
    sys.path.insert(0, str(RAIZ / "src"))

from docagent.harness.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
