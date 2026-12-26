# 0017: Websites in the private network must be allowed by name

- **Status:** accepted
- **Context:** A website source makes the app send requests to addresses that come from a website. From inside the private network, the app can reach servers that outsiders cannot, such as Qdrant. Reading an intranet website is still a sensible use.
- **Decision:** Website sources reach only public IP addresses. The setting `RAGITUP_PRIVATE_SITES` lists host names that may be private.
- **Why:** The safe behavior is the default. Whoever runs the app knows which internal servers may be read, and a website cannot change that list.
- **Rejected alternatives:**
  - **Allow whatever the admin enters:** simpler, but the admin sees only a name, and the owner of the website decides where it leads.
  - **An option for each source in the dashboard:** easier to find, but easy to turn on without understanding the risk.
- **Consequences:** Adding an intranet website needs a change in `.env` and a restart. The error message names the setting. A web proxy between the app and the internet may not work with HTTPS websites, because it receives an IP address instead of a name.
