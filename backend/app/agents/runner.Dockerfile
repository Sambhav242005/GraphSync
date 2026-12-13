FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS python
FROM node:22-bookworm@sha256:452a97b71465cc1dfb61eddf8e5f3b6f156bab7de21f37d25d8a61eaccc24844 AS base
COPY --from=python /usr/local/ /usr/local/
RUN python3 -m pip install --disable-pip-version-check --no-cache-dir uv==0.9.26 && mkdir /work && chown node:node /work
ENV HOME=/home/node NEXT_TELEMETRY_DISABLED=1 CI=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy NPM_CONFIG_UPDATE_NOTIFIER=false
WORKDIR /work
FROM base AS browser
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN npx --yes playwright@1.65.1 install --with-deps --only-shell chromium && chmod -R a+rX /opt/browsers
