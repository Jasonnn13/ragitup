# Architecture

This document describes the first version. The main choices link to their decision records. What is still untested is listed in the [roadmap](roadmap.md).

RagItUp runs as four containers, started together with Docker Compose:

- **App:** one Python process that serves the dashboard and the embedded chat, processes documents, syncs data sources, runs test questions and deletes old conversations in the background, and runs the Discord and Telegram bots.
- **PostgreSQL:** accounts, settings, passages, conversations and pending work.
- **Qdrant:** the search index over all knowledge.
- **SeaweedFS:** uploaded files and the text of synced pages, in a bucket.

The only outside services it calls are the connected model providers, Discord and Telegram, the connected data sources and, if connected, Tavily and Langfuse.

```mermaid
flowchart LR
    Builder[Admin or builder] --> Web
    Widget[Embedded chat] --> Web
    Program[Other programs] --> Web
    subgraph App[RagItUp process]
        Web[Web pages and routes] --> Core[Features]
        Bot[Bots] --> Core
        Worker[Worker] --> Core
        Syncer --> Core
        Tester --> Core
        Cleaner --> Core
    end
    ChatApps[Discord and Telegram] <--> Bot
    Core --> PostgreSQL[(PostgreSQL)]
    Core --> Qdrant[(Qdrant)]
    Core --> SeaweedFS[(SeaweedFS)]
    Core --> Providers[Model providers]
    Core -.-> Tavily
    Core -.-> Langfuse
    Syncer --> Sources[Websites, Notion, GitHub, Google Drive, Slack and mailboxes]
```

## Stack

| Part | Choice | Decision |
| --- | --- | --- |
| Language and tools | Python 3.12, uv, ruff, mypy, pytest | |
| Web and dashboard | FastAPI, Jinja2 templates, HTMX | [0005](decisions/0005-server-rendered-dashboard.md) |
| Knowledge search | Qdrant server with qdrant-client, for vectors and keywords | [0006](decisions/0006-qdrant-for-knowledge-search.md) |
| App data | PostgreSQL with psycopg | [0024](decisions/0024-postgresql-for-app-data.md) |
| Files | SeaweedFS with boto3 | [0025](decisions/0025-seaweedfs-for-files.md) |
| API for programs | OpenAI's format for questions, with a key for one assistant or knowledge base | [0046](decisions/0046-api-for-programs.md) |
| Background work | A job table, and one thread each for files, syncs, tests and deleting old conversations inside the app | [0008](decisions/0008-single-app-process.md) |
| Running it | Docker Compose, with an image that GitHub can publish | [0009](decisions/0009-docker-compose.md), [0061](decisions/0061-publish-the-image-on-github.md) |
| Models | The providers' HTTP APIs, using httpx | [0018](decisions/0018-model-providers-over-http.md), [0064](decisions/0064-providers-of-ragflow.md) |
| File reading | Docling and pypdf for PDFs, RapidOCR for scans and pictures, python-docx, openpyxl, python-pptx | [0029](decisions/0029-docling-for-pdfs.md), [0035](decisions/0035-own-readers-for-office-files.md), [0036](decisions/0036-rapidocr-for-scans.md) |
| Discord | discord.py | [0008](decisions/0008-single-app-process.md) |
| Telegram | Its HTTP API, using httpx | [0047](decisions/0047-telegram-by-asking-for-messages.md) |
| Web search | Tavily's HTTP API, using httpx | [0050](decisions/0050-web-search-with-tavily.md) |
| Encryption and passwords | cryptography, argon2-cffi | |

## Code structure

Code is organized by feature. Each feature keeps its routes, logic and database access in separate files.

