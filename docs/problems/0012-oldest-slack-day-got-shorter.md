# 0012: The oldest day of a Slack source got shorter with each sync

- **Status:** solved
- **Symptom:** Messages of the oldest day left the knowledge base one after the other. Each sync counted that day as changed, so it was processed again and the search model was charged for it.
- **Root cause:** One page has the messages of one channel and day, but the limit was a time: now minus the chosen number of days. During the oldest day, every sync cut off a few more of its first messages.
- **Solution:** The limit is midnight (UTC) at the start of the oldest day. A day is now kept whole and then removed at once.
- **Prevention:** `test_the_oldest_day_stays_whole` in `tests/test_slack.py` reads a message from the first minute of the oldest day.
