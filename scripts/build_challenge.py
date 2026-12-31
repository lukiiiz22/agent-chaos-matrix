"""Build an offline bilingual challenge from 256 observed worker histories."""

import json
from pathlib import Path

from verify_reduction import capture

ROOT = Path(__file__).resolve().parents[1]


def main():
    source = ROOT / "scripts" / "booking"
    data = capture()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = (source / "index.html").read_text(encoding="utf-8")
    for key, name in (("__STYLE__", "style.css"), ("__APP__", "app.js")):
        page = page.replace(key, (source / name).read_text(encoding="utf-8"))
    (ROOT / "docs" / "booking.html").write_text(page.replace("__DATA__", payload), encoding="utf-8")


if __name__ == "__main__":
    main()
