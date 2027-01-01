# Development

You need [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
docker run --rm -d --tmpfs /qdrant/storage:size=1g -p 127.0.0.1:6333:6333 qdrant/qdrant:v1.21.0
docker run --rm -d --tmpfs /var/lib/postgresql/data:size=1g -p 127.0.0.1:5432:5432 -e POSTGRES_USER=ragitup -e POSTGRES_PASSWORD=ragitup postgres:17-alpine -c fsync=off -c max_wal_size=128MB
docker run --rm -d --tmpfs /data:size=1g -p 127.0.0.1:8333:8333 -e AWS_ACCESS_KEY_ID=ragitup -e AWS_SECRET_ACCESS_KEY=ragitup chrislusf/seaweedfs:4.59 server -s3 -ip=127.0.0.1 -ip.bind=127.0.0.1 -s3.ip.bind=0.0.0.0 -volume.max=0 -master.volumeSizeLimitMB=64 -master.telemetry=false
uv run uvicorn --factory ragitup.main:create_app --reload
```

These three containers keep their data in memory, so tests do not fill the disk. They lose it when they stop. The app keeps its encryption key in `data/`. Four more variables apply: `RAGITUP_DATA_DIR`, `RAGITUP_DATABASE_URL`, `RAGITUP_QDRANT_URL` and `RAGITUP_FILES_URL`.

The first PDF read with the thorough reader downloads about 700 MB of models from Hugging Face, and the first scan or photo another 32 MB from ModelScope. To keep them in a folder of your choice, run these commands and set `DOCLING_ARTIFACTS_PATH` to it:

```bash
uv run docling-tools models download layout tableformer -o <folder>
uv run docling-tools models download rapidocr --rapidocr-backend-lang torch:ch -o <folder>
```

Run all checks before committing:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

GitHub runs the same checks for every push ([`checks.yml`](../.github/workflows/checks.yml)).

The tests need Qdrant, PostgreSQL and SeaweedFS, started as shown above. Each one gets its own copy of a database that already has all tables. A test that needs a new installation has the marker `empty_database`. `tests/test_layout.py` runs the real Docling. `tests/test_scripts.py` opens pages in Edge, Chrome or Chromium, and is skipped if none is installed ([0072](decisions/0072-test-scripts-in-an-installed-browser.md)). The others use stand-ins for model providers, Tavily, Langfuse, Discord, Telegram and the data sources. To check search quality with real models of OpenRouter, set `RAGITUP_TEST_OPENROUTER_KEY` and run `uv run pytest tests/test_search.py`. It uses a free embedding model unless `RAGITUP_TEST_EMBEDDING` names another one.
