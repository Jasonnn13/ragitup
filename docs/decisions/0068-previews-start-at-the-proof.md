# 0068: The preview of a source starts at the sentence that proves the answer

- **Status:** accepted
- **Context:** The margin showed the first 160 characters of each passage. Those are often a title or an unrelated sentence, so a reader had to open every source to check an answer.
- **Decision:** The preview starts at the sentence that shares the most important words with the text in front of the source's number. If no sentence shares any, it starts at the beginning.
- **Why:** It needs no request to a model, works for saved conversations, and uses the word matching that search already has.
- **Rejected alternatives:**
  - **Let the answer model quote the sentence:** more tokens for each answer, and small models quote wrongly.
  - **Compare vectors of sentences:** a request to the search model for each answer.
  - **Mark the sentence in the opened passage:** it would look like a proof, although it is only a good guess.
- **Consequences:** An answer in another language than the passage shares few words with it, so the preview then starts at the beginning.
