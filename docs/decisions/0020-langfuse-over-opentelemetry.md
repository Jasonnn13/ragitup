# 0020: Traces go to Langfuse over plain HTTP

- **Status:** accepted
- **Context:** A builder should be able to see what happened in each answer. RAGFlow sends this to Langfuse. Langfuse has replaced the interface that RAGFlow uses with the OpenTelemetry format.
- **Decision:** Record the steps of each question ourselves and send them as OpenTelemetry JSON with httpx, from a background thread. Nothing is recorded in the database, and nothing is sent until an admin connects Langfuse.
- **Why:** The format is one JSON document per question. It needs no new dependency, and an answer never waits for Langfuse.
- **Rejected alternatives:**
  - **The Langfuse SDK:** brings the OpenTelemetry libraries with it and keeps global state, while the keys here can change at any time.
  - **The older ingestion interface:** deprecated.
  - **Our own trace pages:** much work for something Langfuse already does well.
- **Consequences:**
  - A trace is sent once. It is lost if Langfuse is down or the app stops at that moment. The Langfuse page shows why the latest one was not sent.
  - Full questions, passages and answers leave the app. The page says so before connecting.
  - The number of tokens is not sent, so Langfuse estimates it for models it knows.
  - Only questions to assistants are sent, not test searches or the processing of files.
