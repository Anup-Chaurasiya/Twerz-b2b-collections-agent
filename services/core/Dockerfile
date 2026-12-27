FROM node:26.13.0-bookworm-slim AS ocr
WORKDIR /ocr
COPY ocr/package*.json ./
RUN npm ci --ignore-scripts --omit=dev
COPY ocr/read.cjs .
RUN cp -L /usr/lib/*/libstdc++.so.6 /tmp/libstdc++.so.6
RUN cp -L /usr/lib/*/libatomic.so.1 /tmp/libatomic.so.1
FROM python:3.12.16-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src src
RUN uv sync --locked --no-dev --no-editable
ENV PATH="/app/.venv/bin:$PATH"
COPY alembic.ini .
COPY migrations migrations
COPY --from=ocr /tmp/libstdc++.so.6 /usr/local/lib/libstdc++.so.6
COPY --from=ocr /tmp/libatomic.so.1 /usr/local/lib/libatomic.so.1
ENV LD_LIBRARY_PATH=/usr/local/lib
COPY --from=ocr /usr/local/bin/node /usr/local/bin/node
COPY --from=ocr /ocr /app/.venv/lib/python3.12/ocr
RUN node --version
ENV PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
CMD ["uvicorn","twerz.api:create_app","--factory","--host","0.0.0.0","--no-access-log"]
