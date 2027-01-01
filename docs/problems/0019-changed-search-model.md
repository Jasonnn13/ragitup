# 0019: A search model that changed was blamed on Qdrant

- **Status:** solved
- **Symptom:** A provider gave a search model with the same name vectors of another length. Questions and new files failed with "The search service (Qdrant) refused a request (HTTP 400)", and files were tried five times.
- **Root cause:** Qdrant keeps one collection for each search model, with a fixed length of vectors. The app passed on the refusal without its reason.
- **Solution:** The message says that the search model changed and what to do. Files fail at once. The app does not replace the old vectors by itself, because a single wrong answer of the provider would then delete the vectors of all files.
- **Prevention:** `test_search_model_that_changed_is_explained` in `tests/test_search.py`.
