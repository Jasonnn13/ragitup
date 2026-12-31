# 0015: Two knowledge bases or assistants got the same name

- **Status:** solved
- **Symptom:** Six requests at the same moment to create a knowledge base with one name created three of them. For assistants it was five. Nobody saw an error.
- **Root cause:** The app read the names and then saved the new one. Between the two steps, other requests read the same names.
- **Solution:** Unique indexes, and the usual message if the database refuses a name ([0070](../decisions/0070-the-database-refuses-taken-names.md)).
- **Prevention:** `tests/test_names.py` creates several at the same moment, as one person and as two.
