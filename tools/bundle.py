"""Build a standalone zipapp from this project's package only."""
import zipapp
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "dist" / "meshtop.pyz"
out.parent.mkdir(exist_ok=True)
zipapp.create_archive(
    root / "src", out, interpreter="/usr/bin/env python3",
    main="meshtop.cli:entrypoint",
    filter=lambda p: p.parts[0] == "meshtop" and (p.suffix == ".py" or p.name == "GUIDE.md"),
)
print(out)
