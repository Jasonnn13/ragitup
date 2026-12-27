# RagItUp

A self-hosted dashboard where non-technical people build a RAG assistant from their own documents and embed it in their own application.

**Status:** early development. You can add documents or sync them from a website or Notion, create assistants that answer from them with sources, and publish them in a web page or in Discord. The [roadmap](docs/roadmap.md) shows what is not tested yet.

## Try it

You need [Docker](https://docs.docker.com/get-docker/) and an API key of a model provider. The simplest is [OpenRouter](https://openrouter.ai/keys), because one key covers every type of model and some models are free.

1. Clone this repository and open its folder.
2. Run `docker compose up`. The first start takes a few minutes.
3. Open <http://localhost:8000> and create the admin account.
4. Open **Models**, add your provider and choose the default models. OpenRouter's free ones are at the top of each list.
5. Open **Knowledge**, create a knowledge base and add files. Its **Sources** tab copies pages from a website or Notion and keeps them up to date.
6. Open **Assistants**, create one and ask it something in **Test chat**.
7. In its **Tests** tab, save questions with the answers you expect, and run them after each change to see whether the answers got better.
8. Below a bad answer, open **Why is this answer bad?** to see where the right text got lost and what to change.
9. Open its **Publish** tab to get a link, a chat button for your website or a Discord bot.

The text of your files, synced pages and questions is sent to the providers of the models you choose, which charge your account for it. With models on your own machine it stays there. See [Use local models](#use-local-models).

Your data is kept in Docker volumes when you stop or update the app. To stop it, run `docker compose down`. **Adding `-v` to that command deletes all data.**

Earlier versions kept their data in an SQLite file and a folder. The first start of this version copies both into the new database and file storage. The old file and folder are kept.

## Settings

All settings are optional. To change one, copy `.env.example` to `.env` and edit it there, then run `docker compose up` again.

| Variable | Default | Purpose |
| --- | --- | --- |
| `RAGITUP_PORT` | `8000` | Port on this machine where the app opens |
| `RAGITUP_BIND` | `127.0.0.1` | Network address the app listens on. `0.0.0.0` opens it to your network |
| `RAGITUP_SECRET_KEY` | created on first start | Encrypts saved API keys and tokens. Use at least 32 random characters |
| `RAGITUP_DATABASE_PASSWORD` | `ragitup` | Password of the database, which only the app can reach. Set it before the first start, because it does not change an existing database |
| `RAGITUP_FILES_PASSWORD` | `ragitup` | Password of the file storage, which only the app can reach |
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

## Use local models

RagItUp works with Ollama, LM Studio, vLLM and other servers that follow the OpenAI API format. You need an answer model and a search model, also called an embedding model.

1. Start the server so that it accepts connections from outside itself. For Ollama, set `OLLAMA_HOST=0.0.0.0`. On a shared network, block its port for others.
2. In Ollama, set the context length to 16,000 or more, for example with `OLLAMA_CONTEXT_LENGTH=16000`. With less, it drops passages without saying so.
3. Open **Models**, add the server and keep `host.docker.internal` in the address if it runs on the same machine as Docker.

## See how answers come about

Connect [Langfuse](https://langfuse.com) at the bottom of the **Models** page to see the passages, prompts, answers, models and times of every question. Use its cloud or your own server, version 3.22 or newer. All questions, passages and answers are then sent there.

## Development

You need [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
docker run --rm -d -p 127.0.0.1:6333:6333 qdrant/qdrant:v1.21.0
docker run --rm -d -p 127.0.0.1:5432:5432 -e POSTGRES_USER=ragitup -e POSTGRES_PASSWORD=ragitup postgres:17-alpine
docker run --rm -d -p 127.0.0.1:8333:8333 -e AWS_ACCESS_KEY_ID=ragitup -e AWS_SECRET_ACCESS_KEY=ragitup chrislusf/seaweedfs:4.59 server -s3 -ip=127.0.0.1 -ip.bind=127.0.0.1 -s3.ip.bind=0.0.0.0 -volume.max=0 -master.telemetry=false
uv run uvicorn --factory ragitup.main:create_app --reload
```

These three containers lose their data when they stop. The app keeps its encryption key in `data/`. Four more variables apply: `RAGITUP_DATA_DIR`, `RAGITUP_DATABASE_URL`, `RAGITUP_QDRANT_URL` and `RAGITUP_FILES_URL`.

Run all checks before committing:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

The tests need Qdrant, PostgreSQL and SeaweedFS, started as shown above. They use stand-ins for model providers, Langfuse, Discord, websites and Notion. To check search quality with real models of OpenRouter, set `RAGITUP_TEST_OPENROUTER_KEY` and run `uv run pytest tests/test_search.py`. It uses a free embedding model unless `RAGITUP_TEST_EMBEDDING` names another one.

## Documentation

- [Idea and scope](IDEA.md)
- [Roadmap](docs/roadmap.md)
- [Architecture](docs/architecture.md)
- [Decisions](docs/decisions)
- [Problems](docs/problems)
