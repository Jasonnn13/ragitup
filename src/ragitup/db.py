import sqlite3
from pathlib import Path

MIGRATIONS = Path(__file__).parent / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    # FastAPI may open and close a request's connection in different threads.
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def migrate(connection: sqlite3.Connection, directory: Path = MIGRATIONS) -> None:
    """Apply each numbered SQL file that is newer than the database, one transaction per file."""
    current = connection.execute("PRAGMA user_version").fetchone()[0]
    for file in sorted(directory.glob("*.sql")):
        version = int(file.name.split("_")[0])
        if version <= current:
            continue
        sql = file.read_text(encoding="utf-8")
        try:
            connection.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        except sqlite3.Error:
            connection.rollback()
            raise
