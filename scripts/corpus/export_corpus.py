"""Export approved documents as de-identified JSON lines (local experiments).

Usage (repo root):  python scripts/corpus/export_corpus.py --out corpus.jsonl
Reads ODIRAG_DATABASE_URL like the API; never prints it. --raw disables
de-identification (do not share raw exports).
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.config import Settings
from app.corpus.transfer import export_corpus, summarise
from app.database.session import DatabaseManager


async def _run(arguments: argparse.Namespace) -> None:
    database = DatabaseManager(Settings())
    try:
        async with database.session_factory() as session:
            records = list(await export_corpus(session, deidentified=not arguments.raw))
    finally:
        await database.dispose()
    with arguments.out.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    summary = summarise(records)
    print(
        json.dumps(
            {
                "documents": summary.documents,
                "masked": summary.masked,
                "deidentified": not arguments.raw,
                "out": str(arguments.out),
            },
            ensure_ascii=False,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw", action="store_true", help="skip de-identification")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
