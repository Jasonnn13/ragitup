FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
# The models that read PDFs and scans. Docling uses neither the ONNX copy nor the fast table model here.
ENV DOCLING_ARTIFACTS_PATH=/models
RUN for try in 1 2 3; do \
        .venv/bin/docling-tools models download layout tableformer -o /models && break; \
        [ $try -lt 3 ] || exit 1; \
    done \
    && for try in 1 2 3 4 5; do \
        .venv/bin/docling-tools models download rapidocr --rapidocr-backend-lang torch:ch \
            -o /models && break; \
        [ $try -lt 5 ] || exit 1; \
    done \
    && rm -r /models/docling-project--docling-layout-heron-onnx \
        /models/docling-project--docling-models/model_artifacts/tableformer/fast
ENV HF_HUB_OFFLINE=1
# Without fonts, Docling draws the text of PDFs that bring none as empty boxes, and finds fewer headings.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-liberation \
    && rm -r /var/lib/apt/lists/*
COPY README.md LICENSE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

# A new volume mounted at /data takes over this owner.
RUN useradd --system ragitup && install -d -o ragitup /data
USER ragitup
ENV RAGITUP_DATA_DIR=/data PATH=/app/.venv/bin:$PATH

EXPOSE 8000
# One worker only: see docs/decisions/0008-single-app-process.md
CMD ["uvicorn", "--factory", "ragitup.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
