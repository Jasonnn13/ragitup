# RagItUp

Build an assistant that answers from your own documents, and put it on your website, in Discord or in Telegram. You need no technical knowledge to use it, and it runs on your own computer or server.

![A chat with an assistant. Each answer has numbers that point to the passages it comes from, shown beside it.](docs/images/chat.png)

## What it does

- **Answers with sources.** Every answer shows the passages it comes from.
- **Your content.** PDF, Word, Excel, PowerPoint, web pages, emails and scans, or synced from websites, Notion, GitHub, Google Drive, Slack and mailboxes.
- **Your choice of model.** OpenRouter, Anthropic, Google Gemini, OpenAI-compatible services, or your own models with Ollama. You use your own API key.
- **Help when an answer is wrong.** RagItUp shows at which step the right text got lost, and what to change.
- **Models side by side.** Ask up to three models the same question, then keep the best one.
- **Tests.** Save questions with the answers you expect, and see whether a change made them better.
- **Ready to publish.** A link, a chat button for your website, a Discord or Telegram bot, or an API that works like the one of OpenAI.

| Why is this answer bad? | Compare answer models |
| --- | --- |
| ![The steps from the document to the answer. The last one failed, and two suggestions follow.](docs/images/why.png) | ![Three models answer the same question next to each other, with time and tokens.](docs/images/compare.png) |

The pictures show made-up documents and models.

## Start it

You need [Docker](https://docs.docker.com/get-docker/) with 4 GB of memory and 6 GB of free disk space, and an API key of a model provider. The simplest is [OpenRouter](https://openrouter.ai/keys): one key covers every type of model, and some models are free.

1. Save [`docker-compose.yml`](https://raw.githubusercontent.com/Jasonnn13/ragitup/main/docker-compose.yml) in a new folder named `ragitup`.
2. Run `docker compose up -d` in that folder. The first start downloads about 1.5 GB.
3. Open <http://localhost:8000> and create the first account.
4. Follow [Build an assistant](docs/guide.md#build-an-assistant).

The ready-made image is for Intel and AMD processors. On others, such as Macs with Apple chips, clone this repository and run `docker compose up -d --build`. This has not been tested there.

**Good to know**

- The text of your documents and questions is sent to the model providers you choose, and they charge your account for it. With models on your own machine, it stays there.
- Only your own computer can open RagItUp until you change that. Use it on a private network, not on the open internet.

## Status

Early development, and a personal project. It has been used with real accounts of OpenRouter, Google Gemini and Discord. The connections to Notion, Google Drive, Slack, mailboxes, Telegram, web search, Langfuse and local models have only been tested with stand-ins, so expect some bugs there. The [roadmap](docs/roadmap.md#open-tests) lists what is not tested yet.

## Guide

- [Build an assistant](docs/guide.md#build-an-assistant)
- [Open it to your network](docs/guide.md#open-it-to-your-network) and [work with others](docs/guide.md#work-with-others)
- [Back up your data](docs/guide.md#back-up-your-data), and [stop or update the app](docs/guide.md#stop-and-update)
- [Use it from your programs](docs/guide.md#use-it-from-your-programs)
- [Use local models](docs/guide.md#use-local-models)
- [All settings](docs/guide.md#settings)

## Development

[How to run it from the source code and test it](docs/development.md), the [architecture](docs/architecture.md), the [decisions](docs/decisions) and the [problems](docs/problems) found on the way. The [idea](IDEA.md) is inspired by [RAGFlow](https://github.com/infiniflow/ragflow).

## License

[MIT](LICENSE). The models, packages and programs that RagItUp uses have [their own licenses](docs/licenses.md).
