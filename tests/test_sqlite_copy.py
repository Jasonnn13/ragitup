import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.crypto import open_vault
from ragitup.db import Connection, migrate, single
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from ragitup.sqlite_copy import TABLES, copy_from_sqlite
from tests.conftest import ADMIN, KEY, Outside

SCHEMA = (Path(__file__).parent / "sqlite_schema_10.sql").read_text(encoding="utf-8")

# At least one row in every table. The knowledge base with the ID 7 was deleted.
DATA = """
INSERT INTO session VALUES ('hash', 1, 1);
INSERT INTO default_model VALUES ('llm', '3:acme/chat'), ('embedding', '3:acme/embed');
INSERT INTO provider_model VALUES (3, 'llm', 'acme/own');
INSERT INTO knowledge_base (id, name, embedding_model) VALUES (2, 'Handbook', '3:acme/embed'),
    (7, 'Old', '3:acme/embed');
DELETE FROM knowledge_base WHERE id = 7;
INSERT INTO source VALUES (1, 2, 'notion', 'Wiki', '', '', x'00ff', 24, 1, 0, 4102444800);
INSERT INTO sync_run (id, source_id, started_at, status) VALUES (4, 1, 1700000000, 'done');
INSERT INTO document (id, knowledge_base_id, name, kind, size, status, error)
    VALUES (5, 2, 'Straße\t"a\\b".pdf', 'pdf', 12, 'failed', 'Damaged.');
INSERT INTO document (id, knowledge_base_id, name, kind, size, status, source_id, external_id,
    outdated) VALUES (6, 2, 'Leave', 'txt', 5, 'ready', 1, 'page', 1);
INSERT INTO chunk (id, document_id, position, text, enabled, point_id)
    VALUES (9, 6, 1, 'Line one' || char(10) || 'line two' || char(0) || '.', 0, 'point');
INSERT INTO job (id, document_id, attempts, run_after) VALUES (8, 5, 1, 4102444800);
INSERT INTO assistant VALUES (3, 'HR', 'H', '', 'Hello', 'Help', 'Kind', '', '', 1, 0.1, NULL,
    NULL, NULL, '{knowledge}', '', 'None', 1, 0, 20, 30, 64, 8);
INSERT INTO assistant_knowledge_base VALUES (3, 2);
INSERT INTO conversation (id, assistant_id, channel, token) VALUES (1, 3, 'web', 'token');
INSERT INTO message (id, conversation_id, question, answer, unanswered, rating)
    VALUES (1, 1, 'Days?', '25 [1].', 0, -1);
INSERT INTO citation VALUES (1, 1, 9, 'Leave', 'Line one');
INSERT INTO publication (assistant_id, public_id, published) VALUES (3, 'public', 1);
INSERT INTO discord_bot VALUES (3, x'01');
INSERT INTO langfuse VALUES (1, 'https://cloud.langfuse.com', 'pk', x'02');
INSERT INTO test_question VALUES (1, 3, 'Days?', '25', '');
INSERT INTO test_run (id, assistant_id, status) VALUES (1, 3, 'done');
INSERT INTO test_result (run_id, test_id, question, expected, document_name, status, correct)
    VALUES (1, 1, 'Days?', '25', '', 'checked', 0);
"""


@pytest.fixture
def old_file(config: Config) -> Path:
    """The database file of an installation that used SQLite until now."""
    config.data_dir.mkdir()
    key = open_vault(None, config.data_dir).encrypt(KEY)
    path = config.data_dir / "ragitup.db"
    with closing(sqlite3.connect(path)) as old:
        old.executescript(SCHEMA)
        password = PasswordHasher().hash(ADMIN["password"])
        old.execute("INSERT INTO account VALUES (1, ?, ?)", (ADMIN["username"], password))
        address = "https://openrouter.ai/api/v1"
        old.execute(
            "INSERT INTO provider VALUES (3, 'openrouter', 'OpenRouter', ?, ?)", (address, key)
        )
        old.commit()
        old.executescript(DATA)
    return path


