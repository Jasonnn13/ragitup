# 0016: A sync removes a page only when its absence is certain

- **Status:** accepted
- **Context:** Pages deleted at the source should disappear from the knowledge base. A source that is broken, or lists only some of its pages, looks similar. Notion states that its search "can't provide a complete inventory" of the pages a connection can see.
- **Decision:** Pages are removed at the end of a sync, and only under these conditions:
  - The list of pages could be read and is not empty.
  - At least one page could be read or is unchanged.
  - The list was not cut off at the page limit, or the page's own address says that it is gone (HTTP 404 or 410).
  - For Notion, the missing page was also requested by its ID, and Notion answered that it does not exist or is in the trash.
- **Why:** Content that stays too long is a small problem. Losing a whole knowledge base because a website was down for a minute is a large one, and embedding it again costs money.
- **Rejected alternatives:**
  - **Remove everything that is not listed:** simple, but would delete Notion pages that still exist.
  - **Never remove:** safe, but assistants would answer from deleted pages. It remains available as a setting for each source.
- **Consequences:** Deleting the last page of a source makes the sync fail instead of emptying the knowledge base. To remove everything, delete the source.
