# 0009: A Slack test failed every day after noon

- **Status:** solved
- **Symptom:** From 12:00 UTC on, `test_only_the_chosen_days_are_kept` failed with `assert '1 removed' in …`. The sync ended with "The app sees no messages from the last 2 days".
- **Root cause:** The messages of the test are from noon, and the newest one is 1.5 to 2.5 days old, depending on the time of day. The test asked for the last 2 days, so after noon it was outside. The app was right.
- **Solution:** The test asks for the last 3 days, which is between the ages of both messages at any time.
- **Prevention:** A comment in the test names the ages. It was run as if it were 0, 6, 12 and 16 hours later.
