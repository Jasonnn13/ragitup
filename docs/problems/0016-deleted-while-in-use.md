# 0016: Deleting something in use looked like a fault of the app

- **Status:** solved
- **Symptom:** Someone asked an assistant a question or uploaded a file, and someone else deleted the assistant or the knowledge base before the answer or the file was saved. The page said "Something unexpected went wrong", and the log had `ForeignKeyViolation: insert or update on table "conversation" violates foreign key constraint`.
- **Root cause:** A request looks up what it needs once, at its start. Nothing handled the database's refusal to save a row whose owner is gone.
- **Solution:** Pages answer that this may have been deleted, the chat says that it was deleted, and the API answers with status 404. Bots stay silent, as before. A test run whose assistant was deleted ends quietly. Before, its error let the runs of other assistants wait for 30 seconds.
- **Prevention:** `tests/test_deleted_meanwhile.py`.
