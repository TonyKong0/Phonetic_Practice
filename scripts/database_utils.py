"""Shared safety primitives for Sound Step SQLite backup workflows."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path


def acquire_database_lock(database, error_message=None, shared=False):
    """Acquire the non-blocking lock shared by the application and maintenance scripts."""
    lock_path = Path(f"{database}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+")
    try:
        import fcntl

        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(handle.fileno(), mode | fcntl.LOCK_NB)
    except (BlockingIOError, OSError) as exc:
        handle.close()
        raise RuntimeError(error_message or f"数据库正在运行，拒绝覆盖：{database}") from exc
    return handle


def release_database_lock(handle):
    """Release a handle returned by acquire_database_lock."""
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass
    try:
        handle.close()
    except (OSError, ValueError):
        pass


@contextmanager
def database_lock(database):
    """Acquire the same non-blocking lock held by the application."""
    handle = acquire_database_lock(database)
    try:
        yield
    finally:
        release_database_lock(handle)


def integrity_check(database):
    database = Path(database)
    if not database.is_file():
        raise FileNotFoundError(database)
    with sqlite3.connect(database) as connection:
        result = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if str(result).lower() != "ok":
        raise RuntimeError(f"SQLite integrity_check 失败：{result}")
    return result


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path, expected):
    actual = sha256_file(path)
    if expected and actual.lower() != expected.strip().lower():
        raise RuntimeError(f"SHA-256 校验失败：期望 {expected}，实际 {actual}")
    return actual


def read_sidecar(path):
    sidecar = Path(f"{path}.sha256")
    if not sidecar.is_file():
        return None
    return sidecar.read_text(encoding="ascii").strip().split()[0]


def required_checksum(path, supplied=None):
    """Return an operator-supplied checksum or the backup's SHA-256 sidecar."""
    checksum = supplied or read_sidecar(path)
    if not checksum:
        raise RuntimeError(f"缺少 SHA-256 校验值：{path}")
    return checksum


def atomic_copy(source, target):
    source = Path(source)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)[1])
    try:
        shutil.copyfile(source, temporary)
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def consistent_backup(source, target):
    source = Path(source)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)[1])
    try:
        with sqlite3.connect(source) as source_connection, sqlite3.connect(temporary) as target_connection:
            source_connection.backup(target_connection)
            target_connection.commit()
        integrity_check(temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
