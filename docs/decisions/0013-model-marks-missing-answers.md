# 0013: The model marks questions it cannot answer

- **Status:** accepted
- **Context:** Search almost always finds something similar, even if it does not answer the question. The builder still needs a list of unanswered questions, and people should get the configured reply.
- **Decision:** Rules that a builder cannot remove tell the model to reply with exactly `NO_ANSWER` if the passages do not answer the question. The app replaces that mark with the configured reply and marks the question as unanswered.
- **Why:** It works with every model, needs no second request, and is easy to recognize.
- **Rejected alternatives:**
  - **Only the lowest score:** a value that is high enough to stop unrelated passages also drops good ones.
  - **A second request that judges the answer:** doubles the cost and the waiting time.
  - **Structured output:** not supported by every model, and harder to stream.
- **Consequences:** It depends on the model following the rule. Greetings and small talk also get the configured reply.
