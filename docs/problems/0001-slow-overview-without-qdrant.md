# 0001: Overview is slow while Qdrant is stopped

- **Status:** solved
- **Symptom:** With the Qdrant container stopped, the Overview page correctly reports the problem, but took 8.2 seconds to load. The check has a 2-second timeout.
- **Root cause:** Looking up the host name takes 8 seconds. Docker removes the name `qdrant` when the container stops, and httpx's timeout does not cover the lookup.
- **Solution:** `docker-compose.yml` sets a shorter lookup time for the app container with `dns_opt`. The lookup now fails after 2 seconds.
- **Prevention:** A comment beside the setting explains why it is there. No automated test covers it, because it only happens inside Docker.
