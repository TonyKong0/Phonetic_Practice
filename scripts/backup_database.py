#!/usr/bin/env python3
"""Create an integrity-checked, atomic SQLite backup and prune old copies."""

import argparse
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database_utils import consistent_backup, integrity_check, sha256_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--retention-days", type=int, default=7)
    args = parser.parse_args()
    if args.retention_days < 1:
        parser.error("--retention-days 必须至少为 1")
    if not args.database.is_file():
        parser.error(f"数据库不存在：{args.database}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = args.output_dir / f"phonics-{stamp}.sqlite3"
    consistent_backup(args.database, destination)
    integrity_check(destination)
    checksum = sha256_file(destination)
    sidecar = Path(f"{destination}.sha256")
    temporary_sidecar = Path(f"{sidecar}.tmp-{os.getpid()}")
    temporary_sidecar.write_text(f"{checksum}  {destination.name}\n", encoding="ascii")
    os.replace(temporary_sidecar, sidecar)

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.retention_days)
    for backup in args.output_dir.glob("phonics-*.sqlite3"):
        modified = datetime.fromtimestamp(backup.stat().st_mtime, timezone.utc)
        if modified < cutoff and backup != destination:
            backup.unlink()
            Path(f"{backup}.sha256").unlink(missing_ok=True)

    print(f"backup={destination}")
    print(f"sha256={checksum}")
    print("integrity=ok")


if __name__ == "__main__":
    main()