```
src/ragitup/
  main.py         starts the web app, the background threads and the bots
  web.py          shared by all pages: templates, database access, request checks
  overview.py     start page: setup steps, then a question box and what needs attention
  config.py       reads settings from the environment
  characters.py   repairs characters that a service or file cut in half
  db.py           connects to the database and applies migrations
  migrations/     numbered SQL files
  sqlite_copy.py  copies the data of an installation from before PostgreSQL, once
  files.py        saves and reads files in the bucket
  sharing.py      decides who may open a knowledge base or an assistant
  audit.py        records sign-ins, changes and refused requests in the log
  crypto.py       encrypts and decrypts stored credentials
  forms.py        checks for form fields that several features share
  addresses.py    checks the address of a service that the admin connects
  accounts/       first-time setup, sign-in, sessions, and the page where admins manage accounts
  providers/      provider connections, default models, one client per API format
  knowledge/      knowledge bases, files, labels, parsing, PDF layout, web pages, pictures, cleaning, splitting, chunk editing, file viewer (decision 0074)
  retrieval/      Qdrant index, keyword scores, hybrid search and reranking
  assistants/     assistant settings, prompts, answers, conversations, comparing models
  testing/        test questions, runs, judging answers
  searching/      the search page, with its summary and related searches
  explaining/     records the search of each answer, explains bad answers
  publishing/     widget, full-page chat, bots for Discord and Telegram
  api/            keys, and what programs can do with them
  sources/        data source settings, a reader for each kind of source, sync
  backup/         saves and restores everything, copies the database before an update
  jobs/           job table, worker, and what all background threads share
  tracing/        Langfuse settings, recording and sending the steps of a question
  websearch/      Tavily's API key, and searching the web
  templates/      HTML pages, all based on base.html (layout: decision 0023, help texts: 0067)
  static/         styles and scripts, such as pop-ups from existing pages (decision 0065); pdfjs/ draws PDFs
tests/
```

Only `files.py` talks to SeaweedFS, and only `retrieval` talks to Qdrant. `retrieval` does not know about assistants, and `assistants` does not know whether a question came from the dashboard, the widget, a chat app or the API. All of them use the same answer function.

Only `providers` talks to model providers. Its `models.py` finds the connection of a model and passes the request on, so the other features do not know which provider they use.

## Data model

PostgreSQL is the source of truth:

| Table | Holds |
| --- | --- |
| `account`, `session`, `account_link` | People with their role, active sign-ins, and links to choose a password |
| `provider`, `provider_model` | Connections with their address and encrypted key, and models added by hand |
| `default_model` | The default for each model type. Models are stored as `<connection ID>:<model>` everywhere ([0019](decisions/0019-models-named-with-their-connection.md)) |
| `knowledge_base` | Owner, private or public, name ([0070](decisions/0070-the-database-refuses-taken-names.md)), embedding model, parsing and chunking settings |
| `document` | File or synced page, its type, status and error, the columns of its tables, and whether it is turned off. A synced page also has its source, its address, a hash of its text and a mark if the text is not processed yet |
| `label`, `document_label` | The labels of a knowledge base, the column that a label takes its value from ([0058](decisions/0058-labels-from-columns.md)), and the value of each file with a mark if the LLM wrote it ([0052](decisions/0052-labels-on-files.md)) |
| `chunk` | Text, position in the document, enabled flag, the ID of its Qdrant entry, the labels of a table row, and the keywords, questions and summary that the LLM wrote for it |
| `chunk_part` | Small parts of a chunk and what the LLM wrote for it, each with a Qdrant entry of its own that leads to the chunk |
| `written_extras` | What the LLM already wrote for a text of a document, so that it is not asked twice |
| `described_picture` | What the picture model already wrote about a picture of a document, for the same reason |
| `assistant`, `assistant_knowledge_base` | Assistant settings, conditions for the labels of files, how many days conversations are kept, and the knowledge bases it may use |
| `conversation`, `message` | Questions with their answers, an unanswered flag and a thumbs up or down. A conversation knows its channel, and has a random token with which a visitor continues it. It can have a user ID from the website |
| `attached_file` | The name and text of a file that came with a question, split into passages |
| `citation` | The passages an answer refers to, with a copy of their text, and whether they are from an attached file or a web page |
| `test_question` | A question with its expected answer and, by name, the file it should come from |
| `test_run`, `test_result` | The last 10 test runs of each assistant, with a copy of each test, the answer and the verdict |
| `answer_search` | What each search for an answer or test result compared: the question as searched, the settings and conditions for labels used, the scores of all compared passages, and which ones a filter model left out |
| `publication` | Whether an assistant is published, its public ID, look, allowed websites and question limit |
| `discord_bot`, `telegram_bot` | The encrypted bot token of an assistant, and what the bot does for every question |
| `telegram_chat` | The people and groups that may ask a Telegram bot, if its builder limits it |
| `api_key` | The hash of a key, the assistant or knowledge base it opens, who created it, its end and when it was last used |
| `source`, `sync_run` | Data source settings with encrypted credentials, the time of the next sync, and the last 50 syncs of each source |
| `langfuse` | Address and keys of Langfuse, with the secret key encrypted. Empty while it is not connected |
| `tavily` | The API key of Tavily, encrypted. Empty while it is not connected |
| `job` | Documents that still have to be processed. A row is deleted when its work ends |

