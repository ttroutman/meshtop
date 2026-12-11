"""systemd Accept=yes entry point. All paths and operations are fixed."""
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/meshtop/meshtop.pyz")
from meshtop.helper import serve
from meshtop.radio import Archive, Stats

token = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "stats-token"
serve(sys.stdin.buffer, sys.stdout.buffer, Stats(8000, token, True),
      Archive(Path("/var/lib/openhop_repeater/repeater.db")))
