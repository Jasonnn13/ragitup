# 0071: Settings pages remember which version they show

- **Status:** accepted
- **Context:** Builders share public knowledge bases and assistants. Their settings are one long form. If two people had it open, the second one to save replaced the changes of the first without noticing.
- **Decision:** The form carries the version of the row that it shows. The row is only changed if it still has this version. Otherwise nothing is saved, the page keeps what was typed and explains it, and saving again replaces the other changes. The version is `xmin`, which PostgreSQL gives every row and changes with every update.
- **Why:** The check is part of the update, so it also holds for two requests at the same moment. It needs no new column and cannot be forgotten by other code that changes the row.
- **Rejected alternatives:**
  - **A column with a counter:** every statement that changes the row would have to increase it.
  - **Saving only the changed fields:** two changes that are fine alone can be wrong together, such as a model and its instructions.
  - **Locking the settings while someone has them open:** a forgotten tab would block everyone else.
- **Consequences:**
  - Every change of the row counts, such as the number of days that questions are kept, or another answer model chosen while comparing.
  - Short forms, such as those for labels, sources and publishing, still keep the last change.
