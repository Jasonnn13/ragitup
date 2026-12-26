# 0005: Server-rendered dashboard

- **Status:** proposed
- **Context:** The dashboard is mostly forms, lists and status pages, plus one streaming chat. The project is written in Python by one person.
- **Decision:** Use FastAPI with Jinja2 templates and HTMX. Write small pieces of plain JavaScript for the chat and the widget.
- **Why:** One language and one codebase, with no separate frontend build. FastAPI also handles streaming and validates input.
- **Rejected alternatives:**
  - **React frontend with a Python API:** better for rich interaction, but adds a second toolchain and an API layer that only the dashboard would use.
  - **Streamlit or Gradio:** fastest for a demo, but gives too little control over layout, sign-in and the embeddable widget.
  - **Django:** includes accounts and an admin site, but that site is not designed for non-technical users, and streaming answers beside a permanent Discord connection fit less naturally.
- **Consequences:** Very interactive screens will take more work. If one is needed later, it can be built separately without replacing the rest.
