import time

from ragitup.assistants import store
from ragitup.db import Connection, Database
from ragitup.jobs.loop import Loop


class Cleaner(Loop):
    """Deletes old conversations of assistants that are set up that way, once an hour."""

    def __init__(self, database: Database) -> None:
        super().__init__(database, idle_seconds=3600)

    def run_next(self, db: Connection) -> bool:
        store.delete_old_conversations(db, int(time.time()))
        return False
