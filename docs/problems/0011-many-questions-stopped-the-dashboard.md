# 0011: Many questions at once stopped the dashboard

- **Status:** solved
- **Symptom:** While 30 people waited for answers, opening a page took 6 seconds. With 60 it took 16 seconds, and 28 of the questions failed, half of them with the status 503.
- **Root cause:** An answer is written over several seconds, with a database connection of its own. FastAPI also kept the connection of the request until the end of the response, so each answer held two of the 50 connections. From 25 answers on, nothing else could reach the database. There was no limit.
- **Solution:** The connection of a request is given back before its response is sent. At most 20 answers are written at the same time ([0062](../decisions/0062-at-most-20-answers-at-once.md)). In the same trial, a page now opens in 0.02 seconds.
- **Prevention:** `tests/test_many_questions.py` counts the connections of an answer and checks that one question too many is refused.
