# ==============================================================================
# Stage 1: frontend-builder
# ==============================================================================
FROM node:26-slim AS frontend-builder

WORKDIR /app/frontend
COPY ./frontend /app/frontend
RUN rm -rf node_modules || true; \
    npm install --no-audit --progress=false && \
    npm run build && \
    rm -rf node_modules .cache

# ==============================================================================
# Stage 2: builder (Python 3.13 venv + MALLOC=libc Valkey for 16 KB Pi 5 pages)
# ==============================================================================
FROM ubuntu:26.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive
ENV UV_PYTHON_INSTALL_DIR=/opt/python
ENV UV_PYTHON_PREFERENCE=only-managed
ENV UV_PROJECT_ENVIRONMENT=/dispatcharrpy
ENV VIRTUAL_ENV=/dispatcharrpy
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

RUN apt-get update -o Acquire::http::No-Cache=true -o Acquire::Retries=5 && apt-get install --no-install-recommends -y \
    ca-certificates curl build-essential pkg-config \
    libpcre2-dev libxml2-dev libxslt1-dev zlib1g-dev libjpeg-dev libffi-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

RUN uv python install 3.13

WORKDIR /tmp/build
COPY pyproject.toml version.py README.md /tmp/build/
RUN uv sync --python 3.13 --no-cache --no-install-project --no-dev
WORKDIR /
RUN rm -rf /tmp/build

# Build Valkey 8.1.1 with MALLOC=libc (avoids 4 KB jemalloc segfault on Pi 5 16 KB pages)
ARG VALKEY_VERSION=8.1.1
ARG VALKEY_SHA256=3355fbd5458d853ab201d2c046ffca9f078000587ccbe9a6c585110f146ad2c5
RUN mkdir -p /tmp/valkey && \
    curl -fsSL "https://github.com/valkey-io/valkey/archive/refs/tags/${VALKEY_VERSION}.tar.gz" -o /tmp/valkey.tar.gz && \
    echo "${VALKEY_SHA256}  /tmp/valkey.tar.gz" | sha256sum -c - && \
    tar -xz --strip-components=1 -C /tmp/valkey -f /tmp/valkey.tar.gz && \
    rm -f /tmp/valkey.tar.gz && \
    cd /tmp/valkey && \
    make -j"$(nproc)" MALLOC=libc USE_SYSTEMD=no && \
    strip src/valkey-server src/valkey-cli && \
    install -m 0755 src/valkey-server /usr/local/bin/valkey-server && \
    install -m 0755 src/valkey-cli /usr/local/bin/valkey-cli && \
    ln -sf valkey-server /usr/local/bin/redis-server && \
    ln -sf valkey-cli /usr/local/bin/redis-cli && \
    rm -rf /tmp/valkey

# ==============================================================================
# Stage 3: final runtime image
# ==============================================================================
FROM ubuntu:26.04 AS final

ENV DEBIAN_FRONTEND=noninteractive
ENV UV_PYTHON_INSTALL_DIR=/opt/python
ENV VIRTUAL_ENV=/dispatcharrpy
ENV PATH="/dispatcharrpy/bin:/opt/python/bin:$PATH"
ENV DB_ENGINE=sqlite

RUN apt-get update -o Acquire::http::No-Cache=true -o Acquire::Retries=5 && apt-get install --no-install-recommends -y \
    ca-certificates curl nginx ffmpeg jq iproute2 procps \
    libpcre2-8-0 libxslt1.1 zlib1g libjpeg-turbo8 tzdata \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN rm -f /etc/localtime && cp -a /usr/share/zoneinfo/Etc/UTC /etc/localtime

COPY --from=builder /opt/python /opt/python
COPY --from=builder /dispatcharrpy /dispatcharrpy
COPY --from=builder /usr/local/bin/valkey-server /usr/local/bin/valkey-server
COPY --from=builder /usr/local/bin/valkey-cli /usr/local/bin/valkey-cli
COPY --from=builder /usr/local/bin/redis-server /usr/local/bin/redis-server
COPY --from=builder /usr/local/bin/redis-cli /usr/local/bin/redis-cli

WORKDIR /app
COPY . /app
COPY ./docker/nginx.conf /etc/nginx/sites-enabled/default
RUN rm -rf /app/frontend /app/docs /app/tests /app/.github
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

RUN for f in /app/docker/entrypoint*.sh /app/docker/init/*.sh; do \
        if [ -f "$f" ]; then \
            sed -i 's/\r$//' "$f" && chmod +x "$f"; \
        fi; \
    done

ARG TIMESTAMP
RUN if [ -n "$TIMESTAMP" ]; then \
        echo "Updating timestamp to ${TIMESTAMP} in version.py" && \
        sed -i "s|__timestamp__ = None.*|__timestamp__ = '${TIMESTAMP}'    # Set during CI/CD build process|" /app/version.py; \
    fi

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${DISPATCHARR_PORT:-9191}/" >/dev/null || exit 1

ENTRYPOINT ["/app/docker/entrypoint.sh"]
