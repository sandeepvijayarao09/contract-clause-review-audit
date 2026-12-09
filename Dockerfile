# Stage 1: build the React UI
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 2: API + built UI
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
RUN uv sync --frozen --no-dev
COPY data/ data/
COPY results/ results/
COPY --from=web /web/dist web/dist
ENV PATH="/app/.venv/bin:$PATH" DATABASE_URL="sqlite:////app/review.db"
EXPOSE 8791
# load is idempotent: contracts already in the DB are skipped
CMD ["sh", "-c", "clausereview load --db \"$DATABASE_URL\" && clausereview serve --db \"$DATABASE_URL\" --host 0.0.0.0 --port 8791"]
