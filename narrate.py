#!/usr/bin/env python3
"""Local script narration in your own cloned voice.

Thin entry point; all logic lives in the ``narrator`` package.
Run ``python3 narrate.py --help`` for the list of subcommands.
"""

import sys

from narrator.cli import main

if __name__ == "__main__":
    sys.exit(main())
