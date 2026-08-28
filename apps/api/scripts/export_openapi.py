"""Exports the live FastAPI schema to apps/api/openapi.yaml — the Sprint 0
"OpenAPI draft" deliverable (§39).

The running app (app.main.app) is the source of truth; this file is a
snapshot for API review and the engineering backlog, not hand-maintained.
Re-run this after any route change rather than editing openapi.yaml by hand
— it will just get overwritten and drift from what the app actually serves.

    python -m scripts.export_openapi
"""

import yaml

from app.main import app


def main() -> None:
    schema = app.openapi()
    with open("openapi.yaml", "w") as f:
        yaml.safe_dump(schema, f, sort_keys=False, default_flow_style=False)
    print(f"Wrote openapi.yaml ({len(schema.get('paths', {}))} paths)")


if __name__ == "__main__":
    main()
