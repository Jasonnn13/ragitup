# 0003: Small files and large requests could exhaust the app

- **Status:** solved
- **Symptom:** Found in a security review, not in use. A small Word file could take up all memory, and a visitor who was not signed in could fill the disk.
- **Root cause:**
  - The size check trusted the size written in the Word file, but python-docx unpacks everything that is really there.
  - python-docx repeats a merged table cell for every column it claims to cover. This also repeated text in normal files.
  - PDFs had no limit on pages or text.
  - FastAPI stores an uploaded form before it runs the sign-in check.
- **Solution:** Files are unpacked only up to their stated size, merged cells are read once per row, and pages and text are limited. Requests are refused by their stated size, and files are read only after the sign-in check.
- **Prevention:** Tests cover each case. A new file type needs the same limits, and a new upload page must read the form after the sign-in check, as `get_uploads` does.
