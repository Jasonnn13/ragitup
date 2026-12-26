FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# A new volume mounted at /data takes over this owner.
RUN useradd --system ragitup && install -d -o ragitup /data
USER ragitup
ENV RAGITUP_DATA_DIR=/data PATH=/app/.venv/bin:$PATH

EXPOSE 8000
# One worker only: see docs/decisions/0008-single-app-process.md
CMD ["uvicorn", "--factory", "ragitup.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
