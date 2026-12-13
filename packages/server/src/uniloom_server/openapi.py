# Copyright (c) 2024-2026, Harry Huang
# @ BSD 3-Clause License
"""Offline OpenAPI schema export CLI for frontend TypeScript client generation."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from uniloom_server.app import create_app


def main(argv: Sequence[str] | None = None) -> int:
    """Exports the deterministic UTF-8 OpenAPI JSON schema to stdout or a target file."""
    parser = argparse.ArgumentParser(description="Export UniLoom OpenAPI schema JSON")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Optional output file path; writes to stdout when omitted.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    schema = create_app(discover_plugins=False, mount_frontend=False).openapi()
    payload = json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        sys.stdout.buffer.write(payload.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
