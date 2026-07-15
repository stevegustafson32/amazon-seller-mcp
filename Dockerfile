# Single image, two roles. Railway overrides CMD per service:
#   worker  -> python -m amazon_seller_mcp.ingestion.scheduler   (default below)
#   mcp     -> python -m amazon_seller_mcp.mcp.server
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first (better layer caching), then the rest of the source.
COPY pyproject.toml README.md ./
COPY amazon_seller_mcp ./amazon_seller_mcp
RUN pip install .

COPY db ./db
COPY scripts ./scripts
COPY config ./config

EXPOSE 8000

# Default role is the worker (ingestion scheduler). The MCP web service overrides
# this CMD via railway.json. Running with WORKDIR=/app means the in-tree package
# and the db/ SQL files resolve correctly.
CMD ["python", "-m", "amazon_seller_mcp.ingestion.scheduler"]
