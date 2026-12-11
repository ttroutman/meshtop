"""Verify that the deliverable runs without the source directory or site packages."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

bundle = Path(__file__).resolve().parents[1] / "dist/meshtop.pyz"
with ZipFile(bundle) as archive:
    if archive.read("LICENSE") != (bundle.parents[1] / "LICENSE").read_bytes():
        raise SystemExit("Bundle license differs from the project license")
with tempfile.TemporaryDirectory() as temp:
    target = shutil.copy(bundle, temp)
    for index, view in enumerate(("top", "packets", "neighbors", "channels", "contacts", "g3",
                                  "senders", "reach"), 1):
        run = subprocess.run(
            [sys.executable, "-I", "-S", target, "--demo", "--snapshot", "--view", view],
            cwd=temp, check=True, timeout=10, stdout=subprocess.PIPE, text=True,
        )
        if "DEMO" not in run.stdout or f"[{index} {view}]" not in run.stdout.lower():
            raise SystemExit(f"Unexpected {view} screen")
        print(view, "OK")