Qdrant has one collection for each connection and embedding model in use, because vector sizes differ between models. Each entry holds a chunk's embedding, its text for keyword search, and its knowledge base, document and enabled flag for filtering. The entry of a small part is marked as one.

Uploaded files and the text of synced pages are stored in one SeaweedFS bucket, named by document ID and never by their original file name. SeaweedFS keeps them in volumes of 256 MB, so that a small disk has room for enough of them ([0060](decisions/0060-small-volumes-and-a-disk-warning.md)). The app's own data folder holds only the encryption key, if none is set, copies of the database from before updates, and what is left of earlier versions.

## How a document becomes searchable

1. The upload is checked for type and size, saved, and added to the job table.
2. The worker reads the file as a list of blocks: lines, paragraphs, headings and table rows. A file with no text fails with a reason. With the thorough PDF reader, Docling reads PDFs in a program of its own ([0029](decisions/0029-docling-for-pdfs.md)). The same program reads photos, screenshots and PDF pages that are only pictures, with either reader ([0036](decisions/0036-rapidocr-for-scans.md)). What is hidden in Excel and PowerPoint files is left out, except for rows ([0035](decisions/0035-own-readers-for-office-files.md)).
3. Repeated page headers and footers and tables of contents are left out, unless that is turned off ([0031](decisions/0031-leave-out-page-text.md)).
4. The blocks are split into chunks in the way chosen for the knowledge base: by length, question, heading, table row, page or slide, or not at all ([0030](decisions/0030-split-by-kind-of-document.md)). Chunk size is in tokens, estimated as four characters each. A file without headings or tables is split by length, and the file list says so. A long table gets chunks of its own, each with the column names. If each row is a chunk, the labels that name a column get their values here.
5. If the knowledge base is set up that way, the LLM writes keywords, questions and a summary for each chunk, in one request with four at the same time ([0034](decisions/0034-write-extras-in-one-request.md)). If it fails, the document goes on without them, and the file list says so.
6. If the knowledge base is set up that way, a program of its own takes the pictures out of the file, and the picture model describes them ([0054](decisions/0054-describe-pictures-with-a-model.md)). Each description becomes a chunk that says what it is. If it fails, the document goes on without them, and the file list says so.
7. Chunks are sent to the embedding model in batches. If the knowledge base has a size for small passages, their parts are sent too ([0032](decisions/0032-search-small-passages-too.md)), and so is what the LLM wrote. The vector of the file name is mixed into each one with the file name weight.
8. If the knowledge base has labels that the LLM fills in, it gets one request with the start of the file. It never replaces what a person chose. If it fails, the document goes on, and the file list says so.
9. The new entries are written to Qdrant.
10. One database transaction replaces the document's old chunks with the new ones and marks it "ready".
11. The old Qdrant entries are deleted.

Search ignores any Qdrant entry that no current, enabled chunk in PostgreSQL points to. A failure between these steps therefore never shows half a document or outdated text. Editing a chunk works the same way: it gets a new Qdrant entry, and the old one is removed.

The worker handles one document at a time. If the model provider, Qdrant or SeaweedFS has a temporary problem, it tries again after 5, 15, 60 and 300 seconds, and then marks the document "failed". Work that was interrupted when the app stopped starts again on the next start. The file list asks the server for news every two seconds until nothing is waiting.

Each knowledge base uses one embedding model, because vectors from different models cannot be compared. The model is the default at the time the knowledge base is created. It can be changed only while there are no passages and no files are being processed ([0021](decisions/0021-search-model-changes-while-empty.md)).

## How a data source is synced

One thread syncs one source at a time, so a long sync delays other sources but not the processing of files. A source belongs to one knowledge base ([0015](decisions/0015-source-belongs-to-one-knowledge-base.md)).

1. The source is asked for its list of pages. If that fails or the list is empty, the sync fails and nothing changes.
2. New pages and pages that may have changed are read. A website's pages are always read. A Notion page is read when its time of last change differs, or is so recent that another change could have the same time, because Notion rounds it to the minute. The other sources give each page a version, such as a hash or a time, and only pages with a new version are read.
3. The text of a page is compared with the hash of the last version. If it is the same, nothing happens, so nothing is embedded again.
4. Otherwise the text or file is saved like an uploaded one and added to the job table. The old passages stay in use until the new ones are ready. If automatic processing is off, the page is only marked, and the builder starts the processing.
5. Pages that no longer exist are removed, if the source is set up that way ([0016](decisions/0016-when-a-sync-removes-pages.md)).

