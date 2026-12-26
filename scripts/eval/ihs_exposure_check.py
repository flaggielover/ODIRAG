"""Recompute both EV-1 bindings from independently pinned private exports."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import ihs_exposure as exposure
import independent_set as ihs

ROLES = ("registry", "manifest", "traces")


def require(ok: bool) -> None:
    if not ok:
        raise ValueError("inconsistent projection")


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def receipt(args: argparse.Namespace) -> dict[str, Any]:
    raw = args.receipt.read_bytes()
    require(sha(raw) == args.expect_receipt_sha256)
    data = ihs.load_strict_json(raw.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != {*ROLES, "development"}:
        raise ValueError("invalid receipt")
    require(isinstance(data["development"], list))
    return data


def snapshot(source: Path, target: Path) -> str:
    # Parse exactly the bytes checked, even if the exporter rotates its files.
    digest = hashlib.sha256()
    with source.open("rb") as src, target.open("xb") as dest:
        target.chmod(ihs.PRIVATE_MODE)
        while chunk := src.read(65536):
            dest.write(chunk)
            digest.update(chunk)
    return digest.hexdigest()


def projection(args: argparse.Namespace, folder: Path) -> tuple[set[str], set[str]]:
    expected = receipt(args)
    for name in ROLES:
        require(snapshot(getattr(args, name), folder / name) == expected[name])
    paths = [folder / f"dev-{i}" for i in range(len(args.development))]
    pins = [
        snapshot(src, path) for src, path in zip(args.development, paths, strict=True)
    ]
    require(sorted(pins) == sorted(expected["development"]))
    seen = exposure.trace_documents(folder / "manifest", folder / "traces")
    for path in paths:
        seen.update(
            exposure.identifier(row["document_id"])
            for row in exposure.rows(path, {"document_id"})
        )
    return exposure.expand(folder / "registry", seen)


def verify(args: argparse.Namespace) -> None:
    pub = ihs.load_strict_json(args.commitment.read_bytes().decode("utf-8"))
    require(not ihs.published_problems(pub))
    require(
        pub["tier"] == "formal"
        and pub["commitment_sha256"] == args.expect_commitment_sha256
    )
    items = pub["item_sha256"]
    canonical = "\n".join(f"{k} {items[k]}" for k in sorted(items))
    require(sha(canonical.encode()) == pub["set_sha256"])
    with tempfile.TemporaryDirectory() as folder:
        documents, families = projection(args, Path(folder))
    for role, values in (
        ("exposed_documents", documents),
        ("exposed_families", families),
    ):
        raw = ("\n".join(sorted(values)) + "\n").encode("utf-8")
        require(pub["bindings"][role] == [sha(raw)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in (*ROLES, "commitment", "receipt"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--development", action="append", type=Path, required=True)
    parser.add_argument("--expect-commitment-sha256", required=True)
    parser.add_argument("--expect-receipt-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        verify(args)
    except (
        ValueError,
        OSError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        print("Exposure check failed. No records released.", file=sys.stderr)
        return 2
    print(json.dumps({"scope": "exposure_bindings_only", "release_authorized": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
