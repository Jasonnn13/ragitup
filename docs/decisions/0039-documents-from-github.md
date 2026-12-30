# 0039: GitHub sources read documents, not code

- **Status:** accepted
- **Context:** Teams keep guides and manuals in GitHub repositories, next to code, logos and settings files.
- **Decision:**
  - A source is one repository, or one of its branches or folders, given by the address that the browser shows.
  - Only files that could also be uploaded are read, without pictures.
  - The files are listed and loaded through GitHub's API. A file is loaded again only when its content hash in the list differs.
  - A token is optional and needed only for private repositories. The help asks for one that can only read this repository.
- **Why:**
  - One request lists a whole repository with the hash of each file, so a sync without changes costs two requests.
  - Code split into passages of plain text gives poor answers, and would hide the documents among it.
- **Rejected alternatives:**
  - **Cloning with git:** needs git in the image, and loads the whole history and all code.
  - **Reading code too:** needs its own way of splitting. It can be added if someone asks for it.
  - **A GitHub App:** no personal token, but every installation would have to register its own app.
- **Consequences:**
  - Without a token, GitHub allows 60 requests an hour, so a public repository with more documents needs one for its first sync.
  - Issues, pull requests, wikis and GitHub Enterprise servers are not read.
  - A token ends at the date chosen on GitHub, and the sync then fails until a new one is entered.