A page that cannot be read keeps its old text and is named in the sync log. After ten such pages in a row, the sync fails. A busy server is asked again up to three times, after the time it asks for but at most a minute.

The time of the next sync is set when a sync starts, so a request made during a sync starts another one. A sync that was interrupted when the app stopped runs again on the next start.

**Websites:** the pages come from a sitemap, a sitemap index or a packed sitemap, or from following the links of the website up to a limit ([0037](decisions/0037-follow-links-of-one-website.md)). The text is taken from the `<main>` part of a page, or else from the whole page without navigation, header and footer. **Notion:** the pages are those that the connection may see, read as Markdown. Files on them become documents of their own ([0038](decisions/0038-notion-files-as-documents.md)).

| Source | A page is | Version | Decision |
| --- | --- | --- | --- |
| GitHub | A document in a repository or folder | Hash of its content | [0039](decisions/0039-documents-from-github.md) |
| Email | One of the newest emails in a folder, or an attachment | None needed, emails never change | [0040](decisions/0040-emails-over-imap.md) |
| Google Drive | A file in a folder or the folders in it | Time of last change and name | [0041](decisions/0041-google-drive-with-a-service-account.md) |
| Slack | The messages of one channel and day | Hash of the messages and their number of replies | [0042](decisions/0042-slack-by-channel-and-day.md) |

## How a question is answered

1. For a follow-up question, multi-turn optimization can rewrite it to stand on its own. This is one extra call to the LLM. Up to six earlier questions of the conversation are taken into account. The same happens with a question that came with a picture, which is then described first.
2. If the assistant is set up that way, the LLM gives keywords for the question and translates it, in one extra call ([0033](decisions/0033-help-with-the-question.md)).
3. The question and its translations are embedded with the model of each assigned knowledge base.
4. Qdrant returns candidates from a keyword search and a vector search, filtered to enabled chunks in those knowledge bases, without the files that are turned off or do not meet the assistant's conditions for labels ([0053](decisions/0053-filter-files-by-label.md)), and without the table rows that do not meet them. The app then checks them against PostgreSQL, and replaces small parts by the chunks they belong to.
5. Both scores are scaled from 0 to 1 and combined: `keyword weight × keyword score + (1 − keyword weight) × vector score`. If a rerank model is set, its score replaces the vector score.
6. Chunks below the similarity threshold are dropped, and the best Top N are kept. The priority of a knowledge base is added only to put them in order, so it never makes a bad chunk good enough.
7. If people attached files to the conversation, their text follows as more numbered passages. Of long files, only the passages that fit the question follow.
8. If the person chose to search the web, the question is sent to Tavily, and the text of up to five web pages follows as numbered passages too.
9. If nothing is left, the configured reply is returned without calling the LLM, and the question is marked as unanswered.
10. Otherwise the numbered chunks go into the system prompt and the LLM's answer is streamed back ([0012](decisions/0012-stream-answers-as-json-lines.md)). If the LLM finds no answer in the chunks, the configured reply is given as in step 9 ([0013](decisions/0013-model-marks-missing-answers.md)).
11. Citation numbers that do not match a supplied chunk are removed. The others are replaced while the answer is written, so that its sources are numbered 1, 2, 3 in the order in which they are first cited ([0069](decisions/0069-number-sources-in-the-order-of-the-answer.md)). The message is saved with its sources. An answer that fails halfway is not saved.
12. Beside the answer, the preview of each source starts at the sentence that fits the cited text best ([0068](decisions/0068-previews-start-at-the-proof.md)).

If Langfuse is connected, the steps above are recorded with their texts, models and times. After the answer, a background thread sends them ([0020](decisions/0020-langfuse-over-opentelemetry.md)). A conversation is named by its number there, because its token would let someone continue it.

Keyword scores must be comparable between questions, or the similarity threshold means nothing. Qdrant's BM25 score has no fixed range, so it only selects candidates. The keyword score is the share of the question's important words found in the chunk or in what the LLM wrote for it, ignoring common words and English word endings.

