# Roadmap

**Current phase: 5, Data sources.** Status: built, waiting for a test with a real Notion workspace. The stack is described in [architecture.md](architecture.md).

Phases 1 to 5 make up the first version: one complete path from content to a published assistant. The reasons behind the project are in [IDEA.md](../IDEA.md).

| Phase | Result | Status |
| --- | --- | --- |
| 1. Foundation | An admin signs in and connects OpenRouter | Done, except for a test with a real OpenRouter key |
| 2. Knowledge | Uploaded files become searchable passages | Done, except for a test with a real OpenRouter key |
| 3. Assistants | An assistant answers with sources | Done, except for tests with a real OpenRouter key and with a person who has not seen the app |
| 4. Publishing | The assistant works in a web page and in Discord | Done, except for a test with a real Discord bot |
| 5. Data sources | Content syncs from a website and Notion | Current |

A phase starts only when the previous one meets its exit criteria and the project owner agrees.

## Phase 1: Foundation

**Goal:** the app runs on one machine, and an admin can sign in and connect a model provider.

- [x] Set up the Python project with formatting, linting, type checks and tests
- [x] Add a `Dockerfile` and `docker-compose.yml` that start the app and Qdrant with `docker compose up`
- [x] Keep data in Docker volumes, and create the encryption key on first start if none is set
- [x] Apply versioned database migrations on start
- [x] Create the admin account on first start, then sign in and out
- [x] Build the dashboard layout and navigation
- [x] Add an OpenRouter connection: name, API key, connection test
- [x] Store credentials encrypted
- [x] Choose the default LLM, embedding and rerank models from OpenRouter's lists, free ones first, and try them
- [x] Write `README.md`
- [x] Add `.env.example`

**Exit criteria**

- On a machine with only Docker and Git, cloning the project and running `docker compose up` leads to a working first-time setup page, without editing any file.
- Accounts and settings are still there after `docker compose down` and `docker compose up`.
- If Qdrant is not reachable, the dashboard says so instead of failing without a reason.
- Every page except sign-in and first-time setup redirects a visitor who is not signed in.
- A valid OpenRouter key passes the connection test. An invalid one shows a clear error.
- The saved key does not appear in the database file, the logs or any page as plain text.

## Phase 2: Knowledge

**Goal:** a builder uploads files and can see what the assistant will find in them.

- [x] Create, rename and delete knowledge bases
- [x] Upload PDF (with a text layer), Word, plain text, Markdown and CSV files
- [x] Process files in the background, with a status and a readable error for each file
- [x] Choose how files are split when creating a knowledge base
- [x] General chunking: size, overlap and delimiters
- [x] Q&A parsing: one chunk for each question and answer
- [x] Embed chunks and index them in Qdrant for vector and keyword search
- [x] View, search, edit, add, enable, disable and delete chunks
- [x] Hybrid search: similarity threshold, keyword weight, rerank candidates, Top N and rerank model
- [x] Retrieval test screen showing passages and scores

**Exit criteria**

- One file of each supported type goes from upload to "ready".
- A damaged file, an empty file and a scanned PDF each end in "failed" with a reason a non-technical person understands.
- Restarting the app or Qdrant during processing does not lose a file or leave it stuck.
- For a prepared set of at least 20 questions, the right passage is in the top 5 results for at least 80% of them.
- Editing or disabling a chunk changes the next search.

## Phase 3: Assistants

**Goal:** a builder creates an assistant that answers from chosen knowledge and shows its sources.

- [x] Create, edit and delete assistants: name, avatar, description, greeting, knowledge bases and LLM
- [x] Simple form for purpose and tone, with every other setting under "Advanced"
- [x] Model settings: temperature, top P, presence penalty and frequency penalty
- [x] Answer settings: system prompt, prompt variables, reply when nothing is found, show citations
- [x] Retrieval settings for each assistant
- [x] Multi-turn optimization
- [x] Test chat with streamed answers and clickable citations
- [x] Save conversations and mark unanswered questions

**Exit criteria**

- A new assistant works with default settings, without opening "Advanced".
- Every citation opens the passage it refers to.
- When nothing relevant is found, the assistant gives the configured reply and does not call the LLM.
- An assistant never returns a passage from a knowledge base it is not assigned to. A test covers this.
- Someone who has not seen the app builds a working assistant in under 30 minutes, after the models are set up.

## Phase 4: Publishing

**Goal:** people use the assistant outside the dashboard.

- [x] Decide how embedded users are identified ([0014](decisions/0014-private-network-for-embedded-users.md))
- [x] Publish and unpublish an assistant, unpublished by default
- [x] Full-page chat and floating widget, with a copyable snippet
- [x] Widget style, theme and allowed domains, with a live preview
- [x] Request limit for each assistant
- [x] Discord channel: bot token, assigned assistant and connection status
- [x] List of questions asked, with a filter for unanswered ones

**Exit criteria**

- The snippet works in a plain HTML page served from another origin, on desktop and mobile, and can be used with a keyboard only.
- A page on a domain that is not allowed cannot show the widget.
- The page source contains no secret.
- Unpublishing stops both the widget and the Discord bot from answering.
- The Discord bot answers when mentioned, and reconnects after the app restarts.

## Phase 5: Data sources

**Goal:** knowledge stays up to date without manual uploads.

- [x] Data source connections: credentials, scope, refresh interval, connection test
- [x] Sitemap source
- [x] Notion source
- [x] Add a source to a knowledge base ([0015](decisions/0015-source-belongs-to-one-knowledge-base.md)), with automatic processing on or off
- [x] Scheduled sync, "sync now" and a sync log
- [x] Remove content that was deleted at the source, as an option ([0016](decisions/0016-when-a-sync-removes-pages.md))

**Exit criteria**

- Adding, changing and deleting a page in a test website and a test Notion workspace shows up correctly after the next sync.
- An unchanged page is not embedded again.
- A failed sync keeps the existing content and shows the reason.

## Backlog

Not scheduled. An item moves into a phase only by agreement. The full list of settings is in [IDEA.md](../IDEA.md#settings).

- **Quality:** saved test questions, guided diagnosis of bad answers
- **Parsing:** Excel, PowerPoint and HTML files, the remaining methods, tables as separate passages, PDF reading options, file name weight, heading-based chunking, sub-chunks, enrichment, table column roles, OCR, vision, audio, email
- **Retrieval:** metadata filters, keyword analysis, cross-language search, knowledge base priority, decision model
- **Model providers:** Ollama, OpenAI, Anthropic, Google Gemini and other OpenAI-compatible services
- **Data sources:** websites without a sitemap or behind a sign-in, properties of Notion database entries, files in Notion, Google Drive, GitHub, Slack, databases and the other RAGFlow sources
- **Chat apps:** Telegram, WhatsApp, Lark, DingTalk, WeCom and QQ
- **Widget:** more colors, footer link, languages, sounds, uploaded pictures
- **Conversations:** delete one conversation or all older than a set time
- **Assistants:** agentic mode, web search, voice input and output
- **Access:** more accounts, team sharing, public API with an OpenAI-compatible endpoint
- **Other:** search page, ready-made Docker image, backup and restore

## Not planned

These are separate RAGFlow products rather than settings, and the core flow does not need them:

- The visual agent workflow and ingestion pipeline builders, and the MCP connections and code execution they use
- Knowledge graphs, wikis and other compiled knowledge
- Agent memory
