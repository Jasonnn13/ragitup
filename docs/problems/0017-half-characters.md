# 0017: Half an emoji stopped answers and the processing of files

- **Status:** solved
- **Symptom:** An answer ended with "Something unexpected went wrong", and the log had `UnicodeEncodeError: 'utf-8' codec can't encode character '\ud83d' in position 4: surrogates not allowed`. The same text in the error message of a provider ended the background thread, so no file was processed until the app was restarted. A PDF with such a character failed.
- **Root cause:** JSON and PDFs store an emoji as two halves. Some services send the halves in separate pieces of an answer or cut a text between them, and some PDFs contain only one. Python keeps such a half but cannot save or send it. Background work caught only errors of the database, so any other error while saving a failure ended its thread.
- **Solution:** `characters.py` joins two halves and replaces a single one with "�". It is used for answers and messages of model providers, for the text of files and for everything saved in the database. Background work logs every error and goes on.
- **Prevention:** `tests/test_broken_characters.py`.
