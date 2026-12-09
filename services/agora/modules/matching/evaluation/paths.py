"""Default on-disk home of the evaluation tool (outside git)."""
from __future__ import annotations

from pathlib import Path

DEFAULT_HOME = Path.home() / ".cache" / "agora-matching-eval"  # change with --cache-dir / --out
