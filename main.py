#!/usr/bin/env python3
"""Entry point: python main.py --demo  (dry-run, synthetic data)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from forex_bot.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
