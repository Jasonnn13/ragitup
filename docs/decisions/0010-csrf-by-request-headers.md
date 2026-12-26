# 0010: Block cross-site requests by their headers

- **Status:** accepted
- **Context:** Another website must not be able to submit forms to RagItUp in the name of a signed-in user (CSRF).
- **Decision:** One check for the whole app refuses any request that changes data if the browser's `Sec-Fetch-Site` header says it came from another site. If that header is missing, `Origin` must match the host. Only known host names are accepted, because the check depends on the host being genuine.
- **Why:** It covers every form automatically, including setup and sign-in, so a new form cannot be left unprotected by mistake.
- **Rejected alternatives:**
  - **A CSRF token in every form:** works in any browser, but each form has to include it, and forms shown before sign-in need separate handling.
  - **`SameSite` cookies alone:** they do not protect setup and sign-in, and they treat other ports and subdomains as the same site.
- **Consequences:** Requests with neither header are accepted, because they come from tools, not browsers. A custom host name must be listed in `RAGITUP_ALLOWED_HOSTS`.
