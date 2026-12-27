# 0033: One request for keywords and translations

- **Status:** accepted
- **Context:** A long question hides its important words, and a question in another language than the files shares no words with them. The answer model can help with both, but each request costs time and money.
- **Decision:**
  - Each assistant can ask the answer model for keywords, translations or both, in one request before the search. Both are off by default.
  - A passage only has to match the question, one translation or the keywords. The best match counts.
  - Keywords are compared with the words of a passage, not with its meaning.
  - A reply that cannot be read is ignored, and the search uses the question alone.
- **Why:**
  - The keyword score is the share of words that are found. If all words were counted together, each added word would lower the score, and good passages would fall below the lowest score.
- **Rejected alternatives:**
  - **One request each, as in RAGFlow:** twice the cost for the same model and the same question.
  - **Together with completing a follow-up question:** most questions are not follow-ups, and a free model does one thing at a time more reliably.
- **Consequences:** A few common keywords can give many passages a high keyword score. The meaning then decides between them.
