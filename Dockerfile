FROM ghcr.io/astral-sh/uv:0.10.11 AS uv
FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/24kbrother/Aura-Video-MCP" \
      org.opencontainers.image.licenses="MIT"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=bind,from=uv,source=/uv,target=/usr/local/bin/uv uv sync --locked --no-dev
COPY server.py setup_ui.py setup.html settings.py moviepilot.py movie_download.py ./
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080
CMD ["/app/.venv/bin/uvicorn", "server:create_mcp_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
