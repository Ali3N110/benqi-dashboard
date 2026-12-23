#!/usr/bin/env python3
"""Daily pipeline entry point: fetch, derive, validate, publish to /data. Exit codes: 0 ok, 1 error, 2 validation failed.
Pass --force to rebuild a day that was already published."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from benqi.build import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