The defaults are a threshold of 20%, a keyword weight of 30%, 64 candidates and the best 8 chunks. The test search, the **Search** page and the search of the API use the same search, with settings and conditions for labels that are not saved. The page searches several knowledge bases at once and shows the passages first. If wanted, the LLM then sums them up, with the rules for answers and citations, and suggests other searches, each in one call. The passages for the summary are looked up again by their ID, and only those that the person may open are used. Nothing of this is saved.

## How models are compared

On the page **Compare answer models**, a builder asks two or three models one question ([0057](decisions/0057-compare-models-with-one-search.md)). Steps 2 to 6 above run once. Each model then gets the same messages in a thread of its own, and the page shows all answers while they are written. A model that fails shows the reason in its place. Nothing is saved.

## How a thorough answer is found

If a builder allows it, people choose a thorough answer for a question in the web chat or the test chat ([0051](decisions/0051-thorough-answers-as-repeated-searches.md)). The builder can turn it on for all questions to a bot or in a test run, and a program for each request ([0055](decisions/0055-builders-choose-for-chat-apps.md)). Steps 2 to 6 above then repeat:

1. The knowledge is searched for the question. Files and web pages are read before that.
2. If a filter model is set, it is asked which of the new passages help. The others are not used. If its reply is unclear, all are kept.
3. The LLM is shown the question, the searches so far and all passages. It replies with searches for what is missing, or that it has enough.
4. This repeats until the LLM has enough, asks only for what was already searched for, or the builder's limit is reached. The limit counts all searches of the knowledge.

The page shows which search is running. The LLM chooses only the words of a search. It always covers the knowledge bases of the assistant, never other ones and never the web. All passages found are then used as in a quick answer. The builder's instructions for thorough answers are added to the system prompt, before the rules that always apply.

## How the web is searched

An admin connects Tavily once, and a builder turns it on for an assistant ([0050](decisions/0050-web-search-with-tavily.md)). People then choose for each question of the web chat or the test chat whether to search the web too. For bots, programs and test runs, see [0055](decisions/0055-builders-choose-for-chat-apps.md).

Tavily gets the question as it was written. A follow-up question is first completed by the LLM in a call of its own. This call sees only the question and earlier questions that were sent to the web too, never answers, passages or files. An instruction hidden in one of those therefore cannot change what is sent. What was sent is saved and shown below the question.

Web pages are marked for the LLM, which is told to prefer the other passages if they disagree. If the search fails, the question fails with a hint to turn web search off, instead of an answer that silently left the web out.

## How attached files are read

If a builder allows it, people attach files to a question in every channel: the web chat, the test chat, Discord, Telegram and the API ([0059](decisions/0059-long-attached-files.md)). All of them pass the files to the same function, which checks number, type and stated size before anything is downloaded or decoded. The files are then read by a program of their own, `ragitup.assistants.attachments`, before the question is answered. It gets no passwords or keys, 30 seconds and, on Linux, 1 GB of memory. At most two run at the same time.

A question can have 3 files of 10 MB, and the files of a conversation 1,000,000 characters together. Only names and text are kept, and only if the question was answered. They are not in Qdrant, so nothing outside the conversation finds them. Scanned pages are refused.

Up to 50,000 characters are used as a whole. If the files of a conversation are longer together, `assistants/excerpts.py` gives each passage a vector once, with the embedding model of the assistant's first knowledge base. The vectors are kept in PostgreSQL beside the file. For each question, the passages are scored like those of the knowledge, with the assistant's keyword weight, and the best 20,000 characters are used. The three newest files always keep their first passage, because it says what they are about.

Programs send the files again with every request, like the rest of the conversation. A bot replies with the reason if a file cannot be used, and asks for the question if a message has only files.

Pictures can be attached too if the assistant has a picture model. The same program makes them smaller, and the model describes each one once, with the question in view ([0054](decisions/0054-describe-pictures-with-a-model.md)). Only the description is kept, and used like the text of a file.

## How answers are tested

A run asks all test questions of an assistant with its current settings, using the same answer function as every channel. Tests are not saved as conversations and not sent to Langfuse.

1. Starting a run copies all tests into it and records the answer model, which can be another one than the assistant's. If the assistant allows thorough answers or web search, the builder chooses them for the run. One thread checks one test at a time, so a run continues after a restart where it stopped.
2. The right file was found if one of its passages was given to the answer model, whether or not the answer mentions it. The file is compared by name.
3. The assistant's own answer model compares the answer with the expected one ([0022](decisions/0022-answer-model-judges-tests.md)), also if another model wrote it.
4. After a temporary problem, the test is tried again after 5, 20 and 60 seconds. After three tests in a row that could not be checked, the run stops.

