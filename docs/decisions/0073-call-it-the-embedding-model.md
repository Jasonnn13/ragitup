# 0073: The dashboard says "embedding model"

- **Status:** accepted
- **Context:** The dashboard called the model that turns text into vectors the "search model". Model providers, their price lists and RAGFlow call it an embedding model, so people could not match the two.
- **Decision:** Pages, messages, Langfuse steps and the guides say "embedding model". The Models page still explains it in plain words: "Finds passages by meaning."
- **Why:** People choose this model from a list of a provider, so the name has to be the one they see there. One name is also easier to look up.
- **Rejected alternatives:**
  - **Keep "search model":** it needs no technical word, but nobody outside RagItUp uses it. It can also be mistaken for the ranking model, which takes part in the search too.
  - **Show both names:** longer labels everywhere, and two names for one thing.
- **Consequences:**
  - Older decisions and problems keep the words "search model". They mean the same model.
  - In Langfuse, traces from before the change keep the step name "Search model".
