#!/usr/bin/env python3
"""Compatibility entrypoint. Prefer python3 -m meshpay run benchmark."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from meshpay.experiments.benchmark import runner
if __name__ == "__main__":
    runner.main()
else:
    sys.modules[__name__] = runner
