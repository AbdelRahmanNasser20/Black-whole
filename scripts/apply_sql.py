"""Apply a scripts/sql/*.sql file statement-by-statement in autocommit mode.

Needed for CREATE INDEX CONCURRENTLY, which Postgres refuses inside a
transaction block. Splits on ';' — keep migration files free of ';' inside
string literals.
"""
import pathlib
import sys


def split_statements(sql: str) -> list[str]:
    """The statement bodies main() runs. Whole-line `--` comments are dropped
    FIRST, so a ';' in a comment never splits a statement (040's header did);
    then the text is split on ';'. Keep ';' out of string literals and out of
    trailing comments. tests/web/test_live_feed_timeouts.py checks every migration."""
    code = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
    return [s.strip() for s in code.split(";") if s.strip()]


def main(path: str) -> None:
    from automation import config  # noqa: F401  (loads .env)
    from automation import db

    stmts = split_statements(pathlib.Path(path).read_text())
    conn = db.connect(autocommit=True)
    try:
        for body in stmts:
            print(f"→ {body[:70]}…")
            conn.execute(body)
    finally:
        conn.close()
    print("ok")


if __name__ == "__main__":
    main(sys.argv[1])
