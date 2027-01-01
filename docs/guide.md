# Guide

How to use RagItUp and run it for others. To start it, see the [README](../README.md#start-it).

## Build an assistant

1. Open **Models**, add one of the 75 providers and choose the default models. OpenRouter's free ones are at the top of each list.
2. Open **Knowledge**, create a knowledge base for the kind of documents you have, and add files: PDF, Word, Excel, PowerPoint, web pages, emails, text, Markdown or CSV. Its **Sources** tab copies content from websites, Notion, GitHub, Google Drive, Slack or a mailbox and keeps it up to date.
3. Open **Assistants**, create one and ask it something in **Test chat**. Not sure which model to use? **Compare answer models** there shows the answers of up to three next to each other.
4. In its **Tests** tab, save questions with the answers you expect, and run them after each change to see whether the answers got better.
5. Below a bad answer, open **Why is this answer bad?** to see where the right text got lost and what to change.
6. Open its **Publish** tab to get a link, a chat button for your website, or a bot for Discord or Telegram. Anyone on Telegram can find a bot by its username, so for internal knowledge, let it answer only chosen people and groups.

## Check how a file was read

Click the name of a file in a knowledge base. The file is on the left, and the passages that search and answers use are on the right. Click a passage to see its place in the file. Correct it under **Change**, or turn it off. PDFs and pictures look as they were made, and other files are shown as plain text and tables.

Passages from scans and pictures cannot always be found in the file. The name, labels and pages of the file are under **File settings**.

## Keep many files in order

With many files, define labels such as “Department” or “Valid until” in the **Labels** tab of a knowledge base. The answer model can fill them in for new files. The file list can then be filtered by them, and several files can be changed at once. In its settings, an assistant can be limited to files with certain labels, such as those that are still valid today.

In a knowledge base that is split as **Table**, a label can take its value from a column. Search and assistants can then be limited to matching rows, such as “Price is at most 100”.

## Files, pictures and the web in the chat

To let people ask about their own files, open the **Settings** of an assistant and turn on **Let people attach files to a question** under **Advanced**. The files count only for that conversation. People can attach them in the chats, in Discord and Telegram, and programs can send them through the API. Of files with more than about 20 pages, only the passages that fit the question are used.

To make diagrams, charts and photos count too, choose a **Picture model** on the **Models** page. Then set how many pictures of each file are described, in the **Settings** of a knowledge base. The descriptions are found like any other passage. People can then also attach pictures to a question, if the assistant accepts files.

To let people search the web too, an admin connects [Tavily](https://tavily.com) on the **Models** page. Then turn on **Let people search the web too** in the same settings. A globe appears beside the question. Only questions asked with it are sent to Tavily, never files or answers.

For questions that need several files, turn on **Let people choose a thorough answer** there. A magnifying glass appears beside the question. With it, the answer model looks at what was found and searches again for what is missing. Such answers take longer and cost more, so each counts as several questions towards the hourly limit.

In Discord and Telegram there are no such buttons. In the **Publish** tab, choose for each bot whether it searches the web and gives thorough answers.

## Search without an assistant

To look something up yourself, open **Search**. It searches several knowledge bases without an assistant and can sum up what it finds.

## What is sent to others

The text of your files, synced pages, attached files and questions is sent to the providers of the models you choose, which charge your account for it. With models on your own machine it stays there. See [Use local models](#use-local-models).

## Work with others

Click your name at the top, open the **Accounts** tab, add a person and send them the link that appears. With it they choose their own password. It works once, for 3 days. The app must be [open to your network](#open-it-to-your-network) for this.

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

**With an HTTPS proxy:** leave out `RAGITUP_BIND` if the proxy runs on the same machine. It must pass on the name in the address, and say in the header `X-Forwarded-Proto` that the connection was encrypted. Caddy does both with this file:

```
ragitup.example.internal {
    reverse_proxy 127.0.0.1:8000
}
```

## See who signed in and what was refused

The log has a line for each sign-in, each change and each refused request. The number of an account is at the end of its address on the **Accounts** page. This shows only wrong passwords and refused requests:

```
docker compose logs app | grep -E "sign_in_failed|sign_in_paused|refused"
```

In the PowerShell of Windows, replace `grep -E` with `Select-String`. Docker keeps the last 50 MB.

## Back up your data

**Download:** click your name at the top, open the **Backup** tab and download one file with everything: settings, documents, passages, conversations and tests. It contains your documents as readable text, so keep it in a safe place.

**Restore:** choose the file on the same page. **This replaces everything in the app, including all accounts.** In a new installation, first create any account, which is then replaced by the one from the backup. Search works at once, because no text has to be sent to a model again. Do not keep the old installation running if it has a Discord or Telegram bot, or both will answer.

**Encryption key:** it is not in the backup. Without it, only the saved API keys and tokens have to be entered again. To keep it, write down your `RAGITUP_SECRET_KEY`. If you never set one, copy the key that the app created:

```
docker compose cp app:/data/secret.key .
```

In another installation, set the content of that file as `RAGITUP_SECRET_KEY` before you restore the backup. Do not store the key together with the backup.

## Delete conversations

The **Questions** tab of an assistant deletes a single conversation, all of them, or automatically those whose last question is older than a number of days. Copies in Langfuse and in backups are not deleted.

## Use local models

RagItUp works with Ollama, LM Studio, vLLM and other servers that follow the OpenAI API format. You need an answer model and an embedding model.

1. Start the server so that it accepts connections from outside itself. For Ollama, set `OLLAMA_HOST=0.0.0.0`. On a shared network, block its port for others.
2. In Ollama, set the context length to 16,000 or more, for example with `OLLAMA_CONTEXT_LENGTH=16000`. With less, it drops passages without saying so.
3. Open **Models**, add the server and keep `host.docker.internal` in the address if it runs on the same machine as Docker.

## See how answers come about

Connect [Langfuse](https://langfuse.com) on the **Models** page to see the passages, prompts, answers, models and times of every question. Use its cloud or your own server, version 3.22 or newer. All questions, passages and answers are then sent there.

## Stop and update

Your data is kept in Docker volumes when you stop or update the app. To stop it, run `docker compose down`. **Adding `-v` to that command deletes all data.**

To update, first [download a full backup](#back-up-your-data). Then run `docker compose pull` and `docker compose up -d`. If you build the app from the source code, run `git pull` and `docker compose up -d --build` instead. When an update changes the database, the app first saves a copy of it, without the files. You find these copies on the **Backup** page.

Versions from before the first release kept their data in an SQLite file and a folder. The first start of this version copies both into the new database and file storage. The old file and folder are kept.

## Settings

All settings are optional. To change one, copy [`.env.example`](../.env.example) to `.env`, next to `docker-compose.yml`, and edit it there, then run `docker compose up -d` again.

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
