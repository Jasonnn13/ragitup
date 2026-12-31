# 0009: Docker Compose to run the project

- **Status:** accepted. [0061](0061-publish-the-image-on-github.md) adds a ready-made image
- **Context:** People should be able to try the project easily. It needs the app and a Qdrant server ([0006](0006-qdrant-for-knowledge-search.md)).
- **Decision:** Provide a `Dockerfile` for the app and one `docker-compose.yml` that starts both containers. `docker compose up` works on a fresh clone without editing any file.
- **Why:** Testers need only Docker, not Python or Qdrant, and everyone runs the same versions.
- **Rejected alternatives:**
  - **Manual installation only:** testers would have to install Python, uv and Qdrant themselves.
  - **One container with both services:** a single container to start, but harder to update and debug.
  - **Publishing a ready-made image now:** faster first start, but needs a registry and a release process. It is in the backlog.
- **Consequences:**
  - The first start is slower, because the app image is built locally.
  - Data is kept in Docker volumes, so it survives restarts and updates. `docker compose down -v` deletes it.
  - If `RAGITUP_SECRET_KEY` is not set, the app creates a key on first start and saves it in its data volume. This is convenient for testing, but anyone who copies the volume also gets the key. Real installations should set it in `.env`.
  - The app is reachable only from the same machine by default, because the first visitor creates the admin account.
