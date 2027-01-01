# 0069: Sources are numbered in the order in which the answer cites them

- **Status:** accepted
- **Context:** The answer model cites a passage by its place among all the passages that it was given. An answer that used three of eight showed sources 1, 3 and 4, which looked as if source 2 was missing.
- **Decision:** While an answer is written, each cited passage gets the next free number: the first one cited is 1, the next new one is 2. The pieces that are streamed, the saved answer, and the saved sources all use these numbers. A passage that is cited again keeps its number. Conversations that were saved before keep the numbers they have.
- **Why:** The numbers are replaced in the one place that every channel uses, so the dashboard, the published chat, chat apps, the API and the comparison of models agree. Programs join the streamed pieces themselves, so replacing the numbers only at the end would make them point to other sources. A streamed piece that could end inside a citation waits for the next one.
- **Rejected alternatives:**
  - **Replace the numbers when an answer is shown:** each channel would have to do it, and the API would send numbers that differ from the page.
  - **Ask the model to number the passages itself:** small models would mix them up, and a wrong number is worse than a skipped one.
  - **Renumber saved conversations in a migration:** their answers and sources already agree. A program or a person may have copied an answer with its numbers, and a mistake would damage the only copy.
  - **Give passages of the same document one number:** a reader could no longer see which passage proves a sentence.
- **Consequences:** Traces in Langfuse show what the model wrote, so their numbers can differ from those in the conversation. The summary on the **Search** page keeps the numbers of the results below it.
