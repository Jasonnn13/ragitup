# RagItUp

A self-hosted dashboard where non-technical people build a RAG assistant from their own documents and embed it in their own application.

**Status:** early development. You can add documents or sync them from a website or Notion, create assistants that answer from them with sources, and publish them in a web page or in Discord. The [roadmap](docs/roadmap.md) shows what is not tested yet.

## Try it

You need [Docker](https://docs.docker.com/get-docker/) and an [OpenRouter API key](https://openrouter.ai/keys).

1. Clone this repository and open its folder.
2. Run `docker compose up`. The first start takes a few minutes.
3. Open <http://localhost:8000> and create the admin account.
4. Open **Models**, enter the OpenRouter key and choose the default models. Free ones are at the top of each list.
5. Open **Knowledge**, create a knowledge base and add files. Its **Sources** tab copies pages from a website or Notion and keeps them up to date.
6. Open **Assistants**, create one and ask it something in **Test chat**.
7. Open its **Publish** tab to get a link, a chat button for your website or a Discord bot.

The text of your files, synced pages and questions is sent to OpenRouter, which charges your account for it.

Your data is kept in Docker volumes when you stop or update the app. To stop it, run `docker compose down`. **Adding `-v` to that command deletes all data.**

## Settings

All settings are optional. To change one, copy `.env.example` to `.env` and edit it there, then run `docker compose up` again.

| Variable | Default | Purpose |
| --- | --- | --- |
| `RAGITUP_PORT` | `8000` | Port on this machine where the app opens |
| `RAGITUP_BIND` | `127.0.0.1` | Network address the app listens on. `0.0.0.0` opens it to your network |
| `RAGITUP_SECRET_KEY` | created on first start | Encrypts saved API keys and tokens. Use at least 32 random characters |
| `RAGITUP_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Host names that may be used to open the app, separated by commas |
| `RAGITUP_PRIVATE_SITES` | none | Host names in your private network that website sources may read, separated by commas |

Set `RAGITUP_SECRET_KEY` for anything beyond a trial. The key created on first start is stored next to the data it protects. If the key changes, saved API keys and tokens must be entered again.

## Open it to your network

By default only the machine that runs RagItUp can open it. Do this to let colleagues use a published assistant:

1. Create the admin account first. Until it exists, the first visitor can create it.
2. Set these in `.env`, with the name or IP address others use to reach this machine:

   ```
   RAGITUP_BIND=0.0.0.0
   RAGITUP_ALLOWED_HOSTS=localhost,127.0.0.1,ragitup.example.internal
   ```

3. Run `docker compose up -d` and open the dashboard at that address. The **Publish** tab then shows links that work for others.

**Use this on a private network only.** Anyone who can reach the app can ask a published assistant questions, without signing in. The connection is not encrypted unless you put an HTTPS proxy in front of it. A website that uses HTTPS cannot show the chat button without one.

## Development

You need [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
docker run --rm -p 127.0.0.1:6333:6333 qdrant/qdrant:v1.21.0
uv run uvicorn --factory ragitup.main:create_app --reload
```

Without Docker Compose, the app stores its data in `data/`. Two more variables apply: `RAGITUP_DATA_DIR` and `RAGITUP_QDRANT_URL`.

Run all checks before committing:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

The tests need Qdrant on `127.0.0.1:6333`, started as shown above. They use stand-ins for OpenRouter, Discord, websites and Notion. To check search quality with real models, set `RAGITUP_TEST_OPENROUTER_KEY` and run `uv run pytest tests/test_search.py`. It uses a free embedding model unless `RAGITUP_TEST_EMBEDDING` names another one.

## Documentation

- [Idea and scope](IDEA.md)
- [Roadmap](docs/roadmap.md)
- [Architecture](docs/architecture.md)
- [Decisions](docs/decisions)
- [Problems](docs/problems)
