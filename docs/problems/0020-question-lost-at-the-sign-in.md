# 0020: A question was lost when the sign-in had ended

- **Status:** solved
- **Symptom:** Someone asked a question after their sign-in had ended. The sign-in opened and led back to the chat, but the question was gone.
- **Root cause:** The script loads the page again to show the sign-in, which empties the field.
- **Solution:** The browser keeps the question for this tab, and the field has it again after the sign-in. It is not sent by itself. This also holds for comparing models. Attached files have to be chosen again, because a page cannot fill in files.
- **Prevention:** `test_question_is_kept_when_the_sign_in_ended` in `tests/test_scripts.py`.
