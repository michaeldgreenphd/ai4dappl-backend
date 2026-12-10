"""Write the API contract to openapi.json.

The frontend generates its typed client from this file. Run `make openapi`
after any change to a route or a schema; tests/test_openapi.py fails when the
committed file does not match the app.

Usage: python scripts/export_openapi.py [--check]
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

OUTPUT = REPO_ROOT / "openapi.json"


def render() -> str:
    app = create_app(Settings(_env_file=None, app_env="development", database_url="sqlite://"))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    text = render()
    if "--check" in sys.argv:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != text:
            print("openapi.json is out of date. Run `make openapi`.", file=sys.stderr)
            sys.exit(1)
        print("openapi.json is up to date.")
        return
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
