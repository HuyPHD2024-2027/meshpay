#!/usr/bin/env python3
"""Compatibility entrypoint; prefer python3 -m meshpay."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from meshpay.__main__ import main
if __name__ == "__main__":
    raise SystemExit(main())
