"""Allow ``python -m cachesim``."""

import sys

from cachesim.cli import main

if __name__ == "__main__":
    sys.exit(main())