def test_every_value_is_copied(old_file: Path, db: Connection) -> None:
    migrate(db)
    before = old_file.read_bytes()
    copy_from_sqlite(db, old_file)
    with closing(sqlite3.connect(old_file)) as old:
        old.row_factory = sqlite3.Row
        for table in TABLES:
            rows = [dict(row) for row in old.execute(f"SELECT * FROM {table}")]  # noqa: S608
            for row in rows:
                if table == "account":
                    row |= {"is_admin": True, "disabled": False}
                if table == "chunk":
                    row |= {"keywords": "", "questions": "", "summary": "", "labels": {}}
                    row["text"] = row["text"].replace("\0", "")
                    row["revision"] = 1  # Newer than the old file.
                if table == "knowledge_base":
                    row |= {"pdf_reader": "fast", "heading_level": 0, "combine_sections": True}
                    row |= {"skip_page_edges": False, "skip_contents": False, "read_scans": True}
                    row |= {"tables_apart": False, "table_context": 50}
                    row |= {"name_weight": 0, "priority": 0, "part_size": 0}
                    row |= {"write_keywords": 0, "write_questions": 0, "write_summary": False}
                    row |= {"picture_limit": 0, "picture_prompt": ""}
                    row |= {"avatar": "", "description": "", "language": ""}
                if table in {"knowledge_base", "assistant"}:
                    row |= {"owner_id": 1, "is_public": False}
                if table == "document":
                    row |= {"pages": "", "enabled": True, "columns": ""}
                if table == "source":
                    row |= {"page_limit": 2000, "account": ""}
                if table == "assistant":
                    row["keep_days"] = 0  # Newer too.
                    row |= {"find_keywords": False, "languages": ""}
                    row |= {"allow_files": False, "allow_web": False}
                    row |= {"allow_thorough": False, "max_searches": 5}
                    row |= {"thorough_prompt": "", "filter_model": ""}
                    row |= {"file_filter": "", "filter_missing": False}
                    row["picture_model"] = ""
                if table == "citation":
                    row |= {"attached": False, "url": ""}
                if table == "message":
                    row["web_question"] = ""
                    row["files_in_part"] = False
                if table == "test_run":
                    row |= {"llm": "", "thorough": False, "search_web": False}
                if table == "discord_bot":
                    row |= {"thorough": False, "search_web": False}
                if table == "conversation":
                    row["visitor"] = ""
                if table == "publication":
                    row |= {"title": "", "footer_link": "", "own_colors": False}
                    row |= {"hide_picture": False, "whole_answers": False}
                    row |= {"background": "#faf9f5", "text_color": "#1f1e1b"}
                    row |= {"header_color": "#ebe6da", "footer_color": "#ebe6da"}
            copied = db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()  # noqa: S608
            assert rows
            assert copied == sorted(rows, key=lambda row: str(list(row.values())[:2])), table
    assert old_file.read_bytes() == before


def test_ids_of_deleted_rows_stay_used(old_file: Path, db: Connection) -> None:
    migrate(db)
    copy_from_sqlite(db, old_file)
    query = (
        "INSERT INTO knowledge_base (owner_id, name, embedding_model) VALUES (1, 'New', '')"
        " RETURNING id"
    )
    assert single(db, query)["id"] == 8
    query = "INSERT INTO job (document_id) VALUES (5) RETURNING id"
    assert single(db, query)["id"] == 9


@pytest.mark.empty_database
def test_app_continues_with_the_old_data_and_copies_it_only_once(
    old_file: Path, config: Config, outside: Outside, index: Index
) -> None:
    def start() -> TestClient:
        app = create_app(config, httpx.MockTransport(outside), index)
        return TestClient(app, follow_redirects=False)

    with start() as client:
        assert client.post("/login", data=ADMIN).status_code == 303
        assert "Handbook" in client.get("/knowledge").text
        # Proves that the saved API key can still be read.
        response = client.post("/models/connections/3/test")
        assert response.headers["location"].endswith("notice=working")
        assert client.post("/knowledge/2/delete").status_code == 303
    with start() as client:
        client.post("/login", data=ADMIN)
        assert "Handbook" not in client.get("/knowledge").text


def test_file_from_an_older_version_is_refused(old_file: Path, db: Connection) -> None:
    migrate(db)
    with closing(sqlite3.connect(old_file)) as old:
        old.execute("PRAGMA user_version = 9")
    with pytest.raises(RuntimeError, match="older version"):
        copy_from_sqlite(db, old_file)
    assert single(db, "SELECT count(*) AS count FROM account")["count"] == 0
