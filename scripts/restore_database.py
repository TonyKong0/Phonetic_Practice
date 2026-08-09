#!/usr/bin/env python3
"""Restore a SQLite backup without replacing a database used by the app."""

import argparse
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from database_utils import atomic_copy, consistent_backup, database_lock, integrity_check, required_checksum, verify_sha256


def wait_for_health(url, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"健康检查未通过：{url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--compose-file", type=Path)
    parser.add_argument("--service", default="app")
    parser.add_argument("--health-url")
    parser.add_argument("--health-timeout", type=int, default=30)
    parser.add_argument("--no-compose", action="store_true")
    args = parser.parse_args()
    if not args.backup.is_file():
        parser.error(f"备份不存在：{args.backup}")
    if args.no_compose and (args.compose_file or args.health_url):
        parser.error("--no-compose 不能和 Compose/health 参数同时使用")
    expected = required_checksum(args.backup, args.expected_sha256)
    integrity_check(args.backup)
    checksum = verify_sha256(args.backup, expected)

    preserved = None
    with database_lock(args.database):
        if args.database.is_file():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            preserved = args.database.with_name(f"{args.database.name}.before-restore-{stamp}")
            consistent_backup(args.database, preserved)
        atomic_copy(args.backup, args.database)
        integrity_check(args.database)

    if not args.no_compose and args.compose_file:
        subprocess.run(
            ["docker", "compose", "-f", str(args.compose_file), "restart", args.service],
            check=True,
        )
    if args.health_url:
        wait_for_health(args.health_url, args.health_timeout)

    print(f"database={args.database}")
    print(f"sha256={checksum}")
    print(f"preserved={preserved or 'none'}")
    print("integrity=ok")


if __name__ == "__main__":
    main()
