# 0004: A synced website could reach the private network or exhaust the app

- **Status:** solved
- **Symptom:** Found in a security review, not in use. All three needed an admin to add a website that is hostile or was taken over.
- **Root cause:**
  - A website was recognized by its host name only. `www.example.com` counts as `example.com`, so a public website could list pages under the other name and point that name to a server in the private network. A name could also change its IP address after the first request.
  - Compressed answers were unpacked by httpx before their size was checked. An answer packed several times could grow to gigabytes in one step.
  - A page could choose any text encoding that Python knows, including ones that take very long for long texts.
- **Solution:** The IP address is looked up and checked before every request, also after a redirect, and the connection goes to exactly that address ([0017](../decisions/0017-private-websites-must-be-allowed.md)). Answers that are packed more than once are refused. Only encodings used on the web are accepted, and everything else is read as UTF-8.
- **Prevention:** Tests cover each case. A new kind of source that reads addresses chosen by others must use `pinned_request`.
