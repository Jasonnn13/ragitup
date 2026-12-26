# 0002: Connections to localhost are slow on Windows

- **Status:** solved
- **Symptom:** The test suite took more than five minutes and ran into its time limit. There was no error message.
- **Root cause:** On Windows, `localhost` is tried as an IPv6 address first. Docker publishes Qdrant's port only on `127.0.0.1`, so every new connection waited before it fell back to IPv4.
- **Solution:** The tests and the default of `RAGITUP_QDRANT_URL` use `127.0.0.1`.
- **Prevention:** Use `127.0.0.1` instead of `localhost` for services on the same machine.
