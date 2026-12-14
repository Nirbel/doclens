"""Run an eval cases file from the command line and write the report as JSON.

Run from `api/`:
    uv run python -m scripts.run_eval ../eval/cases.example.json --out ../eval/report.json

The documents named in the cases must already be in the library: upload them in the web app
(for the shipped cases, press *Try the example manual* there).
The same `run_eval` powers `POST /eval/run`.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.config import get_settings
from app.evaluate import CasesFile, run_eval
from app.models import OWNER_WORKSPACE
from app.services import ServicesUnavailable, build_services


async def main(cases_path: Path, out_path: Path, workspace: str) -> int:
    spec = CasesFile.model_validate_json(cases_path.read_text(encoding="utf-8"))
    settings = get_settings()
    try:
        services = await build_services(settings)
    except ServicesUnavailable as error:
        print(error, file=sys.stderr)
        return 1
    async for event in run_eval(spec, services.retriever, services.engine, settings, workspace):
        if event["type"] == "case":
            print(f"[{event['done']}/{event['total']}] {event['result']['id']}")
        else:
            out_path.write_text(
                json.dumps(event["report"], indent=2, ensure_ascii=False), encoding="utf-8"
            )
            print(json.dumps(event["report"]["metrics"], indent=2))
            print(f"report written to {out_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--out", type=Path, default=Path("report.json"))
    parser.add_argument("--workspace", default=OWNER_WORKSPACE)
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    sys.exit(asyncio.run(main(args.cases, args.out, args.workspace)))
