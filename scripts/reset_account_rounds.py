#!/usr/bin/env python3
"""Reset selected persisted practice rounds for one learner account."""

import argparse
import sqlite3
from pathlib import Path

from database_utils import database_lock, integrity_check


def round_ids(connection, account_id):
    return [row[0] for row in connection.execute(
        """SELECT id FROM practice_rounds
           WHERE account_id = ? AND (mode = 'free' OR (mode = 'daily' AND day_number = 5 AND status = 'active'))
           ORDER BY created_at, id""",
        (account_id,),
    )]


def delete_rounds(connection, ids):
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    connection.execute(f"DELETE FROM practice_round_questions WHERE round_id IN ({placeholders})", ids)
    connection.execute(f"DELETE FROM practice_rounds WHERE id IN ({placeholders})", ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--nickname", required=True)
    parser.add_argument("--confirm", action="store_true", help="确认执行删除，而不是只显示待删除内容")
    args = parser.parse_args()
    nickname = args.nickname.strip()
    if not nickname:
        parser.error("--nickname 不能为空")
    if not args.database.is_file():
        parser.error(f"数据库不存在：{args.database}")

    integrity_check(args.database)
    with database_lock(args.database), sqlite3.connect(args.database) as connection:
        connection.row_factory = sqlite3.Row
        account = connection.execute(
            "SELECT id, nickname FROM accounts WHERE nickname = ?",
            (nickname,),
        ).fetchone()
        if not account:
            parser.error(f"没有找到昵称完全匹配的学习者：{nickname}")
        ids = round_ids(connection, account["id"])
        counts = connection.execute(
            """SELECT
                   SUM(CASE WHEN mode = 'free' THEN 1 ELSE 0 END) AS free_rounds,
                   SUM(CASE WHEN mode = 'daily' AND day_number = 5 AND status = 'active' THEN 1 ELSE 0 END) AS daily_rounds
               FROM practice_rounds
               WHERE id IN ({})""".format(",".join("?" for _ in ids) or "NULL"),
            ids,
        ).fetchone()
        question_count = 0
        if ids:
            placeholders = ",".join("?" for _ in ids)
            question_count = connection.execute(
                f"SELECT COUNT(*) FROM practice_round_questions WHERE round_id IN ({placeholders})",
                ids,
            ).fetchone()[0]

        print(f"database={args.database}")
        print(f"account_id={account['id']}")
        print(f"nickname={account['nickname']}")
        print(f"free_rounds={counts['free_rounds'] or 0}")
        print(f"active_day5_rounds={counts['daily_rounds'] or 0}")
        print(f"round_questions={question_count}")
        if not args.confirm:
            print("action=preview")
            print("重新运行并添加 --confirm 才会删除。")
            return

        delete_rounds(connection, ids)
        print("action=deleted")
        print(f"deleted_rounds={len(ids)}")
        print(f"deleted_round_questions={question_count}")
        print("preserved=attempts,xp_awards,account_stickers,review_items")


if __name__ == "__main__":
    main()
