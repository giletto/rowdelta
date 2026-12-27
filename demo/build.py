"""Build the GitHub Pages demo, including a useful initial report without JS."""

import sys
from html import escape
from shutil import copyfile

from runtime import DEMO, ROOT, SITE, build_runtime


def build() -> None:
    sys.path.insert(0, str(ROOT))
    from entry import compare

    build_runtime(
        [
            "rowdelta/__init__.py",
            "rowdelta/compare.py",
            "rowdelta/model.py",
            "rowdelta/render.py",
            "rowdelta/report.css",
        ]
    )
    for name in ("demo.css", "demo.js"):
        copyfile(DEMO / name, SITE / name)
    copyfile(ROOT / "rowdelta" / "report.css", SITE / "report.css")
    inputs = {
        name: (ROOT / "examples" / f"{name}.csv").read_text(encoding="utf-8")
        for name in ("fills", "settlements")
    }
    initial = compare(inputs)
    template = (DEMO / "index.html").read_text(encoding="utf-8")
    page = template.replace("{{report}}", initial["body"])
    for name, value in inputs.items():
        page = page.replace("{{" + name + "}}", escape(value))
    (SITE / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build()
