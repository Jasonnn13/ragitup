# Roadmap

**Current phase: none.** Phases 1 to 14 are done, except for the [open tests](#open-tests). The next phase is planned from the [backlog](#backlog) when the project owner agrees. The stack is described in [architecture.md](architecture.md).

Phases 1 to 5 make up the first version: one complete path from content to a published assistant. The open tests need real accounts or people. The reasons behind the project are in [IDEA.md](../IDEA.md).

| Phase                   | Result                                                                                       | Status                      |
| ----------------------- | -------------------------------------------------------------------------------------------- | --------------------------- |
| 1. Foundation           | An admin signs in and connects OpenRouter                                                    | Done, except for open tests |
| 2. Knowledge            | Uploaded files become searchable passages                                                    | Done, except for open tests |
| 3. Assistants           | An assistant answers with sources                                                            | Done, except for open tests |
| 4. Publishing           | The assistant works in a web page and in Discord                                             | Done, except for open tests |
| 5. Data sources         | Content syncs from a website and Notion                                                      | Done, except for open tests |
| 6. More models          | Any common model provider works, and answers can be followed in Langfuse                     | Done, except for open tests |
| 7. Quality and upkeep   | A builder can measure answers, find out why one is bad, and keep the data tidy and safe      | Done, except for open tests |
| 8. Better answers       | Documents are split along their own structure, and search finds the right passage more often | Done, except for open tests |
| 9. More content         | More file types and data sources                                                             | Done, except for open tests |
| 10. People and API      | Several people build together, and other programs can ask questions                          | Done, except for open tests |
| 11. Channels and extras | More places to chat and more ways to answer                                                  | Done, except for open tests |
| 12. Organized knowledge | Builders keep many files in order, and assistants understand pictures                        | Done, except for open tests |
| 13. Compare and share   | Builders choose a model by its answers, and other people can start the app quickly           | Done, except for open tests |
| 14. Easier and safer    | Setting up takes fewer steps on every screen, and the app holds up against common attacks    | Done, except for open tests |

A phase starts only when the previous one meets its exit criteria and the project owner agrees. The owner agreed to start phases 6 to 14 with these tests open.

### Open tests

- [X] Phases 1 to 3: use the app with a real OpenRouter key
- [ ] Phase 3: someone who has not seen the app builds an assistant in under 30 minutes
- [X] Phase 4: use a real Discord bot. It answered in a channel of a real server
- [ ] Phase 5: sync a real Notion workspace
- [X] Phase 6: use a second hosted provider. Google Gemini answered questions about a real PDF correctly, with sources
- [ ] Phase 6: use a local model server
- [ ] Phase 6: send a question to a real Langfuse project
- [ ] Phase 7: let a real model judge test answers
- [ ] Phase 8: search with the new settings, and write keywords, questions and summaries, with real models
- [ ] Phase 9: sync a real mailbox, Google Drive folder, Slack workspace and Notion page with files
- [ ] Phase 10: use the API and the summaries of the search page with real models
- [ ] Phase 11: use a real Telegram bot, in a direct chat and mentioned in a group
- [ ] Phase 11: search the web with a real Tavily key and a real answer model
- [ ] Phase 11: give thorough answers with a real answer model and a real filter model
- [ ] Phase 12: let a real answer model fill in labels
- [ ] Phase 12: describe pictures in files and questions with a real picture model
- [ ] Phase 12: allow a person and a group for a real Telegram bot
- [ ] Phase 12: add a real Discord bot to a server with the link on the Publish page
- [ ] Phase 13: compare real answer models, and see their tokens
- [ ] Phase 14: connect one of the added providers with a real key
- [ ] Phase 14: watch two or three people without technical knowledge set up an assistant, one of them on a phone

## New design

Requested by the project owner during phase 7 and done before the rest of that phase ([0023](decisions/0023-explanations-in-the-margin.md)).

- [X] One layout for the dashboard, the web page and the website chat, in light and dark, on a computer and a phone
- [X] Sources beside their answer, and highlighted when someone points at their number
- [X] Overview: ask any assistant, and see failed files, disliked answers and unanswered questions
- [X] Tests: a table of questions and runs

## New storage

Requested by the project owner during phase 7. The rest of that phase waits for it, so nothing is written for SQLite and then ported.

- [X] PostgreSQL instead of SQLite for accounts, settings, passages, conversations and tests ([0024](decisions/0024-postgresql-for-app-data.md))
- [X] A bucket in SeaweedFS instead of a folder for uploaded files and synced pages ([0025](decisions/0025-seaweedfs-for-files.md))
- [X] Copy the database of an existing installation, so saved API keys keep working
- [X] Copy the files of an existing installation into the bucket

**Exit criteria**

- `docker compose up` on a fresh clone still works without editing any file.
- PostgreSQL and the bucket cannot be reached from outside Docker.
- After the move, an existing installation has the same accounts, connections, files and passages.

## Phase 1: Foundation

**Goal:** the app runs on one machine, and an admin can sign in and connect a model provider.

- [X] Set up the Python project with formatting, linting, type checks and tests
- [X] Add a `Dockerfile` and `docker-compose.yml` that start the app and Qdrant with `docker compose up`
- [X] Keep data in Docker volumes, and create the encryption key on first start if none is set
- [X] Apply versioned database migrations on start
- [X] Create the admin account on first start, then sign in and out
- [X] Build the dashboard layout and navigation
- [X] Add an OpenRouter connection: name, API key, connection test
- [X] Store credentials encrypted
- [X] Choose the default LLM, embedding and rerank models from OpenRouter's lists, free ones first, and try them
- [X] Write `README.md`
- [X] Add `.env.example`

**Exit criteria**

- On a machine with only Docker and Git, cloning the project and running `docker compose up` leads to a working first-time setup page, without editing any file.
- Accounts and settings are still there after `docker compose down` and `docker compose up`.
- If Qdrant is not reachable, the dashboard says so instead of failing without a reason.
- Every page except sign-in and first-time setup redirects a visitor who is not signed in.
- A valid OpenRouter key passes the connection test. An invalid one shows a clear error.
- The saved key does not appear in the database file, the logs or any page as plain text.

## Phase 2: Knowledge

**Goal:** a builder uploads files and can see what the assistant will find in them.

- [X] Create, rename and delete knowledge bases
- [X] Upload PDF (with a text layer), Word, plain text, Markdown and CSV files
- [X] Process files in the background, with a status and a readable error for each file
- [X] Choose how files are split when creating a knowledge base
- [X] General chunking: size, overlap and delimiters
- [X] Q&A parsing: one chunk for each question and answer
- [X] Embed chunks and index them in Qdrant for vector and keyword search
- [X] View, search, edit, add, enable, disable and delete chunks
- [X] Hybrid search: similarity threshold, keyword weight, rerank candidates, Top N and rerank model
- [X] Retrieval test screen showing passages and scores

**Exit criteria**

- One file of each supported type goes from upload to "ready".
- A damaged file, an empty file and a scanned PDF each end in "failed" with a reason a non-technical person understands.
- Restarting the app or Qdrant during processing does not lose a file or leave it stuck.
- For a prepared set of at least 20 questions, the right passage is in the top 5 results for at least 80% of them.
- Editing or disabling a chunk changes the next search.

## Phase 3: Assistants

**Goal:** a builder creates an assistant that answers from chosen knowledge and shows its sources.

- [X] Create, edit and delete assistants: name, avatar, description, greeting, knowledge bases and LLM
- [X] Simple form for purpose and tone, with every other setting under "Advanced"
- [X] Model settings: temperature, top P, presence penalty and frequency penalty
- [X] Answer settings: system prompt, prompt variables, reply when nothing is found, show citations
- [X] Retrieval settings for each assistant
- [X] Multi-turn optimization
- [X] Test chat with streamed answers and clickable citations
- [X] Save conversations and mark unanswered questions

**Exit criteria**

- A new assistant works with default settings, without opening "Advanced".
- Every citation opens the passage it refers to.
- When nothing relevant is found, the assistant gives the configured reply and does not call the LLM.
- An assistant never returns a passage from a knowledge base it is not assigned to. A test covers this.
- Someone who has not seen the app builds a working assistant in under 30 minutes, after the models are set up.

## Phase 4: Publishing

**Goal:** people use the assistant outside the dashboard.

- [X] Decide how embedded users are identified ([0014](decisions/0014-private-network-for-embedded-users.md))
- [X] Publish and unpublish an assistant, unpublished by default
- [X] Full-page chat and floating widget, with a copyable snippet
- [X] Widget style, theme and allowed domains, with a live preview
- [X] Request limit for each assistant
- [X] Discord channel: bot token, assigned assistant and connection status
- [X] List of questions asked, with a filter for unanswered ones

**Exit criteria**

- The snippet works in a plain HTML page served from another origin, on desktop and mobile, and can be used with a keyboard only.
- A page on a domain that is not allowed cannot show the widget.
- The page source contains no secret.
- Unpublishing stops both the widget and the Discord bot from answering.
- The Discord bot answers when mentioned, and reconnects after the app restarts.

## Phase 5: Data sources

**Goal:** knowledge stays up to date without manual uploads.

- [X] Data source connections: credentials, scope, refresh interval, connection test
- [X] Sitemap source
- [X] Notion source
- [X] Add a source to a knowledge base ([0015](decisions/0015-source-belongs-to-one-knowledge-base.md)), with automatic processing on or off
- [X] Scheduled sync, "sync now" and a sync log
- [X] Remove content that was deleted at the source, as an option ([0016](decisions/0016-when-a-sync-removes-pages.md))

**Exit criteria**

- Adding, changing and deleting a page in a test website and a test Notion workspace shows up correctly after the next sync.
- An unchanged page is not embedded again.
- A failed sync keeps the existing content and shows the reason.

## Phase 6: More models

**Goal:** builders use the model providers they already have, and can see what happens in each answer.

- [X] Connect several providers from a list: name, API key, address, connection test ([0018](decisions/0018-model-providers-over-http.md))
- [X] OpenRouter, OpenAI, Anthropic, Google Gemini, Mistral, Cohere, DeepSeek, Groq, Voyage AI, Jina AI, Ollama, LM Studio, vLLM and other OpenAI-compatible services
- [X] Show a saved key only masked
- [X] Choose default models across all connections ([0019](decisions/0019-models-named-with-their-connection.md))
- [X] Add a model that a provider does not list
- [X] Change the embedding model of a knowledge base that has no passages yet ([0021](decisions/0021-search-model-changes-while-empty.md))
- [X] Langfuse: host, keys and connection test ([0020](decisions/0020-langfuse-over-opentelemetry.md))
- [X] Langfuse: send the passages, answer, models and times of each question

**Exit criteria**

- Models of two providers work together in one assistant.
- One provider that is down does not stop the others or the Models page.
- After an update, existing connections, knowledge bases and assistants work without a change.
- At least one hosted provider besides OpenRouter and one local model server work with real models.
- A question shows up in Langfuse with its passages, answer, models and times. Answers do not wait for Langfuse and work when it is down.

## Phase 7: Quality and upkeep

**Goal:** a builder can measure how good the answers are, find out why one is bad, and keep the data tidy and safe.

- [X] Thumbs up and down in the test chat and on web pages, and a list of disliked answers
- [X] Test questions with the expected answer and file, also from a question that was really asked
- [X] Run all tests and score them: was the right file found, and is the answer correct ([0022](decisions/0022-answer-model-judges-tests.md))
- [X] Compare the last 10 runs, and show the number of model requests before a run
- [X] Explain step by step why an answer is bad, and suggest a fix ([0026](decisions/0026-explain-from-the-recorded-search.md))
- [X] Delete one conversation, all of them, or automatically after a number of days ([0028](decisions/0028-delete-by-last-question.md))
- [X] Back up and restore the database, files and search index in one file ([0027](decisions/0027-own-backup-file.md))
- [X] Copy the database before an update changes it

**Exit criteria**

- A changed setting shows up in the score of the next run.
- In four prepared examples, the app tells apart text that is missing, was not found, scored too low, or was found but ignored by the model.
- A backup restored into an empty installation gives working search without a request to the embedding model for the passages.

## Phase 8: Better answers

**Goal:** documents are split along their own structure, and search finds the right passage more often.

**Split by structure**

- [X] Thorough PDF reader that recognizes headings, columns and tables, next to the fast one
- [X] Split by heading, for manuals, papers, books and laws, with the headings above each passage
- [X] One passage for each table row, with the column names
- [X] One passage for each PDF page, for slides
- [X] The whole file as one passage

**Read files better**

- [X] Tables as separate passages, with some of the text around them
- [X] PDF options: remove repeated headers and footers, remove the table of contents, page range

**Search better**

- [X] Search small passages, and give the answer model the larger one around them
- [X] File name weight, and priority of a knowledge base
- [X] Keyword analysis, and search in other languages

**Enrich passages**

- [X] Keywords, questions and summaries written by the answer model, off by default, with the number of requests shown first ([0034](decisions/0034-write-extras-in-one-request.md))

**Exit criteria**

- One prepared file for each way of splitting gives the expected passages.
- For at least 20 prepared questions, the right passage is in the top 5 for at least 80% of them, and never less often than with general splitting.
- A two-column PDF is read in the right order, and a row of a long table keeps its column names.
- After the update, existing knowledge bases give the same search results.

## Phase 9: More content

**Goal:** the files and places people already use become searchable.

**Office files, web pages and email**

- [X] Excel, with the column names on each row ([0035](decisions/0035-own-readers-for-office-files.md))
- [X] PowerPoint, with each slide as one passage if chosen
- [X] Web pages saved as HTML files
- [X] Emails saved as files

**Scans and images**

- [X] Read the text in scanned PDFs, photos and screenshots on the machine, without a provider ([0036](decisions/0036-rapidocr-for-scans.md))

**More websites and Notion files**

- [X] Websites without a sitemap, by following links up to a limit ([0037](decisions/0037-follow-links-of-one-website.md))
- [X] Files attached to Notion pages ([0038](decisions/0038-notion-files-as-documents.md))

**More sources**

- [X] Documents in GitHub repositories ([0039](decisions/0039-documents-from-github.md))
- [X] A folder of a mailbox, over IMAP ([0040](decisions/0040-emails-over-imap.md))
- [X] A Google Drive folder ([0041](decisions/0041-google-drive-with-a-service-account.md))
- [X] Slack channels ([0042](decisions/0042-slack-by-channel-and-day.md))

**Exit criteria**

- One prepared file of each new type gives the expected passages.
- A scanned page gives nearly the same text as its original.
- Following links never leaves the website or goes over the limit.
- Each new source adds, updates and removes content in a test sync.
- After the update, existing knowledge bases give the same search results.

## Phase 10: People and API

**Goal:** several people build together without seeing each other's private content, and other programs can use the knowledge.

**Accounts**

- [x] Two roles: admins manage accounts, models, Langfuse and backups, and builders work with knowledge and assistants
- [x] Add a person with a link that works once, with which they choose their own password. The same kind of link resets a password
- [x] Turn accounts off and on, and delete them
- [x] Change your own password, and sign out everywhere
- [x] Failed sign-ins pause only the account they were for

**Sharing**

- [x] An owner for each knowledge base and assistant, who makes it private (only they can open it) or public (everyone with an account)
- [x] Hand the content of a deleted account to someone else
- [x] Description, language and picture of a knowledge base

**API for assistants**

- [x] Keys for one assistant or one knowledge base each, shown once, with an optional end date, that can be revoked
- [x] Ask an assistant in the format of OpenAI, at once or streamed, with its sources
- [x] Questions from the API among the other questions of an assistant
- [x] A page with examples to copy

**API for knowledge**

- [x] Search a knowledge base
- [x] Add, list and delete files, and see when they are ready

**Search page**

- [x] Search several knowledge bases without an assistant, with the settings of the test search
- [x] A summary with sources and related searches, both written by the answer model if wanted

**Exit criteria**

- For every page and action, a test tries it signed out, as someone without access, as someone with access and as an admin. Nobody gets private content of others.
- Turning an account off ends its sessions and API keys at once.
- OpenAI's own Python library gets an answer, at once and streamed, after changing only the address, key and model name.
- A file added through the API is found by a search through the API. A key opens nothing but its own assistant or knowledge base.
- After the update, the existing account is an admin that owns everything, and published assistants keep working.

## Phase 11: Channels and extras

**Goal:** people can ask in one more chat app, bring their own files, and get answers to questions that one search of the knowledge cannot answer.

**Telegram**

- [x] A bot for each assistant, next to Discord, with its token, its status and steps to set it up. It needs no public address ([0047](decisions/0047-telegram-by-asking-for-messages.md))
- [x] Answers to direct messages, and in groups when the bot is mentioned or replied to

**Chat window**

- [x] Title, link in the footer, and colors for background, text, header and footer. A warning appears if text would be hard to read
- [x] Hide the picture, and show answers only when they are complete
- [x] A user ID that the website passes on, shown with the questions. It is a label, not a sign-in ([0048](decisions/0048-user-id-as-a-label.md))

**Files in the chat**

- [x] Visitors attach files with text to a question, if the builder turns it on. Off by default ([0049](decisions/0049-attached-files-as-text.md))
- [x] The files count only for that conversation. They never become knowledge, and are deleted with the conversation
- [x] Limits on number, size and reading time, so that a visitor cannot keep the app busy

**Web search**

- [x] The admin connects Tavily once, and builders turn it on for an assistant. Off by default ([0050](decisions/0050-web-search-with-tavily.md))
- [x] Visitors choose for each question whether to search the web too
- [x] Web pages are sources of an answer with a link, and look different from own knowledge
- [x] Only the question is sent to Tavily, never passages, files or answers

**Thorough answers** (RAGFlow's agentic mode)

- [x] The answer model splits a question, searches several times and stops when it has enough, up to a limit of the builder ([0051](decisions/0051-thorough-answers-as-repeated-searches.md))
- [x] Visitors choose between a quick and a thorough answer if the builder allows it, and see which search is running
- [x] Own instructions for this mode, and an optional model that filters out passages that do not help
- [x] "Why is this answer bad?" and test questions work for these answers too

**Exit criteria**

- In a test with a stand-in for Telegram, the bot answers, continues a conversation, splits long answers and connects again after a lost connection.
- After the update, published chats look and answer as before until a builder changes something.
- Text from an attached file is used in its conversation, and no other conversation, search or assistant can find it.
- An instruction hidden in a passage, file or web page cannot change what is sent to Tavily, and cannot make an assistant search knowledge it was not given.
- For at least 10 prepared questions that need two or more documents, a thorough answer gets all needed passages more often than a quick one, and never goes over its limit.

## Phase 12: Organized knowledge

**Goal:** builders keep hundreds of files in order, assistants search only the files that matter for a question, and pictures are understood instead of only read.

**Files and labels**

- [X] Find files by name, status and label, and sort them. Rename and download a file, and turn it off without deleting it
- [X] Choose several files, then label, process, turn off or delete them together
- [X] Labels of a knowledge base, such as "Department" or "Valid until", as text, a number, a date or a choice from a list
- [X] Labels filled in by the answer model if the builder turns it on. Labels that a person wrote are never replaced
- [X] A page with the files of all knowledge bases that the account can open

**Searching by label**

- [X] An assistant uses only files with chosen labels, for example only "Department: HR", or only files that are still valid today
- [X] The same filter in the test search, on the search page, in the API and for test questions
- [X] "Why is this answer bad?" says when the filter left out a file that has the answer

**Pictures**

- [X] A default model for pictures, next to the other default models, with a connection test
- [X] Pictures, diagrams and scans in files get a description that can be found and is shown as such. Off by default, with own instructions and a limit per file
- [X] Visitors attach pictures to a question, if the builder allows attached files and the assistant has a model for pictures

**The same answers everywhere**

- [X] Web search and thorough answers in Discord, Telegram and the API, and web search in test questions, each turned on by the builder
- [X] A thorough answer counts more than a quick one towards the hourly limit
- [X] Only chosen people and groups may ask a Telegram bot, if the builder wants that
- [X] A ready invite link for the Discord bot after its token is saved, and a hint while the bot is in no server

**Exit criteria**

- In a knowledge base with 1,000 files, the file list and a search with a filter each answer in less than one second on the test computer, without the time of the models.
- For each place that answers or searches, a test shows that a file outside the filter is never found, also with thorough answers. A question, passage or request to the API cannot widen the filter of an assistant.
- A file that is turned off, or whose label changes, is left out or found again with the next question, without processing it again.
- With a stand-in for the picture model, a question about a diagram without any text finds its file. If the model fails, the text of the file is still processed and the page says what is missing.
- Someone who was not chosen gets no answer from a Telegram bot, and their message is not sent to a model.
- After the update, existing files, assistants and published chats answer as before, without processing anything again.

## Phase 13: Compare and share

**Goal:** a builder chooses a model by its answers instead of its name, tables and long files can be asked about precisely, and someone else can start RagItUp without building it.

**Comparing models** (RAGFlow's multi-model comparison)

- [x] One question to up to three answer models side by side, with the same passages and settings. Nothing changes in the assistant ([0057](decisions/0057-compare-models-with-one-search.md))
- [x] Each answer shows its sources, how long it took and how many tokens it used, if the provider says so
- [x] "Use this model" saves the chosen model for the assistant
- [x] Test questions with another model than the one of the assistant, and two test runs next to each other

**Tables** (RAGFlow's column roles)

- [x] For each column of a table: search in it, use it as a label of the row, or both. As before until a builder changes it ([0058](decisions/0058-labels-from-columns.md))
- [x] Filters for assistants, the test search, the search page, the API and test questions work on rows too
- [x] "Why is this answer bad?" says when the filter left out a row that has the answer

**Files in the chat**

- [x] Longer files: only the passages that fit the question go to the answer model, and the page says so. Short files are still used as a whole ([0059](decisions/0059-long-attached-files.md))
- [x] Files and pictures in Discord, Telegram and the API, if the builder turned on attached files for the assistant
- [x] Limits on size, number and reading time that hold in every place

**Ready to share**

- [x] All checks run on GitHub for every push
- [x] A ready-made image, so that a tester needs only Docker, one file and one command. A tag such as `v0.1.0` publishes it ([0061](decisions/0061-publish-the-image-on-github.md))
- [x] The MIT license, chosen by the project owner ([0063](decisions/0063-mit-license.md)). The licenses of the models and programs in the image are [listed](licenses.md)
- [x] The file storage works on a small disk, and the app warns before the disk is full ([0060](decisions/0060-small-volumes-and-a-disk-warning.md), [problem 0007](problems/0007-file-storage-stops-on-a-small-disk.md))

**Improvements** (requested by the project owner)

- [x] The headings of every page have an order that a screen reader can follow, and a test keeps it so
- [x] PDFs that bring no fonts keep their headings and captions in Docker too ([problem 0010](problems/0010-pdfs-without-fonts-in-the-image.md))
- [x] An answer can be stopped while it is written. The question returns to the field, nothing is saved, and the answer model stops
- [x] Many questions at once no longer hold up the dashboard ([problem 0011](problems/0011-many-questions-stopped-the-dashboard.md))
- [x] A short README with pictures. The manual is in the [guide](guide.md), and the part for developers in [development](development.md)

**Exit criteria**

- With stand-ins for three models, one question gives three answers from the same passages. A model that fails or is slow does not hold up the others, and the assistant stays unchanged until "Use this model".
- In a table with 1,000 rows, a filter on a column finds only matching rows in every place that answers or searches. A question or request cannot widen the filter of an assistant.
- A question about the last page of a 200-page file is answered from that page. No other conversation, search or assistant can find the file, and it is gone after the conversation is deleted.
- With stand-ins for Discord and Telegram, a file is used only if the builder allows it, and a file that is too large gets a reply with the reason.
- On a computer without the source code, the published file and one command lead to the setup page. The image contains no keys and no data.
- With 6 GB of space, files can still be added after the storage has restarted. When space runs low, admins see a warning before files are refused.
- After the update, existing tables, chats and test runs behave as before, without processing anything again.

## Phase 14: Easier and safer

**Goal:** Someone without technical knowledge sets up the app without leaving the page they are on, on a computer or a phone, and the app holds up against the attacks of the OWASP Top 10.

**Models**

- [x] The model providers of RAGFlow that offer answer, embedding or ranking models
- [x] Providers come first on the Models page, because everything else needs them
- [x] Adding and changing a provider, Tavily or Langfuse happens in a pop-up. A wrong key is explained there
- [x] A search field for long lists of providers and models

**Other pages**

- [x] Files are uploaded as soon as they are chosen or dropped
- [x] The Publish tab shows one place to publish at a time
- [x] On a phone, the header is short, no menu item is cut off, and everything is large enough to tap
- [x] The mark of RagItUp beside its name. "Private" and "Public" stand in the same place everywhere
- [x] Buttons show that they are working, and a page with unsaved settings asks before it is left
- [x] The text stays in place when another page opens
- [x] Help texts are short, with the rest behind "More"
- [x] Knowledge bases are created on a page of their own, like assistants. The kinds of sources are a list that says what each one copies
- [x] Accounts and backup are tabs beside your own account
- [x] A drawing of its own on the Overview page
- [x] A file of any type is shown beside its passages, and a click on a passage shows its place ([0074](decisions/0074-show-the-file-beside-its-passages.md))

**Security**

- [x] Check the app against each category of the OWASP Top 10, fix what is missing, and write down how each one is handled

**Exit criteria**

- From an empty app, an admin connects a provider and chooses models without leaving the Models page. A wrong key shows its reason in the pop-up and nothing is saved.
- Without JavaScript, the same works with full pages.
- At a width of 390 pixels, no page scrolls sideways, and buttons and menu items are at least 44 pixels high.
- Each category of the OWASP Top 10 has a test, or a written reason why it does not apply.

## Backlog

Not scheduled. An item moves into a phase only by agreement. The full list of settings is in [IDEA.md](../IDEA.md#settings).

- **Models:** Azure OpenAI, Amazon Bedrock and Replicate, which have formats of their own
- **Files:** recordings, turned into text with a speech model from a provider
- **Data sources:** code, issues and wikis on GitHub, files in Slack, Microsoft 365 mailboxes, properties of Notion database entries, databases and the other RAGFlow sources
- **Voice:** asking by voice, and answers read aloud, with speech models from a provider
- **Web search:** other services than Tavily
- **Chat window:** its own words in other languages
- **Chat apps:** WhatsApp, Lark, DingTalk, WeCom and QQ
- **Knowledge:** labels for single passages of other files than tables, own patterns for headings, the first passage as context for all others
- **People:** several teams, a role that can only ask and search, sign-in through a company account, a second factor, a page with sign-ins and refused requests
- **Search page:** a mind map of the results
- **API:** creating and changing assistants, knowledge bases and passages

## Not planned

These are separate RAGFlow products rather than settings, and the core flow does not need them:

- The visual agent workflow and ingestion pipeline builders, and the MCP connections and code execution they use
- Knowledge graphs, wikis and other compiled knowledge
- Agent memory
