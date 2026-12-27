# 0007: SQLite for app data

- **Status:** superseded by [0024](0024-postgresql-for-app-data.md)
- **Context:** Accounts, settings, files, chunks, conversations and background jobs need a database. Knowledge search is handled by Qdrant ([0006](0006-qdrant-for-knowledge-search.md)). The app runs on one machine for internal use.
- **Decision:** Use one SQLite file. Change the schema only through numbered SQL migrations.
- **Why:** It is part of Python, needs no service and is easy to back up. The expected number of users is small.
- **Rejected alternatives:**
  - **PostgreSQL:** handles many simultaneous writers, but adds a third service with no benefit at this size.
  - **Qdrant for everything:** it is built for search, not for related records and transactions.
- **Consequences:** Only one write can happen at a time, so write transactions must be short. Moving to PostgreSQL later would mean porting the SQL.
