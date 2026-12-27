# 0032: Search small passages next to the whole ones

- **Status:** accepted
- **Context:** The meaning of a long passage is a mix of everything in it, so one detail hardly counts. Short passages are found more exactly, but give the answer model too little text.
- **Decision:**
  - A knowledge base can have a size for small passages. Each longer passage is then also split into parts of this size, with an entry of their own in the search index.
  - The whole passage keeps its entry. Its meaning score is the best of its own and that of its parts. The keyword score is still that of the whole passage.
  - Whole passages and parts are looked up separately, each with the full number of passages to compare.
  - Only whole passages are shown, edited, cited and given to the answer model.
  - It is off unless the builder turns it on.
- **Why:**
  - Everything that was found before is still found, because the parts only add to it.
  - Many parts of one passage cannot push other passages out of the comparison.
- **Rejected alternatives:**
  - **Only the parts in the index, as in RAGFlow:** half the cost for the search model. But parts lose the heading above them, and a question about the passage as a whole matches none of them well.
  - **Parts as passages with a parent:** each page, count, explanation and citation would have to tell the two apart.
  - **On by default:** with stand-in vectors it found no more than before, and it has not been tried with a real search model.
- **Consequences:** The search model gets about twice as much text, and the index has several times as many entries.
