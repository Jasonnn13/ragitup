# 0072: Scripts are tested in an installed browser without a window

- **Status:** accepted
- **Context:** Mistakes in the scripts were found only by looking at the pages. Two scripts waited for events that the installed version of htmx does not send, and no test noticed.
- **Decision:** `tests/browser.py` starts Edge, Chrome or Chromium without a window. It opens a real page of the app with the real scripts from a small server, and returns the page after some time. Each test decides what the server answers.
- **Why:** It runs the scripts as people do, including htmx. The browser lets waiting time pass at once, so a list that refreshes every 10 seconds is tested in about one. It needs no new package, and the machines of GitHub have Chrome.
- **Rejected alternatives:**
  - **Playwright as a dependency:** it can also click and type, but adds a package and a download of about 150 MB for a few tests.
  - **Node with a stand-in for the page:** it would test the stand-in, and needs Node.
- **Consequences:**
  - A test that has to click or type adds a small script to the page.
  - Without one of these browsers, the tests are skipped on a developer's machine. On GitHub they fail.
