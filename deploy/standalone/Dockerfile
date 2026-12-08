# syntax=docker/dockerfile:1.7
FROM python:3.13-slim-bookworm AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv
WORKDIR /build
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv export --locked --no-dev --no-emit-project --output-file requirements.txt \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt \
    && python -m pip wheel --no-cache-dir --wheel-dir /wheels --no-deps .

FROM ghcr.io/lavalink-devs/lavalink:4.2.2 AS lavalink

FROM --platform=$BUILDPLATFORM maven:3.9.11-eclipse-temurin-17 AS sources-plugin
WORKDIR /build
COPY deploy/lavalink/sources-plugin/pom.xml ./
COPY deploy/lavalink/sources-plugin/src ./src
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp verify

FROM python:3.13-slim-bookworm

ARG VERSION=dev
LABEL org.opencontainers.image.title="DizzyBot Standalone" \
      org.opencontainers.image.description="DizzyBot and Lavalink in one self-hosted container" \
      org.opencontainers.image.licenses="GPL-3.0-only" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.source="https://github.com/john-9474/dizzybot"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DIZZYBOT_CONFIG=/etc/dizzybot/config.yml \
    DIZZYBOT__LAVALINK__URI=http://127.0.0.1:2333 \
    LAVALINK_SERVER_ADDRESS=127.0.0.1 \
    _JAVA_OPTIONS="-Xms128m -Xmx1g"

RUN apt-get update \
    && apt-get install --yes --no-install-recommends openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 dizzybot \
    && useradd --uid 10001 --gid dizzybot --system --create-home dizzybot \
    && mkdir -p /app /data /etc/dizzybot /opt/Lavalink/plugins \
    && chown -R dizzybot:dizzybot /app /data /etc/dizzybot /opt/Lavalink

COPY --from=build /wheels /wheels
RUN python -m pip install --no-cache-dir /wheels/* && rm -rf /wheels
COPY --from=lavalink --chown=dizzybot:dizzybot /opt/Lavalink/Lavalink.jar /opt/Lavalink/
COPY --from=sources-plugin --chown=dizzybot:dizzybot /build/target/dizzybot-sources.jar /opt/Lavalink/plugins/
COPY --chown=dizzybot:dizzybot deploy/lavalink/application.yml /opt/Lavalink/application.yml
COPY --chown=dizzybot:dizzybot config.example.yml /etc/dizzybot/config.yml
COPY --chown=root:root deploy/standalone/entrypoint.py /usr/local/bin/dizzybot-standalone
RUN chmod 0555 /usr/local/bin/dizzybot-standalone

WORKDIR /app
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/ready', timeout=3)"]
ENTRYPOINT ["/usr/local/bin/dizzybot-standalone"]
