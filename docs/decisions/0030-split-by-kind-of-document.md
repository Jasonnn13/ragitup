# 0030: Split by the kind of document, and name the headings in each passage

- **Status:** accepted
- **Context:** General splitting cuts at a length. The sentence "The limit is 120 euros per night" then no longer says which city it is about. Builders know what kind of document they have, but not what a pattern for headings is.
- **Decision:** The builder chooses the kind of document: manual, paper, book, or laws and contracts. Passages start at headings, and each begins with the headings above it, such as "Chapter 3 > Leave". Word styles, Markdown and Docling say what a heading is. In plain text, words such as "Article 5" and numbers such as "2.1" do. Three more ways make one passage of each table row, each PDF page or the whole file.
- **Why:**
  - The headings are part of the text, so both kinds of search and the answer model use them without other changes. In a prepared guide for four offices, the right passage was in the top 5 for 20 of 20 questions, and for 9 with general splitting.
  - Names of documents need no explanation.
  - Short neighboring sections are joined by default, because very short passages are hard to find by meaning. Articles of laws are not joined.
- **Rejected alternatives:**
  - **Let a model find the sections:** costs a request for each part of a file, and the result changes from run to run.
  - **Own patterns for headings:** powerful, but nothing for people without technical knowledge. It is in the backlog.
  - **Refuse a file without headings:** a folder often holds a few of them. They are split like General, and the file list says so.
- **Consequences:**
  - The headings use some of the size of each passage.
  - Docling does not say the level of a heading, so it is guessed from words and numbers. Headings without either can end up one level too low or too high.
  - The words for headings are English.
