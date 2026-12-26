# 0008: One app process with a job table

- **Status:** accepted
- **Context:** Reading files, embedding and syncing are too slow for a web request. The Discord bot needs a permanent connection.
- **Decision:** Run the web app, one background worker and the Discord bot in a single process. Keep pending work in a `job` table in SQLite.
- **Why:** There is only one app container to run and debug, and jobs survive a restart because they are stored in the database.
- **Rejected alternatives:**
  - **Celery or RQ with Redis:** proven for large workloads, but adds two more containers.
  - **FastAPI background tasks alone:** simplest, but work is lost when the app stops.
- **Consequences:** The app must run with exactly one web worker. Slow parsing has to run in a separate thread so that pages and the bot stay responsive. Files are processed one at a time.
