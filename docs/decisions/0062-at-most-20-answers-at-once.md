# 0062: At most 20 answers at the same time

- **Status:** accepted
- **Context:** An answer waits for the model for seconds or minutes and holds a thread and a database connection for that time. There are 40 threads and 50 connections for the whole app ([problem 0011](../problems/0011-many-questions-stopped-the-dashboard.md)).
- **Decision:** At most 20 answers are written at once, over all assistants and channels. Comparisons of models and summaries on the search page count too. The next question is refused at once with a request to try again. Programs get the status 429.
- **Why:**
  - An answer needs up to two connections, so 20 of them always leave some for the pages.
  - With 8 seconds for each answer, 20 at once are about 150 questions a minute. That is plenty for the first audience, one organization.
- **Rejected alternatives:**
  - **Let the question wait for a place:** waiting would hold a thread too, which is what has to be saved.
  - **More threads and connections:** only moves the limit, and PostgreSQL allows 100 connections by default.
  - **Asynchronous code for answers:** holds no threads, but the search, the database and all readers would have to be rewritten.
- **Consequences:** In a rush, some people have to ask again. A refused question from a web page or a bot still counts towards the hourly limit. Test runs do not count towards the 20, because only one test is asked at a time.