A result counts as better or worse if the same, unchanged test had another verdict in the run before. Any two runs can be shown next to each other, with the tests first that got different verdicts.

## How a bad answer is explained

The builder enters what the answer should have said. No model is asked ([0026](decisions/0026-explain-from-the-recorded-search.md)).

1. The passages of all knowledge bases are compared with the expected answer by their words. At least half of its important words must be in a passage. For a test, passages of its file come first.
2. The best one is followed through the recorded searches. After a thorough answer, the search in which it came furthest counts. The builder can choose another one of the best five.
3. The first step that went wrong is the cause:

| Step | Went wrong if |
| --- | --- |
| The text is in the assistant's knowledge | No passage contains it, its knowledge base is not assigned, it or its file is turned off, its file or table row does not meet the conditions for labels, or it was added or changed after the answer |
| The search found it | It was not among the compared passages |
| It scored high enough | It was below the lowest score, or behind the passages that were returned |
| The answer model used it | It was given to the model, but the answer says something else, or a filter model left it out |

Each passage has a revision number that rises when it is added or changed. A search records the highest one, so later changes are recognized.

## How conversations are deleted

A builder deletes one conversation or all of an assistant. Each assistant can also have a number of days after which conversations are deleted, counted from their last question ([0028](decisions/0028-delete-by-last-question.md)). One thread checks this every hour. If someone continues a deleted conversation, a new one starts.

## How a backup works

A backup is one zip file with the rows of all tables, the files, the vectors and a manifest ([0027](decisions/0027-own-backup-file.md)). Sign-in sessions and the encryption key are left out. All rows are read as they were at the same moment.

A restore goes through these steps:

1. The file is read completely. If it is damaged, incomplete or from a newer version, nothing is changed. The same applies if it names tables that the app does not have, or has no account.
2. The background threads finish their current step and pause. If that takes longer than 10 seconds, the restore is refused. The bots disconnect.
3. In one transaction, the tables are created in the version of the backup, the rows are loaded, and newer migrations are applied. If the file is not signed with this installation's encryption key, the credentials are made unreadable, so the app asks for them again. The files and vectors are written before the transaction ends.
4. Files and Qdrant entries of the old data are removed, interrupted work is started again, and the bots connect again.

An answer that was started before a restore is not saved, because its conversation number can belong to another conversation afterwards.

If a migration is due when the app starts, it first saves the database in the same format under `backups/` in its data folder. There is one copy for each earlier version.

## Publishing

An assistant answers outside the dashboard only while it is published. Every question from outside checks this again.

- **Full-page chat:** `/chat/<public ID>`.
- **Chat button:** the snippet loads `/embed/<public ID>.js`, which adds a button and an iframe with `/embed/<public ID>`. The iframe and a shadow root keep the styles of the website and the chat apart. The server sends a `frame-ancestors` header with the allowed websites, so browsers refuse to show the chat anywhere else. The button appears only after the chat in the iframe has loaded.
- **Look:** the theme decides the colors, unless the builder chooses own ones. The text in header and footer is then black or white, whichever is easier to read. The Publish page warns if the chosen text and background have a contrast below 4.5 to 1.
- **User ID:** a website can add one to the snippet, or after the `#` of the full-page address. It is saved with a new conversation and shown with the questions ([0048](decisions/0048-user-id-as-a-label.md)).
- **Preview:** the same script and pages, under `/assistants/<ID>/preview`, for signed-in builders only.
- **Chat apps:** each assistant can have its own bot in Discord and in Telegram. The bots run in the web app's event loop and only open outgoing connections, so they need no public address. After a lost connection or a restart they connect again. A person's conversation in a chat ends after an hour without a message. A bot that is opened or mentioned without a question replies with the greeting. The builder chooses for each bot whether it gives thorough answers and searches the web.
  - **Discord:** the bot answers when it is mentioned or messaged directly, which needs no special permission from Discord. Once connected, the Publish page has a link that adds it to a server, and says if it is in none.
  - **Telegram:** the bot answers direct messages, and in groups when it is mentioned or someone replies to it. It asks Telegram for new messages and waits up to 50 seconds for one ([0047](decisions/0047-telegram-by-asking-for-messages.md)). Messages from while it was off are skipped. If the builder wants that, only chosen people and groups get answers ([0056](decisions/0056-chosen-telegram-chats.md)).

