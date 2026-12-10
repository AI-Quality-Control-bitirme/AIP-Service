"""Write the committed contract: `python -m hotel_api.export_openapi` (run from mock_hotel_api/)."""

import json
from pathlib import Path

from hotel_api.main import create_app

OPENAPI_FILE = Path(__file__).parent.parent / "openapi" / "v1.json"


def render() -> str:
    return json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    OPENAPI_FILE.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {OPENAPI_FILE}")


if __name__ == "__main__":
    main()
