# RagItUp

A self-hosted dashboard where non-technical people build a good RAG app from their own documents and embed it in their own application.

Inspired by [RAGFlow](https://github.com/infiniflow/ragflow), an open-source (Apache-2.0) RAG engine. RagItUp follows its core functionality and keeps its settings, but is designed for people who do not know what a chunk, an embedding or a reranker is.

This is a personal project and a proof of concept, not a commercial product.

## Choices made

| Question | Choice |
| --- | --- |
| Engine | Our own, written in Python ([decision 0001](docs/decisions/0001-own-python-engine.md)) |
| Hosting | Self-hosted only ([decision 0002](docs/decisions/0002-self-hosted-only.md)) |
| Model costs | Users add their own provider API keys and choose default models ([decision 0003](docs/decisions/0003-user-supplied-model-keys.md)) |
| First provider | OpenRouter ([decision 0004](docs/decisions/0004-openrouter-first.md)) |
| First audience | Internal use |
| Language | English first |

## Problem

Internal knowledge is spread across documents, wikis and chat. The people who know it best are often in support, HR, operations or sales, not engineering.

RAGFlow already covers the full pipeline, but its own README describes it as a tool for developers. To get a good result, the user has to choose models, a parsing method, a similarity threshold, a keyword weight, a Top N and a system prompt. A non-technical user cannot tell which of these is causing a bad answer.

## Who it is for

- **Admin:** installs RagItUp, adds model API keys, sets the default models and manages accounts.
- **Builder (main user):** a non-technical person who owns the content and wants an assistant in an internal tool or chat app.
- **End user:** a colleague who asks questions in the embedded chat or in Discord and never sees the dashboard.
- **Developer (occasional):** pastes the embed code, or calls the API for a deeper integration.

## Core flow

The admin first connects a model provider and picks the default models. Then the builder:

1. **Adds knowledge.** Uploads files or connects a data source.
2. **Checks it.** Sees which files are ready, which failed, and why, in plain language.
3. **Creates an assistant.** Gives it a name, a purpose, a tone and the knowledge it may use.
4. **Tests it.** Asks real questions, sees the sources behind each answer, and fixes bad answers.
5. **Publishes it.** Copies an embed snippet, or connects a chat app such as Discord.
6. **Improves it.** Sees what people asked and what the assistant could not answer, then adds the missing knowledge.

## What makes it different

- **Simple first, everything available.** The main flow uses plain language and working defaults. Every RAGFlow setting listed below sits behind an "Advanced" panel, with a one-line explanation of what it does and when to change it.
- **Guided quality.** When an answer is bad, the product helps find the cause: the content is missing, the file was read badly, the wrong passage was found, or the instructions are unclear. Each cause comes with a suggested fix.
- **Test before publishing.** The builder saves a set of questions with expected answers and reruns them after every change.
- **Small enough to understand.** One Python codebase that is easy to run and change.

## Settings

This is the full target, taken from RAGFlow's documentation. The [build order](#build-order) says what comes first. A setting appears in the dashboard only once it works.

### Model providers

- **Provider connection:** name, API key, base URL and the list of available models. A provider can have several connections, for example one for testing and one for production.
- **Custom model:** model name, type, maximum context length and tool-calling support.
- **Verify:** test one model or all of them before saving.
- **Providers:** OpenAI, Anthropic, Google Gemini, Azure OpenAI, Amazon Bedrock, Mistral, Cohere, DeepSeek, Groq, OpenRouter, Voyage, Jina, Hugging Face, and local models through Ollama, vLLM or LM Studio. A generic OpenAI-compatible connection covers many of the other providers RAGFlow lists.

**Default models**, used wherever no specific model is chosen:

| Type | Used for | Required |
| --- | --- | --- |
| LLM | Writing answers | Yes |
| Embedding | Finding passages by meaning | Yes |
| Rerank | Putting the best passages first | Recommended |
| Vision (VLM) | Describing images and complex pages | No |
| Speech to text (ASR) | Audio files and voice questions | No |
| Text to speech (TTS) | Reading answers aloud | No |
| Decision | Filtering out irrelevant passages | No |

RAGFlow also has an OCR model type, which is chosen in the file reading settings.

### Data sources

**Connection settings:** name, credentials, what to sync, refresh interval, whether to remove files deleted at the source, and a connection test. A connection is then linked to a knowledge base, with automatic parsing on or off.

| Category | Sources |
| --- | --- |
| Documents and drives | Google Drive, Notion, Confluence, OneDrive, SharePoint, Box, Dropbox, WebDAV, SeaFile |
| Object storage | S3, Google Cloud Storage, Azure Blob Storage, R2, Oracle Storage |
| Databases | MySQL, PostgreSQL, BigQuery |
| Code and projects | GitHub, GitLab, Bitbucket, Azure DevOps, Jira, Asana, Taskade |
| Email and messages | Gmail, Outlook, IMAP, Slack, Discord, Microsoft Teams |
| Business tools | Salesforce, Airtable, Zendesk, Moodle, DingTalk AI Table, Mayday |
| Research | Zotero |
| Web and APIs | Sitemap, RSS, REST API, Xquik |

### Chat apps

Each channel has a name, its credentials and the assistant that answers. The dashboard shows whether it is connected.

| Channel | Credentials |
| --- | --- |
| Discord | Bot token, optional application ID |
| Telegram | Bot token |
| WhatsApp | QR code pairing |
| Feishu / Lark | App ID and app secret |
| DingTalk | Client ID and client secret |
| WeCom | Webhook or WebSocket |
| QQ Bot | App ID and client secret |

Discord appears twice on purpose: as a data source it supplies content, and as a chat app it is where people ask questions.

### Knowledge bases

| Group | Settings |
| --- | --- |
| Basic | Name, language, avatar, description, permissions (only me or team), embedding model, PageRank (priority over other knowledge bases) |
| Parsing method | General, Q&A, Manual, Table, Paper, Book, Laws, Presentation, Picture, One (whole file), Audio, Email |
| File reading | PDF parser, page range, multi-column layout, removal of table of contents, headers and footers, OCR, vision descriptions with their model and prompt, speech-to-text model |
| General chunking | Chunk size (RAGFlow's default is 512 tokens), overlap, delimiters, table context, image context, smaller sub-chunks for retrieval |
| Chunking by heading | Hierarchy or group mode, token limit, heading level, heading rules, separate parent content, first chunk as global context |
| Enrichment | Automatic keywords, questions, tags, summaries and metadata, with the model and prompts used |
| Indexing | File name weight, and which field to embed: text, questions or summary |
| Tables | Role of each column: indexing, metadata or both |
| Data sources | Linked connections and automatic parsing |

Builders can also view, search, edit, add, enable, disable and delete individual chunks, edit metadata, and read the parsing and sync logs.

### Assistants

| Group | Settings |
| --- | --- |
| Basic | Name, avatar, description, greeting, knowledge bases, LLM |
| Model | Temperature, top P, presence penalty, frequency penalty |
| Answers | System prompt, prompt variables, reply when nothing is found, show citations, text to speech |
| Retrieval | Similarity threshold, keyword weight, rerank candidates, Top N, rerank model, metadata filters |
| Question handling | Keyword analysis, multi-turn optimization, cross-language search |
| Web search | Provider and its API key |
| Agentic mode | Decision model and prompt template, for questions that need several searches |

A **retrieval test** screen offers the retrieval settings above, so a builder can see which passages are found before changing an assistant.

### Search page

A search box over chosen knowledge bases, as an alternative to chat. It uses the same retrieval and model settings, plus an AI summary, related searches and a mind map of the query.

### Embedding and API

- **Type:** full-page chat or floating widget.
- **Behavior:** language, light or dark theme, show avatar, streaming, mute sounds, user ID.
- **Widget style:** title, subtitle, footer text and link, and colors for accent, background, text, header and footer.
- **API:** keys that can be created and revoked, an HTTP API, and an OpenAI-compatible chat endpoint.

### Accounts and team

- Create, disable, restore and delete accounts, reset passwords, and grant admin rights.
- Invite team members and share knowledge bases with them.

## Security

- Provider keys, data source credentials and bot tokens are encrypted when stored, never shown again after saving, and never logged.
- The embed snippet carries only a public assistant ID, never a secret key.
- Internal content requires signed-in users. A list of allowed domains reduces casual reuse, but it is not access control.
- Anyone who can message a connected bot can read what its assistant knows. The dashboard says so when a channel is connected.
- An assistant answers only from the knowledge bases assigned to it.

## Build order

**First version:** one complete path from content to a working assistant.

- Sign-in with one admin account
- OpenRouter as the model provider, with default LLM, embedding and rerank models
- File upload: PDF with a text layer, Word and plain text
- Data sources: Sitemap and Notion
- General and Q&A parsing, with the general chunking settings
- Chunk viewing and editing, and the retrieval test
- Assistants with the basic, model, answer and retrieval settings, except text to speech
- Floating widget and full-page embed
- Discord channel
- A list of questions asked, highlighting the unanswered ones

**Next**

- Saved test questions and guided diagnosis of bad answers
- The remaining parsing methods, enrichment, OCR and vision
- More data sources and chat apps, added when a project needs them
- More accounts, team sharing and the public API
- Agentic mode, web search, voice and the search page

**Not planned**

These are separate RAGFlow products rather than settings, and the core flow does not need them:

- The visual agent workflow and ingestion pipeline builders, and the MCP connections and code execution they use
- Knowledge graphs, wikis and other compiled knowledge
- Agent memory

## Success criteria

- RagItUp starts on one machine with a single command.
- A non-technical person builds a working assistant without help, once the admin has set up the models. Proposed target: under 30 minutes.
- The assistant answers most of the builder's own test questions correctly, cites the right source, and says it does not know when the content has no answer.
- An assistant works in a real web page through the widget, and in Discord.
