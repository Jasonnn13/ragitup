# 0005: A search in a test once found nothing

- **Status:** open
- **Symptom:** `test_failed_sync_keeps_the_content_and_shows_the_reason` failed once in a full run: `AssertionError: assert '25 vacation days' in ''`. The page had been processed, and search should have found it. The app logged no error. Later `test_name_of_a_file_helps_to_find_its_passages` failed in the same way, in a full run while the machine had almost no free memory.
- **Root cause:** unknown. The test did not show whether the search failed with a message or really found nothing.
- **Solution:** none yet. It did not happen again in 5 full runs under the same load and 270 runs of the affected tests. Ruled out: a search that misses new entries while old ones are deleted (1,122 searches), two workers on one database, Qdrant closing idle connections, and requests that Qdrant refused during the repeated runs.
- **Prevention:** All tests that read passages now fail with the message on the search page, if there is one. The next failure will show whether Qdrant answered too late.
