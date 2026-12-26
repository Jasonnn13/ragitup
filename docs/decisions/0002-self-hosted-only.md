# 0002: Self-hosted only

- **Status:** accepted
- **Context:** RagItUp could be a hosted service, self-hosted software, or both. The first audience is internal use.
- **Decision:** Support self-hosting only.
- **Why:** It fits internal use and a personal proof of concept, and it avoids running a service for other people.
- **Rejected alternatives:**
  - **Hosted service:** needs billing, isolation between customers and ongoing operations.
  - **Both:** has the same costs, plus two deployment models to maintain.
- **Consequences:** Whoever installs RagItUp handles updates, backups and network access. Installation has to be simple. Documents stay on that machine, except for the text sent to the chosen model providers and the messages sent through connected chat apps.
