# 0012: Stream answers as lines of JSON

- **Status:** accepted
- **Context:** An answer should appear while it is written. At the end, the page also needs the sources, and an error can happen halfway.
- **Decision:** The chat request returns one JSON object per line: pieces of text, then the finished answer as HTML, or an error. A small script, `static/chat.js`, reads them with `fetch`.
- **Why:** The browser supports it without a library, the question can be sent with POST so that it stays out of logs, and the embedded chat can use the same script.
- **Rejected alternatives:**
  - **HTMX:** fits pages that swap whole parts, not text that grows and is then replaced.
  - **Server-sent events with `EventSource`:** can only send GET requests, so questions would end up in logs.
  - **WebSocket:** a permanent connection in both directions, which one question and one answer do not need.
- **Consequences:** The chat does not work without JavaScript. A proxy in front of the app must not hold responses back until they are complete.
