"""Write the README preview from the offline renderer. No station inputs."""
import os
import time
from html import escape
from pathlib import Path
from unittest.mock import patch

from meshtop.demo import Demo
from meshtop.view import View


def main():
    os.environ["TZ"] = "UTC"
    time.tzset()
    with patch("time.time", return_value=1764930867):
        data = Demo().sample()
    rows = View("Demo station", True, ()).frame(data, 88, 20)
    colors = {
        "title": ("#081923", "#65e5e9"),
        "nav": ("#63dde8", None),
        "head": ("#ffffff", "#244c78"),
        "select": ("#08242b", "#6fe1a5"),
        "muted": ("#8edaaa", None),
        "warn": ("#fac574", None),
    }
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 480" role="img">',
        '<title>MeshTop running in demo mode</title>',
        '<rect width="920" height="480" rx="12" fill="#0b1623"/>',
        '<g font-family="DejaVu Sans Mono,Menlo,Consolas,monospace" font-size="16" xml:space="preserve">',
    ]
    for n, (style, text) in enumerate(rows):
        color, band = colors.get(style, ("#e0eaf6", None))
        y = 20 + n * 22
        if band:
            out.append(f'<rect x="14" y="{y}" width="892" height="22" fill="{band}"/>')
        text = text.rstrip()
        if text:
            encoded = escape(text).replace(" ", "&#160;")
            out.append(f'<text x="20" y="{y + 16}" fill="{color}" '
                       f'textLength="{10*len(text)}" lengthAdjust="spacingAndGlyphs">{encoded}</text>')
    out.extend(["</g>", "</svg>", ""])
    (Path(__file__).resolve().parents[1] / "docs" / "top.svg").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    main()
