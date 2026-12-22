"""Open the control window. Add --hidden to start straight in the notification area."""

import sys

from jungle_display.app import main

raise SystemExit(main(["gui", *sys.argv[1:]]))
