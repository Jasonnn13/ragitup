# 0029: Read PDFs with Docling, in a program of its own

- **Status:** accepted
- **Context:** Splitting by heading and by table row needs to know what is a heading and what is a table. A PDF does not say this. pypdf returns only lines of text, and loses the columns of a table.
- **Decision:** There are two PDF readers, and each knowledge base chooses one. The thorough one is Docling, with its models for page layout and tables. The fast one is pypdf. New knowledge bases start with the thorough one, and existing ones keep the fast one. Docling runs on the processor, as a separate program for each file. Its models are part of the Docker image.
- **Why:**
  - Docling recognizes headings, columns, tables, page headers and page footers with models that run locally, so no document leaves the machine. Its license is MIT.
  - A program of its own gives its 2.5 GB of memory back after each file. A crash or a file that takes too long does not stop the app.
  - PDFs come from anywhere, and Docling reads them with native code. The program gets no password or key.
  - With the models in the image, the first PDF needs no download.
- **Rejected alternatives:**
  - **pdfplumber:** small, but it only gives positions of characters and lines. We would have to write the rules for headings and columns.
  - **PyMuPDF:** fast, but its AGPL license would apply to RagItUp as a whole.
  - **Docling as a fifth container:** a web service of its own keeps its memory all the time, and is one more thing to run.
  - **Only the thorough reader:** long PDFs without structure would take minutes for nothing, and small machines could not read any PDF.
- **Consequences:**
  - The Docker image grows from 0.8 to 3.6 GB.
  - Reading takes 1 to 5 seconds for each page instead of a fraction of a second, and Docker needs about 3 GB of free memory.
  - Docling puts centered lines, such as titles, in the wrong place on some pages. `layout.py` corrects this.
  - Scanned pages are still not read.
