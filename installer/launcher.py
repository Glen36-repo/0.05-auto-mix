"""Entry point for both programs: `0.05 AUTO MIX.exe` (the window) and `auto-mix.exe` (Claude's tools, set-up)."""

import sys

from auto_mix.cli import main

if __name__ == "__main__":
    sys.exit(main())
