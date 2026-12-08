# syntax=docker/dockerfile:1.7
FROM --platform=$BUILDPLATFORM alpine:3.22 AS ytdlp

ARG TARGETARCH
ARG YT_DLP_VERSION=2026.11.23
RUN case "${TARGETARCH}" in \
      amd64) yt_dlp_asset="yt-dlp_linux"; yt_dlp_sha="249ddb058234276bc449b9cd9492aad9f133bda5923c61a9e39983ae114ef17d" ;; \
      arm64) yt_dlp_asset="yt-dlp_linux_aarch64"; yt_dlp_sha="fb847a2e4a9ddc8cf5fcfb4bb7f42ba8969ecf72068def0278074f9d300bd13c" ;; \
      *) echo "Unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && wget --quiet \
      "https://github.com/yt-dlp/yt-dlp/releases/download/${YT_DLP_VERSION}/${yt_dlp_asset}" \
      --output-document /yt-dlp \
    && echo "${yt_dlp_sha}  /yt-dlp" | sha256sum -c \
    && chmod 0555 /yt-dlp

FROM denoland/deno:bin-2.9.5 AS deno

FROM --platform=$BUILDPLATFORM maven:3.9.11-eclipse-temurin-17 AS sources-plugin
WORKDIR /build
COPY sources-plugin/pom.xml ./
COPY sources-plugin/src ./src
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp verify

FROM ghcr.io/lavalink-devs/lavalink:4.2.2

USER root
COPY --from=ytdlp /yt-dlp /usr/local/bin/yt-dlp
COPY --from=deno /deno /usr/local/bin/deno
COPY --from=sources-plugin --chown=lavalink:lavalink /build/target/dizzybot-sources.jar /opt/Lavalink/plugins/
COPY --chown=lavalink:lavalink application.yml /opt/Lavalink/application.yml
COPY --chown=lavalink:lavalink entrypoint.sh /usr/local/bin/dizzybot-lavalink-entrypoint.sh
COPY --chown=lavalink:lavalink healthcheck.sh /usr/local/bin/dizzybot-lavalink-healthcheck.sh
RUN chmod 0555 /usr/local/bin/dizzybot-lavalink-entrypoint.sh \
    /usr/local/bin/dizzybot-lavalink-healthcheck.sh

USER lavalink
WORKDIR /opt/Lavalink
EXPOSE 2333
HEALTHCHECK --interval=20s --timeout=5s --start-period=60s --retries=5 \
  CMD ["/usr/local/bin/dizzybot-lavalink-healthcheck.sh"]
ENTRYPOINT ["/usr/local/bin/dizzybot-lavalink-entrypoint.sh"]
