"""Prepare a saved browser collection for the existing normalized import endpoint."""

import argparse
import hashlib
import json
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from scripts.x_public_io import write_json


def prepare(report: dict, source_id: UUID, basis: str, output: Path) -> int:
    """Write deterministic import pages for one source; raise ValueError on invalid reports."""
    if report["platform"] != "xiaohongshu" or not basis.strip():
        raise ValueError("Expected a Xiaohongshu export and a retention basis")
    rows = []
    for key, post in sorted(report["posts"].items()):
        note = post["observations"]["xiaohongshu"]
        if (
            post["post_id"] != key
            or note["source_url"] != f"https://www.xiaohongshu.com/explore/{key}"
        ):
            raise ValueError("Inconsistent note ID")
        rows.append(
            {
                "platform": "xiaohongshu",
                "source_ref": str(source_id),
                "external_content_id": key,
                "title": note["title"],
                "body_text": note["body_text"],
                "source_url": note["source_url"],
                "retention_basis": basis,
            }
        )
    output.mkdir(parents=True, exist_ok=True)
    for offset in range(0, len(rows), 100):
        documents = rows[offset : offset + 100]
        digest = hashlib.sha256(json.dumps(documents, sort_keys=True).encode()).hexdigest()
        operation = str(uuid5(NAMESPACE_URL, f"{source_id}/{digest}"))
        write_json(
            output / f"{operation}.json", {"operation_id": operation, "documents": documents}
        )
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--source-id", type=UUID, required=True)
    parser.add_argument("--basis", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    print(f"Prepared {prepare(report, args.source_id, args.basis, args.output)} notes")


if __name__ == "__main__":
    main()
