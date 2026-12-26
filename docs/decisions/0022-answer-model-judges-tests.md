# 0022: The assistant's answer model judges its test answers

- **Status:** accepted
- **Context:** A test compares an answer with an expected one. The same facts can be written in many ways, so comparing the text does not work. The builder should not have to set up anything first.
- **Decision:** After each test question, the assistant's own answer model gets the question, the expected answer and the given answer, and replies CORRECT or WRONG with a reason. Whether the right file was found is checked without a model. Results count only when the model gave a clear verdict.
- **Why:** It works with the models that are already connected, and the reason helps the builder to see whether the verdict makes sense.
- **Rejected alternatives:**
  - **Similarity of embeddings:** “25 days” and “30 days” are nearly the same to an embedding model.
  - **A separate model for judging:** often better, but one more choice before the first test. It can be added later.
  - **A score from 1 to 10:** models give the same answer different scores, and a builder cannot tell what a 7 means.
- **Consequences:** Each test needs two requests to the answer model. A weak model also judges weakly, and changing the answer model changes the judge, so the scores of two different models are not strictly comparable.
