# 0065: Pop-ups show the pages that already exist

- **Status:** accepted
- **Context:** Connecting a provider, Tavily or Langfuse led to another page and back. The project owner wants pop-ups for that. Long lists of providers and models also need a search, and on a phone the menu took much of the first screen.
- **Decision:**
  - A link with `data-popup` loads the page behind it and shows its content in the browser's own `<dialog>`. Forms in it are sent the same way, and an error appears in the pop-up. When something was changed, the page behind it is loaded again.
  - A select field with more than 15 models gets a "Search" button, which opens the same kind of pop-up with a search field.
  - On narrow screens, the menu is at the bottom, with an icon and a word for each of its five entries.
- **Why:** There is one form and one address for each setting, with the checks it already had. Without JavaScript, the links open the full pages. The browser keeps the focus in a dialog, closes it with Escape and returns to the link.
- **Rejected alternatives:**
  - **Forms written into the Models page:** every provider would need its hidden form there, and a second way to show errors.
  - **HTMX for the pop-up:** it can load a part of a page, but opening, closing, and choosing between "show the error" and "finished" would need a script of the same size.
  - **A library for select fields with search:** a new dependency for about 60 lines. The select field stays, so phones keep their own way to choose.
  - **Tabs that scroll sideways for the menu on a phone:** the last entry was cut off, which is what we wanted to fix.
- **Consequences:**
  - Only pages under `/models` open in a pop-up. Another page needs its own idea of when it is finished.
  - Unsaved choices of default models are lost when a provider is added in between.
  - The scripts have no automatic tests. They were tried in Edge, on a computer and in the size of a phone.
