#!/usr/bin/env python3
"""vmsh: commands and file transfers into a Windows VM over its emulated serial port. Run with --help.

Stdlib only; works with `python3 -I` (the package next to this file is put on sys.path explicitly)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vmshlib.cli import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
