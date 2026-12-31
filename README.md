# RagItUp

A self-hosted dashboard where non-technical people build a RAG assistant from their own documents and embed it in their own application.

**Status:** early development. You can add documents or sync them from websites, Notion, GitHub, Google Drive, Slack or a mailbox, create assistants that answer from them with sources, and publish them in a web page, in Discord, in Telegram or to your own programs. The [roadmap](docs/roadmap.md) shows what is not tested yet.

## Try it

You need [Docker](https://docs.docker.com/get-docker/) with 4 GB of memory and 6 GB of free disk space, and an API key of a model provider. The simplest is [OpenRouter](https://openrouter.ai/keys), because one key covers every type of model and some models are free.

1. Clone this repository and open its folder.
2. Run `docker compose up`. The first start downloads about 3 GB, which can take several minutes.
3. Open <http://localhost:8000> and create the first account.
4. Open **Models**, add your provider and choose the default models. OpenRouter's free ones are at the top of each list.
5. Open **Knowledge**, create a knowledge base for the kind of documents you have, and add files: PDF, Word, Excel, PowerPoint, web pages, emails, text, Markdown or CSV. Its **Sources** tab copies content from websites, Notion, GitHub, Google Drive, Slack or a mailbox and keeps it up to date.
6. Open **Assistants**, create one and ask it something in **Test chat**. Not sure which model to use? **Compare answer models** there shows the answers of up to three next to each other.
7. In its **Tests** tab, save questions with the answers you expect, and run them after each change to see whether the answers got better.
8. Below a bad answer, open **Why is this answer bad?** to see where the right text got lost and what to change.
9. Open its **Publish** tab to get a link, a chat button for your website, or a bot for Discord or Telegram. Anyone on Telegram can find a bot by its username, so for internal knowledge, let it answer only chosen people and groups.

With many files, define labels such as “Department” or “Valid until” in the **Labels** tab of a knowledge base. The answer model can fill them in for new files. The file list can then be filtered by them, and several files can be changed at once. In its settings, an assistant can be limited to files with certain labels, such as those that are still valid today.

In a knowledge base that is split as **Table**, a label can take its value from a column. Search and assistants can then be limited to matching rows, such as “Price is at most 100”.

To let people ask about their own files, open the **Settings** of an assistant and turn on **Let people attach files to a question** under **Advanced**. The files count only for that conversation. People can attach them in the chats, in Discord and Telegram, and programs can send them through the API. Of files with more than about 20 pages, only the passages that fit the question are used.

To make diagrams, charts and photos count too, choose a **Picture model** on the **Models** page. Then set how many pictures of each file are described, in the **Settings** of a knowledge base. The descriptions are found like any other passage. People can then also attach pictures to a question, if the assistant accepts files.

To let people search the web too, an admin connects [Tavily](https://tavily.com) on the **Models** page. Then turn on **Let people search the web too** in the same settings. A globe appears beside the question. Only questions asked with it are sent to Tavily, never files or answers.

For questions that need several files, turn on **Let people choose a thorough answer** there. A magnifying glass appears beside the question. With it, the answer model looks at what was found and searches again for what is missing. Such answers take longer and cost more, so each counts as several questions towards the hourly limit.

In Discord and Telegram there are no such buttons. In the **Publish** tab, choose for each bot whether it searches the web and gives thorough answers.

To look something up yourself, open **Search**. It searches several knowledge bases without an assistant and can sum up what it finds.

The text of your files, synced pages, attached files and questions is sent to the providers of the models you choose, which charge your account for it. With models on your own machine it stays there. See [Use local models](#use-local-models).

Your data is kept in Docker volumes when you stop or update the app. To stop it, run `docker compose down`. **Adding `-v` to that command deletes all data.** See [Back up your data](#back-up-your-data).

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
| `RAGITUP_PRIVATE_SITES` | none | Host names in your private network that website and email sources may read, separated by commas |

Set `RAGITUP_SECRET_KEY` for anything beyond a trial. The key created on first start is stored next to the data it protects. If the key changes, saved API keys and tokens must be entered again.

## Work with others

Open **Accounts** at the side of the **Overview** page, add a person and send them the link that appears. With it they choose their own password. It works once, for 3 days. The app must be [open to your network](#open-it-to-your-network) for this.

- **Builders** work with knowledge bases and assistants.
- **Admins** can also manage accounts, models, web search, Langfuse and backups.

Each knowledge base and assistant is **private** or **public**, which its owner chooses when creating it or in its settings. Private ones open only for the owner, not even for admins. Public ones can be used and changed by everyone with an account. To let people without an account ask questions, publish an assistant.

If someone forgets their password, create a new link on their page. Have a second admin, because nobody else can do this for the only one.

## Use it from your programs

The **API** tab of an assistant or a knowledge base creates a key and shows examples to copy.

- **Ask an assistant** from any program that works with OpenAI. Change its address to `http://localhost:8000/api/v1`, its key, and its model to the name of the assistant. Answers come with their sources. Add `"thorough": true` or `"web": true` to a request for a thorough answer or a web search, if the assistant allows it.
- **Search a knowledge base**, and add, list and delete its files.

A key opens only the assistant or knowledge base it was created for. It stops working when you revoke it, on its last day, or when the person who created it loses access. Whoever has a key can spend on your model accounts, so never put one in a web page.

## Open it to your network

By default only the machine that runs RagItUp can open it. Do this to let colleagues sign in or use a published assistant:

1. Create the first account. Until it exists, the first visitor can create it.
2. Set these in `.env`, with the name or IP address others use to reach this machine:

   ```
   RAGITUP_BIND=0.0.0.0
   RAGITUP_ALLOWED_HOSTS=localhost,127.0.0.1,ragitup.example.internal
   ```

3. Run `docker compose up -d` and open the dashboard at that address. The **Publish** tab then shows links that work for others.

**Use this on a private network only.** Anyone who can reach the app can ask a published assistant questions, without signing in. The connection is not encrypted unless you put an HTTPS proxy in front of it. A website that uses HTTPS cannot show the chat button without one.

## Back up your data

**Download:** open **Backup** at the side of the **Overview** page and download one file with everything: settings, documents, passages, conversations and tests. It contains your documents as readable text, so keep it in a safe place.

**Restore:** choose the file on the same page. **This replaces everything in the app, including all accounts.** In a new installation, first create any account, which is then replaced by the one from the backup. Search works at once, because no text has to be sent to a model again. Do not keep the old installation running if it has a Discord or Telegram bot, or both will answer.

**Encryption key:** it is not in the backup. Without it, only the saved API keys and tokens have to be entered again. To keep it, write down your `RAGITUP_SECRET_KEY`. If you never set one, copy the key that the app created:

```
docker compose cp app:/data/secret.key .
```

In another installation, set the content of that file as `RAGITUP_SECRET_KEY` before you restore the backup. Do not store the key together with the backup.

**Updates:** when an update changes the database, the app first saves a copy of it. You find these copies on the **Backup** page. They do not contain files, so download a full backup before an update too.

## Delete conversations

The **Questions** tab of an assistant deletes a single conversation, all of them, or automatically those whose last question is older than a number of days. Copies in Langfuse and in backups are not deleted.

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
docker run --rm -d -p 127.0.0.1:8333:8333 -e AWS_ACCESS_KEY_ID=ragitup -e AWS_SECRET_ACCESS_KEY=ragitup chrislusf/seaweedfs:4.59 server -s3 -ip=127.0.0.1 -ip.bind=127.0.0.1 -s3.ip.bind=0.0.0.0 -volume.max=0 -master.volumeSizeLimitMB=256 -master.telemetry=false
uv run uvicorn --factory ragitup.main:create_app --reload
```

These three containers lose their data when they stop. The app keeps its encryption key in `data/`. Four more variables apply: `RAGITUP_DATA_DIR`, `RAGITUP_DATABASE_URL`, `RAGITUP_QDRANT_URL` and `RAGITUP_FILES_URL`.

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

GitHub runs the same checks for every push (`.github/workflows/checks.yml`).

The tests need Qdrant, PostgreSQL and SeaweedFS, started as shown above. `tests/test_layout.py` runs the real Docling. The others use stand-ins for model providers, Tavily, Langfuse, Discord, Telegram and the data sources. To check search quality with real models of OpenRouter, set `RAGITUP_TEST_OPENROUTER_KEY` and run `uv run pytest tests/test_search.py`. It uses a free embedding model unless `RAGITUP_TEST_EMBEDDING` names another one.

## Documentation

- [Idea and scope](IDEA.md)
- [Roadmap](docs/roadmap.md)
- [Architecture](docs/architecture.md)
- [Decisions](docs/decisions)
- [Problems](docs/problems)

## License

[MIT](LICENSE). The models, packages and programs that RagItUp uses have [their own licenses](docs/licenses.md).
