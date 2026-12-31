# 多阶段构建：支持 linux/amd64 与 linux/arm64（运行镜像不含 Node.js）
FROM node:22-slim AS frontend_builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build


FROM ghcr.io/astral-sh/uv:0.11 AS uv_bin

FROM python:3.12-slim AS builder

COPY --from=uv_bin /uv /uvx /usr/local/bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable


FROM python:3.12-slim AS runtime

ARG TARGETARCH
# 对齐 configs/compatibility.toml 锁定的 biliup 兼容基线；若使用本地自编译二进制，
# 可将 INSTALL_BILIUP=false 并在 docker-compose.yml 中挂载 /usr/local/bin/biliup
ARG INSTALL_BILIUP=true
ARG BILIUP_VERSION=1.5.1
ARG BILIUP_REPO=biliup/biliup

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        tzdata \
        xz-utils \
    && rm -rf /var/lib/apt/lists/*

RUN if [ "${INSTALL_BILIUP}" = "true" ]; then \
        case "${TARGETARCH}" in \
            amd64) ARCH_NAME="x86_64-linux" ;; \
            arm64) ARCH_NAME="aarch64-linux" ;; \
            *) echo "不支持的目标架构: ${TARGETARCH}" >&2; exit 1 ;; \
        esac; \
        URL="https://github.com/${BILIUP_REPO}/releases/download/v${BILIUP_VERSION}/biliupR-v${BILIUP_VERSION}-${ARCH_NAME}.tar.xz"; \
        echo "下载 biliup: ${URL}"; \
        curl -fL "${URL}" -o /tmp/biliup.tar.xz \
        && mkdir -p /tmp/biliup_extract \
        && tar -xJf /tmp/biliup.tar.xz -C /tmp/biliup_extract \
        && find /tmp/biliup_extract -type f -name "biliup" -exec install -m 0755 {} /usr/local/bin/biliup \; \
        && rm -rf /tmp/biliup.tar.xz /tmp/biliup_extract; \
    fi

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=frontend_builder /frontend/dist /app/frontend_dist
COPY configs/compatibility.toml /app/configs/compatibility.toml
COPY configs/app.example.toml /app/configs/app.example.toml

RUN mkdir -p /app/data/covers /app/logs /data/cookies /srv/bililive \
    && chmod -R 0777 /app/data /app/logs /data/cookies

ENV PATH="/app/.venv/bin:${PATH}" \
    HOME="/app/data" \
    XDG_DATA_HOME="/app/data/.local/share" \
    XDG_CONFIG_HOME="/app/data/.config" \
    XDG_CACHE_HOME="/app/data/.cache" \
    TZ="Asia/Shanghai" \
    PYTHONUNBUFFERED="1"

EXPOSE 8090

ENTRYPOINT ["biliup-live"]
CMD ["serve", "--config", "/app/configs/app.toml"]
