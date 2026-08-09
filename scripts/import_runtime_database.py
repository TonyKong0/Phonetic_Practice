#!/usr/bin/env python3
"""Import a validated SQLite backup into an explicitly supplied runtime path."""

import argparse
from pathlib import Path

from database_utils import atomic_copy, database_lock, integrity_check, required_checksum, verify_sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"备份不存在：{args.source}")
    expected = required_checksum(args.source, args.expected_sha256)
    integrity_check(args.source)
    checksum = verify_sha256(args.source, expected)
    with database_lock(args.database):
        atomic_copy(args.source, args.database)
        integrity_check(args.database)
    print(f"database={args.database}")
    print(f"sha256={checksum}")
    print("integrity=ok")


if __name__ == "__main__":
    main()
