# 0038: Files on Notion pages become documents of their own

- **Status:** accepted
- **Context:** Notion pages often have PDFs and Office files attached. Notion gives their address only with the block they are in, and the address ends after an hour.
- **Decision:**
  - Each file in a "file" or "PDF" block becomes a document, if RagItUp can read its type. It links to its place on the page.
  - A page is only searched for files if its text mentions one. At most 100 requests are made for each page.
  - A file counts as changed when its page changed. It is then loaded and compared.
  - Pictures, recordings and files in database properties are left out.
- **Why:**
  - The readers for PDFs and Office files need the file itself, and a passage can then name the file as its source.
  - Searching every page for files would need at least one more request for each page, and Notion allows about three each second.
- **Rejected alternatives:**
  - **Adding the text of files to the page:** simple, but long files would hide the page, and headings and tables would be lost.
  - **Reading pictures too:** recognizing text takes about 10 seconds for each, and most pictures on pages have none.
- **Consequences:**
  - Files count toward the limit of 2,000 pages.
  - After the update, the next sync reads every Notion page once more, to find its files.
