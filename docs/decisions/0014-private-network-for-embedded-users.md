# 0014: Published assistants rely on the private network

- **Status:** accepted
- **Context:** Internal content should not be open to everyone, but the first version has only an admin account. People who use the chat in another website have no account in RagItUp.
- **Decision:** A published assistant answers anyone who can reach its address. The app listens only on its own machine by default, and the README describes opening it to a private network.
- **Why:** It needs no change in the website that shows the chat, which fits a proof of concept for personal projects.
- **Rejected alternatives:**
  - **A token signed by the host website:** safer, because each question belongs to a known user, but needs code on that website's server.
  - **Accounts for all users:** out of scope for the first version.
- **Consequences:** RagItUp must not be reachable from the internet while an assistant with internal content is published. The list of allowed websites only stops other websites from showing the chat. The public ID is hard to guess, but it is not a secret, because every visitor of the website can see it.
