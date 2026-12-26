# 0001: Overview is slow while Qdrant is stopped

- **Status:** open
- **Symptom:** With the Qdrant container stopped, the Overview page correctly reports the problem, but took 8.2 seconds to load. The check has a 2-second timeout.
- **Root cause:** Probably the host name lookup. Docker removes the name `qdrant` when the container stops, and httpx's timeout does not cover looking up a name. Not confirmed.
- **Solution:** None yet. Only this page is affected, and only during an outage.
- **Prevention:** None yet. Look at it again in Phase 2, when more pages depend on Qdrant.
