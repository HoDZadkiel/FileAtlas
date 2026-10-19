# FileAtlas 映像（選用部署方式；原生安裝請見 README）
# 建置（在專案根目錄執行）：docker build -f deploy/Dockerfile -t fileatlas:latest .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY migrations ./migrations
RUN uv sync --frozen --no-dev --extra pg --no-editable \
    && rm -rf /root/.cache

ENV PATH=/opt/venv/bin:$PATH \
    FILEATLAS_CONFIG=/config/fileatlas.yaml

# 以非 root 執行；被管理目錄請以唯讀方式掛載（只有使用 organize / full 的 worker 需要可寫）
RUN useradd --system --uid 10001 --home /data fileatlas && mkdir -p /data && chown fileatlas /data
USER fileatlas
WORKDIR /data

EXPOSE 8765 9108
ENTRYPOINT ["fileatlas"]
CMD ["serve", "--host", "0.0.0.0"]
