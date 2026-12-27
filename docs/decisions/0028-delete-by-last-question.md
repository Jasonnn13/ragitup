# 0028: Delete a conversation some days after its last question

- **Status:** accepted
- **Context:** Conversations can contain personal data, and they grow without end. A builder should be able to have them deleted automatically.
- **Decision:** Each assistant has its own number of days, and it is off by default. A conversation is deleted as a whole when its last question is older than that. A background thread checks this every hour.
- **Why:**
  - Assistants have different audiences, so one may need a shorter time than another.
  - A conversation that is still being used stays complete, so follow-up questions keep working.
  - Nothing is deleted unless someone asked for it.
- **Rejected alternatives:**
  - **One setting for the whole app:** simpler, but the strictest assistant would decide for all.
  - **Delete single questions by age:** follow-up questions would lose what they refer to.
- **Consequences:**
  - A conversation that is used every day is never deleted automatically.
  - Test questions made from a conversation stay. So does what was already sent to Langfuse or is in a backup.