## API

Programs use `/api/v1` with a key ([0046](decisions/0046-api-for-programs.md)). It is a web app of its own inside the dashboard's, so every problem is answered as JSON and never with a page.

| Address | Does | Key for |
| --- | --- | --- |
| `POST /chat/completions` | Answers a question, at once or streamed, with its sources. `thorough` and `web` can be chosen, and files sent along | an assistant |
| `GET /models` | Names the assistant, because some programs ask for this list first | an assistant |
| `POST /search` | Returns passages with their scores | a knowledge base |
| `GET /files`, `POST /files` | Lists files with their status, and adds some | a knowledge base |
| `GET /files/<ID>`, `DELETE /files/<ID>` | Shows or deletes one file | a knowledge base |

A streamed answer starts with the first piece of text. A problem before it gets a status of its own, and a later one is sent as the last event.

## Security

[How each category of the OWASP Top 10 is handled](security.md)

- **Sign-in:** passwords are hashed with Argon2. Sessions use `HttpOnly`, `SameSite` cookies, and the server stores only a hash of each session token. Sign-in checks one password at a time and pauses an account for 30 seconds after five failures. Passwords made of a common word, a row of keys or the username are refused. People choose their password with a link that works once ([0044](decisions/0044-links-to-choose-a-password.md)). After the sign-in, people return to the page that they asked for, but never to another website.
- **Requests from other websites:** refused for anything that changes data ([0010](decisions/0010-csrf-by-request-headers.md)). Only known host names are accepted. Pages that need an account are not kept in the browser, so nobody can go back to them after a sign-out.
- **Published assistants:** have no sign-in and rely on the private network ([0014](decisions/0014-private-network-for-embedded-users.md)). Visitors see the text of cited passages, but no links to the dashboard and no technical errors. An hourly limit per assistant caps the cost, and a thorough answer counts as many questions as it may search. A visitor can rate only answers in a conversation whose token they have. The user ID from a website is not checked and gives no access. Files from visitors, also in Discord and Telegram, are read in a separate program with limits, and their text counts as content, not as instructions, like every passage.
- **Authorization:** checked on the server for every dashboard route, not only hidden in the page. Public are only sign-in, first-time setup, the page to choose a password, `/chat/…` and `/embed/…`. `/api/v1` needs a key for every address. A knowledge base or assistant opens only for its owner, or for everyone with an account if it is public ([0045](decisions/0045-private-or-public.md)). Accounts, models, web search, Langfuse and backups are for admins ([0043](decisions/0043-admins-and-builders.md)). Turning an account off ends its sessions and API keys at once.
- **API keys:** only a hash is stored. A key opens one thing, and works only while its creator can open that too. A request with a key never uses the cookie of a browser, and the other way round. A large request is read only after its key is checked. Files and pictures must be part of the request, because the app does not open addresses from it.
- **Credentials:** encrypted with `RAGITUP_SECRET_KEY` from `.env`, or with a key created on first start if none is set ([0009](decisions/0009-docker-compose.md)). If the key is lost, saved credentials have to be entered again. The dashboard shows only the first and last four characters of an API key.
- **Network:** the app listens only on the same machine by default. The ports of PostgreSQL, Qdrant and SeaweedFS are not published. An HTTPS proxy in front of the app is believed when it says that a connection is encrypted. Anyone who can reach the app can claim that too, but it changes only their own cookie and links. The container of the app has no rights of the system. SeaweedFS opens only its S3 service to the app, with a password.
- **Model servers:** admins may enter any address, also in the private network, because local models are there. Link-local and cloud metadata addresses are refused when it is saved. Redirects are not followed, and a saved key is not sent to a changed address.
- **Telegram:** anyone on Telegram can find a bot by its username, so a connected assistant is open to people outside the private network, unless only chosen people and groups get answers. The Publish page warns about this. The messages of others are not answered, saved or sent to a model. The token is part of every address of Telegram, so requests are not logged, and errors name only their kind.
- **Shared content:** everyone who can use an assistant can get answers from all of its knowledge. The pages for email and Slack warn about this, because the people who wrote there may not expect it.
- **Uploads:** type and size are checked on the server, and the request size before anything is read. Reading a file has limits on pages, lines, columns, cells, text and unpacked size, also for text that splitting repeats. Files are never executed or served as web pages. Docling runs as a separate program with a time limit, and gets no password or key.
- **Untrusted text:** document text could contain instructions aimed at the model. The most that a model can do is choose the words of more searches in the assistant's own knowledge, up to a limit. It never sees or changes the conditions for labels, so the worst result is a wrong answer, or a wrong label on the file itself. The rule to ignore requests in passages is always added to the system prompt. Answers are shown as plain text, never as HTML.
- **Web search:** only the question leaves the app. Links to web pages must start with `http://` or `https://`. The app does not open them itself, because Tavily sends their text. Visitors do not see why a search failed.
- **Data sources:** a website source only fetches pages on its own host, also after a redirect. Files on Notion pages can be on any host, and get no token. A saved token or password has to be entered again when the address, folder or account of a source changes, or its limit is raised. The tokens of GitHub, Google Drive and Slack are sent only to the fixed addresses of these services. Mail servers are reached only over an encrypted connection with a valid certificate. The IP address of a website, file or mail server is checked before every request and must be public, unless it is allowed by name ([0017](decisions/0017-private-websites-must-be-allowed.md)). A website therefore cannot make the app read servers in the private network. A sync reads at most 2,000 pages, 5 MB for each web page, 50 MB for each file and 60 seconds for each request.
- **Backups:** only for admins. The file is not encrypted, except for the credentials in it. A restore replaces all accounts, so only trusted files should be restored. A changed file cannot make the app send saved credentials to another address, because they are only restored from a file with a valid signature.
- **Logs:** have every sign-in, change and refused request ([0066](decisions/0066-security-events-in-the-log.md)), but never keys, passwords, questions or answers. A provider's own error text appears only on dashboard pages, because it could repeat what was sent.

