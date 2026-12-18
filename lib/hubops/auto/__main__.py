"""``python lib/hubcmd.py auto ...``: the command line of ``./hub auto``."""
import sys

from .main import main

sys.exit(main(sys.argv[1:]))
