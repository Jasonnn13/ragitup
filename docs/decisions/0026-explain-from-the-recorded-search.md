# 0026: Explain a bad answer from its recorded search

- **Status:** accepted
- **Context:** A builder sees a bad answer and has to know what to change: the files, the search settings or the answer model. The app must tell four causes apart: the text is missing, was not found, scored too low, or was ignored by the model. The app cannot know what the right answer is.
- **Decision:** Save with every answer and test result which passages its search compared, with their scores and the settings used. When a builder asks why an answer is bad, they enter what it should have said. For a test this is already known. The app looks for the passages that share the most words with it in all knowledge bases, and follows the best one through the recorded search with fixed rules.
- **Why:**
  - The recorded search shows what really happened. Settings and files may have changed since.
  - Fixed rules cost nothing, need no provider, and give the same result each time.
  - Each cause leads to one step in the app that can be changed, with exact numbers.
- **Rejected alternatives:**
  - **Search again when someone asks:** nothing to store, but it explains today's search and not the answer in question.
  - **Let the answer model explain:** costs requests, and it can only guess about passages it was never given.
  - **Find the expected passage by meaning:** finds other wordings, but costs a request and depends on the same search model that may be the problem.
  - **Mark the right passage by hand:** exact, but the builder has to find it first. They can correct the app's choice instead.
- **Consequences:**
  - Each answer takes about 7 KB more in the database with the default settings, and at most about 25 KB. It is deleted with its conversation or test run.
  - An expected answer in other words than the file can be reported as missing. The page says so.
  - A passage counts as changed after it was edited, processed again, or turned on or off. The app then says to ask again, because the old text is gone.
  - Answers from before this feature cannot be explained.
