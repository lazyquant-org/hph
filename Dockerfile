# hypo-harness dashboard: the `hph` CLI (light dependencies only) + the prebuilt Next.js UI.
# The UI never reads the database or data: every /api route runs `hph api ...` in this container.

# ---- web build ------------------------------------------------------------------------------
FROM node:22-bookworm-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

# ---- python environment (embedding model + sqlite-vec / pgvector driver, no research stack) ---
FROM python:3.12-slim-bookworm AS py
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
RUN uv venv /opt/hph
ENV VIRTUAL_ENV=/opt/hph PATH=/opt/hph/bin:$PATH
RUN uv pip install "numpy>=1.24" "fastembed>=0.4" "sqlite-vec>=0.1.6" "sqlalchemy>=2.0,<2.1" "psycopg[binary]>=3.1"
COPY pyproject.toml README.md ./
COPY src ./src
COPY hypoq ./hypoq
# the image has no agent harness, so the wheel gets an empty skills folder
RUN mkdir -p skills && uv pip install --no-deps .
# The `dth` command for the Datasets tab. The default is the dth source archive (no `git` needed
# in the build stage). Override with another URL, wheel or requirement, or pass an empty value to build
# an offline image without dth:  docker build --build-arg DTH_SPEC= .
ARG DTH_SPEC="https://github.com/lazyquant-org/dth/archive/refs/heads/main.tar.gz"
RUN if [ -n "$DTH_SPEC" ]; then uv pip install "$DTH_SPEC"; fi

# ---- runtime ----------------------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS runtime
COPY --from=node:22-bookworm-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=py /opt/hph /opt/hph
# HOSTNAME and HPH_HOST are the address inside the container: publish the port on 127.0.0.1 to keep the dashboard on this computer, as docker-compose.yml does
ENV PATH=/opt/hph/bin:$PATH \
    NODE_ENV=production \
    HPH_BIN=/opt/hph/bin/hph \
    HPH_ROOT=/app \
    HOME=/var/lib/hph \
    HPH_NO_DAEMON=1 \
    HPH_PORT=9877 \
    PORT=9877 \
    HOSTNAME=0.0.0.0 \
    HPH_HOST=0.0.0.0
RUN useradd --no-create-home --home-dir /var/lib/hph --uid 1000 hph && mkdir -p /app /var/lib/hph/.lazyquant/dth /var/lib/hph/.cache/equitysi-dh && install -d -m 0700 /var/lib/hph/.cache/equitysi-hph /var/lib/hph/.lazyquant/db \
    && chown -R hph:hph /app /var/lib/hph
WORKDIR /app
COPY --from=web --chown=hph:hph /app/web/.next/standalone ./web
COPY --from=web --chown=hph:hph /app/web/.next/static ./web/.next/static
USER hph
EXPOSE 9877
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/api/healthz'%os.environ.get('PORT','9877'),timeout=4)" || exit 1
CMD ["node", "--import", "/app/web/address.mjs", "web/server.js"]
