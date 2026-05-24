# Use a slim Python image
FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install deps first (cached layer unless pyproject.toml changes)
COPY pyproject.toml README.md ./
RUN uv pip install --system .

# Copy application code (.dockerignore excludes .env, gcp-sa.json, *.db)
COPY . .

# DB lives at /data/riskometer.db so it survives container restarts
# (App Runner is ephemeral — DB resets on each deploy, which is intentional for UAT)
ENV DATABASE_URL=sqlite:////data/riskometer.db
RUN mkdir -p /data

EXPOSE 8080

CMD ["python", "-m", "riskometer.main"]
