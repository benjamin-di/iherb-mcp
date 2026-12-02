# syntax=docker/dockerfile:1.7
# iherb-mcp-login: hosted sign-in browser service (src/iherb_login) built on mcp-login-base.
# Shows iHerb in a locked-down Google Chrome window over noVNC; never automates user input.
FROM ghcr.io/benjamin-di/mcp-login-base:sha-5b4f09e8a9cb@sha256:a4c0dfd0ba95a35c3f6676e90460fe8c609bfa89ab543b833829ef6acd2f0060

USER 0

ENV IHERB_LOGIN_NOVNC=/opt/novnc

COPY requirements-login.lock /tmp/requirements-login.lock
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_CACHE_DIR=/root/.cache/uv uv pip install --system --compile-bytecode --require-hashes -r /tmp/requirements-login.lock \
 && python -m signin_window.browser install-policy \
 && rm -f /tmp/requirements-login.lock

WORKDIR /app
COPY pyproject.toml README.md LICENSE hatch_build.py ./
COPY src ./src
COPY scripts/embed-build-identity.py scripts/
ARG VERSION=0.1.0
ARG VCS_REF=0000000000000000000000000000000000000000
RUN python scripts/embed-build-identity.py "$VERSION" "$VCS_REF"
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_CACHE_DIR=/root/.cache/uv uv pip install --system --compile-bytecode --no-deps . && rm -rf /app/src

RUN python -c "from pathlib import Path; import patchright; p = Path(patchright.__file__).parent / 'driver' / 'node'; p.unlink(missing_ok=True); p.symlink_to('/usr/local/bin/browser-node')" \
 && python -m patchright --version

ARG BUILD_DATE=unknown
ARG SOURCE_URL=https://github.com/benjamin-di/iherb-mcp
LABEL org.opencontainers.image.title="iherb-mcp-login" \
      org.opencontainers.image.description="Hosted signin-window browser service for iherb-mcp" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}"

EXPOSE 8080
USER 1000:1000
ENTRYPOINT ["dumb-init", "--"]
CMD ["python", "-m", "iherb_login"]
