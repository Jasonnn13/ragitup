# 0018: Unusable vectors were blamed on the wrong service

- **Status:** solved
- **Symptom:** A search model answered with `null` or `NaN` instead of numbers, as some model servers do when a model fails. The page said "The search service (Qdrant) refused a request (HTTP 400)" or "Something unexpected went wrong". A ranking with `NaN` failed with `InvalidTextRepresentation: Token "NaN" is invalid` when the answer was saved.
- **Root cause:** The app checked that the provider sent a vector for each text and a score for each passage, but not that they are numbers.
- **Solution:** The provider client checks both, so the message names the provider.
- **Prevention:** `test_unusable_vector_is_explained` and `test_ranking_without_a_number_is_explained` in `tests/test_provider_formats.py`.
