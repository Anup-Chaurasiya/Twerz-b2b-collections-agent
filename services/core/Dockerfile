FROM python:3.12.16-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src src
RUN uv sync --locked --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
COPY alembic.ini .
COPY migrations migrations
