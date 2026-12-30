# 0044: People choose their password with a link that works once

- **Status:** accepted
- **Context:** A new person needs a first password, and someone who forgot theirs needs a new one. The app sends no email.
- **Decision:**
  - An admin creates a link and sends it in any way they like. It works once, for 3 days, and is shown only once. A new link ends the one before.
  - The same kind of link resets a password. Using it signs the person out everywhere else.
  - The secret part of the link is behind the `#`. The database holds only a hash of it, and backups leave it out.
- **Why:**
  - No admin ever knows the password of someone else, and nobody has to remember to change a temporary one.
  - Browsers do not send the part behind the `#` to the server, so it does not reach the logs of the app or of a proxy.
- **Rejected alternatives:**
  - **An admin types a first password:** two people know it, and it is often kept.
  - **Invitations by email:** needs a mail server, which many people cannot set up.
- **Consequences:**
  - Whoever opens the link first gets the account, so it should be sent to the right person. If the link no longer works for them, an admin creates another one, which locks out whoever used it.
  - The page needs JavaScript to read the link.
  - If the only admin forgets their password, nobody can create a link for them. Another admin should therefore exist.
