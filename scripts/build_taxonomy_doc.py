"""Generate docs/TAXONOMY.md from the newest taxonomy seed file.

Usage: python scripts/build_taxonomy_doc.py [--check]
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app.taxonomy.doc import render_taxonomy_markdown  # noqa: E402
from app.taxonomy.loader import parse_taxonomy_file, taxonomy_files  # noqa: E402

OUTPUT = REPO_ROOT / "docs" / "TAXONOMY.md"


def render() -> str:
    newest = taxonomy_files(REPO_ROOT / "taxonomy")[-1]
    return render_taxonomy_markdown(parse_taxonomy_file(newest), newest.name)


def main() -> None:
    text = render()
    if "--check" in sys.argv:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != text:
            print("docs/TAXONOMY.md is out of date. Run `make taxonomy-doc`.", file=sys.stderr)
            sys.exit(1)
        print("docs/TAXONOMY.md is up to date.")
        return
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
