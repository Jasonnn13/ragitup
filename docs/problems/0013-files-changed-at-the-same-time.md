# 0013: Deleting files while they were processed again failed

- **Status:** solved
- **Symptom:** "The database cannot be used right now" or "Something unexpected went wrong", if somebody deleted files at the moment somebody else processed the same files again. The log had `DeadlockDetected`, or `ForeignKeyViolation` for the table `job`.
- **Root cause:** Processing again locked the job and then its file. Deleting locked the file and then its jobs, so both could wait for each other. If the file was gone first, its new job pointed to nothing.
- **Solution:** Both lock the files first, in the order of their IDs, and leave out files that no longer exist.
- **Prevention:** `test_file_can_be_deleted_while_it_is_processed_again` in `tests/test_worker.py`. Code that changes several files at once calls `lock_documents` first.
