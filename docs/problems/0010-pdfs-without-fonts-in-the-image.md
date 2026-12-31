# 0010: Headings were lost in PDFs that bring no fonts

- **Status:** solved
- **Symptom:** Only in Docker, the title "Staff Handbook" of a test PDF was read as a picture instead of a heading, and a drawing lost its caption. `test_headings_columns_and_tables_are_recognized` and `test_drawing_without_text_is_located[False]` failed there and passed on Windows.
- **Root cause:** A PDF may name a common font such as Helvetica without containing it. Many programs that create invoices and reports do so. Docling then draws the page with a font of the computer, but the image had none, so the layout model saw empty boxes instead of letters. The text itself was complete. PDFs that contain their fonts were not affected.
- **Solution:** The image contains the Liberation fonts (4 MB), which Docling looks for by name. Files read before need "Process all files again" in the settings of the knowledge base to get better headings.
- **Prevention:** The checks on GitHub run these tests on Linux with the same fonts.
