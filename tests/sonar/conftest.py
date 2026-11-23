"""Sonar is its own package (``sonar/pawabase_sonar``) with Textual as an optional extra: its tests find it there and skip without Textual."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("textual")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sonar"))
