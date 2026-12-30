# 0040: Emails are read from one folder over IMAP

- **Status:** accepted
- **Context:** Support questions and their answers are often in a mailbox. Mail providers have their own APIs, and IMAP is the one way in that most share.
- **Decision:**
  - A source is one folder, read over encrypted IMAP with a password.
  - Only the newest emails are read, up to a number the builder chooses. Older ones leave the knowledge base.
  - Each email is a document, and each attachment that RagItUp can read is one of its own. Pictures are left out.
  - The folder is opened read-only, and emails stay unread.
  - The mail server must be on the public internet, unless it is allowed by name as in [0017](0017-private-websites-must-be-allowed.md).
- **Why:**
  - Python has an IMAP client, so no dependency is needed, and it works with most providers.
  - A folder that people fill on purpose keeps private emails out of the answers. The page says so before the password is entered.
  - A mailbox only grows. Keeping the newest emails limits the cost and forgets outdated answers.
- **Rejected alternatives:**
  - **Signing in with Google or Microsoft (OAuth):** needs an app registered with each provider and a public address to return to, which a self-hosted app in a private network does not have.
  - **One document for each conversation:** follow-ups would be together, but mail programs do not agree on which emails belong together.
- **Consequences:**
  - Outlook.com and Microsoft 365 do not work, because they no longer accept passwords for IMAP. Gmail needs an app password.
  - Emails quote earlier ones, so the same text can be in several passages.