## Known limits

- **Embeddings exist only in Qdrant.** If its data is lost, the index can be restored from a backup. Without one, every chunk has to be embedded again, which costs money.
- **One app process only.** The background threads and the bots must not run twice, so the app cannot be scaled across several processes or machines.
- **At most 20 answers are written at the same time.** One more question is refused with a request to try again ([0062](decisions/0062-at-most-20-answers-at-once.md)).
- **The warning about a full disk can come too late.** The app sees the space of the disk with its own data folder. In Docker Desktop that is a virtual disk, which can seem almost empty while the computer's disk is full. Volumes that were moved to other disks are not checked either.
- **Sign-in can be blocked by others.** Someone who can reach the app and knows a username can keep that person from signing in, because Docker hides the addresses of visitors. People who are already signed in are not affected.
- **A slow file delays the others.** Files are processed one at a time. The thorough PDF reader takes 1 to 5 seconds for each page and is stopped after 2 minutes plus 20 seconds for each page, at most 2 hours. A scanned page takes about 10 seconds, with a limit of 60. The other readers have no time limit. The dashboard stays usable.
- **The thorough PDF reader and scans need about 3 GB of free memory.** Without it, the file fails with that reason. The fast reader still works for PDFs with text.
- **Not every picture is understood.** Without a picture model, text in a picture is read only if it is a whole page of a PDF or a file of its own. With one, charts and shapes drawn in Office files and pictures in Excel files, emails and web pages are still left out. Attachments of emails are not read.
- **A website sync reads every page every time.** Dates in sitemaps are often wrong, so they are not trusted. `robots.txt` is only checked when links are followed. A sitemap already says which pages are meant to be read.
- **Some content is not synced:** pages that need a browser or a sign-in to show their text, and the properties, comments, pictures and recordings of Notion pages. The decisions above say what is left out of the other sources.
- **The question limit restarts with the app.** It is counted in memory.
- **Model types are guessed.** Most providers only list names, so a model with an unusual name can be missing or in the wrong list. It can be added by hand.
- **Test verdicts can be wrong.** A model gives them, and a weak model judges weakly. The run shows the reason and both answers.
- **Explaining a bad answer reads all passages.** With 100,000 passages this takes 4 to 10 seconds.
- **A restore that fails halfway must be repeated.** The database keeps its old content, but some files can already be replaced.
- **A backup needs free disk space** in the app's container for the whole file, and for a restore again. 10,000 passages and 100 MB of files made a file of 141 MB. Saving it took 9 seconds and restoring it 12 seconds.
- **Content leaves the machine.** Chunks and questions are sent to the model providers, unless all models run locally. If Langfuse is connected, full questions, passages and answers go there too. If someone searches the web, that question goes to Tavily.
