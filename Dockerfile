FROM python:3.12-slim-trixie AS base
ARG SECURITY_REFRESH=initial
WORKDIR /app
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
        libavif16 libjpeg62-turbo liblcms2-2 libtiff6 libwebpmux3 libwebpdemux2 \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY scripts/package_static.py /tmp/package_static.py
ARG UPDATE_DEPENDENCIES=0
# Optional preparation/ML tools never enter the public server image.
# GHSA-rr9w-vmjp-9cg9 has an upstream fix but no fixed PyPI release yet.
# Only the image's lock changes. A newer stable release uses its wheel again.
RUN set -eu; \
    if [ "$UPDATE_DEPENDENCIES" = 1 ]; then uv lock --upgrade; fi; \
    pillow=$(python -c 'import tomllib; print(next(p["version"] for p in tomllib.load(open("uv.lock", "rb"))["package"] if p["name"] == "pillow"))'); \
    if [ "$pillow" = 13.0.0 ]; then \
        apt-get update; \
        apt-get install -y --no-install-recommends build-essential pkg-config \
            libavif-dev libjpeg-dev liblcms2-dev libtiff-dev libwebp-dev zlib1g-dev; \
        uv add --no-sync "Pillow @ https://github.com/python-pillow/Pillow/archive/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08.tar.gz#sha256=df52016021bf423b62e56a09d5feb303d3ff429c320df4b2dbe7dff6bff25e05"; \
    fi; \
    uv sync --frozen --no-dev --no-editable
# The host may stage its private build context with umask 077.
RUN python /tmp/package_static.py /app/src/static /app/src/static-version \
    && chmod -R a+rX /app/src && chmod 644 /app/uv.lock

FROM base AS runtime
LABEL io.marinkino.security.managed="true"
ARG APP_UID=10001
ARG APP_GID=10001
RUN groupadd --gid "$APP_GID" marinkino \
    && useradd --uid "$APP_UID" --gid "$APP_GID" --no-create-home --shell /usr/sbin/nologin marinkino \
    && mkdir -p /app/data /app/cache /run/marinkino \
    && chown "$APP_UID:$APP_GID" /app/data /app/cache /run/marinkino \
    && chmod 755 /run/marinkino
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src
COPY --from=builder /app/uv.lock /app/runtime.lock
ENV PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin XDG_CACHE_HOME=/tmp/cache
USER ${APP_UID}:${APP_GID}
# Check the final image, where build-only libraries are absent.
RUN python - <<'PY'
from PIL import ImageCms, features
import pillow_heif

required = ("jpg", "zlib", "webp", "libtiff", "avif")
missing = [name for name in required if not features.check(name)]
if missing:
    raise SystemExit(f"Missing Pillow features: {missing}")
PY
HEALTHCHECK --interval=20s --timeout=5s --start-period=60s --retries=5 CMD ["python", "-m", "healthcheck"]
CMD ["python", "-m", "serve"]
