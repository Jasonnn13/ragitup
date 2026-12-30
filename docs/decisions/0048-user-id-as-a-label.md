# 0048: The user ID from a website is only a label

- **Status:** accepted
- **Context:** Builders want to see who asked a question in the embedded chat. The website knows its signed-in people, but RagItUp does not, and published chats have no sign-in ([0014](0014-private-network-for-embedded-users.md)).
- **Decision:**
  - The website adds an ID to the snippet as `data-user`. For the full-page chat it stands after the `#` of the address.
  - It is saved with a new conversation, cut to 255 characters, and shown on the Questions tab. It gives no access and changes no answer.
- **Why:**
  - It needs one attribute and no code on the server of the website.
  - Browsers do not send the part after the `#` to servers, so the ID does not end up in logs of addresses.
- **Rejected alternatives:**
  - **An ID signed by the website:** could be trusted, but needs a shared secret and code on every website. Nothing in RagItUp depends on who asks yet.
  - **The ID as a normal part of the address:** would be written to the logs of the app and of any proxy.
- **Consequences:**
  - A visitor can change the ID, so it must never decide what someone may see. The Publish page says so.
  - The ID can be personal data. It is deleted with the conversation.
