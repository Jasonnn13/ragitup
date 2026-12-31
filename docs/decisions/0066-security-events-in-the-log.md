# 0066: Security events are lines in the app's log

- **Status:** accepted
- **Context:** Nothing recorded who signed in, who changed something, or that someone was guessing passwords. The OWASP Top 10 asks for that (A09). Lines in the log also had no time.
- **Decision:** One place, which sees every request, writes a line for each change by a signed-in person or a key, and for each refused request. The sign-in adds a line for each success, wrong password and pause. A line has the time, the level, the event and its details as JSON. Normal events have the level `INFO`, suspicious ones `WARNING`. Docker keeps the last 50 MB.
- **Why:**
  - A new page is covered without anyone thinking of it.
  - JSON is easy to read for tools, and keeps a line break in an address from looking like another entry.
  - The log is outside the app, so someone who takes over an account cannot delete the traces there.
- **Rejected alternatives:**
  - **A table in the database and a page for admins:** easier to read without technical knowledge, but it needs its own rules for how long entries are kept, and a restored backup would replace it. In the backlog.
  - **A line in each function that changes something:** says more about each change, but is easily forgotten.
  - **The name typed at a failed sign-in:** people type their password in the wrong field. The line has the ID of the account if there is one.
- **Consequences:**
  - A line says that `/accounts/2` was changed, but not what was changed.
  - Docker hides the visitors' addresses, so they are not in the line.
  - Opening private content of someone else answers "not found" and is not recorded as refused.
