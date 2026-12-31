# 0014: A list showed the sign-in or an error page inside itself

- **Status:** solved
- **Symptom:** While files were processed, the list of files was replaced by the whole sign-in page if the sign-in had ended, or by "The database cannot be used right now" after one failed request. It then never refreshed again. The lists of syncs and test runs did the same.
- **Root cause:** htmx follows a redirect and shows what it gets. Since version 4 it also shows the content of error responses. The next refresh was started only by a list that had arrived.
- **Solution:** A request of htmx without a sign-in gets the header `HX-Refresh`, so the whole page is loaded again. That leads to the sign-in and then back to the page. Error responses are not shown (`noSwap` in `base.html`), and a list that got no answer tries again every 10 seconds.
- **Prevention:** `test_list_that_refreshes_itself_does_not_show_the_sign_in` in `tests/test_accounts.py`. The part after an error happens in the browser and was checked there by hand.
