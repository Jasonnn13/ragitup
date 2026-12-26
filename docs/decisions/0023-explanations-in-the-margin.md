# 0023: Every page has its work on the left and a margin on the right

- **Status:** accepted
- **Context:** The first dashboard had a sidebar and one narrow column. The project owner found it unattractive. Sources stood below an answer, away from the sentence they prove, and long forms mixed fields with explanations.
- **Decision:** Pages have a top bar and two columns. The left one holds the work: answers, files, forms. The margin holds what explains it: sources, scores, help and rarely used actions. Names, answers and text from documents use a serif typeface. Everything the app itself says uses a sans-serif one. The chat on web pages has the same layout.
- **Why:** A reader can check an answer without leaving it, as with notes in the margin of a book. One layout for all pages is easy to learn, and the typeface shows what comes from the documents and what comes from the app.
- **Rejected alternatives:**
  - **Keep the sidebar and change colors:** four links do not need a column of their own, and the space for sources would be missing.
  - **Cards on a grid:** they make everything equally important and leave little room for text, which is what this app shows most.
  - **A component library:** a new dependency for a few forms and lists.
- **Consequences:** On screens narrower than 58rem the margin moves below the work, so sources again stand under their answer. Every new page has to decide what belongs in the margin.
