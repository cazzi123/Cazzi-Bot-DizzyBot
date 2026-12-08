# syntax=docker/dockerfile:1.7
FROM --platform=$BUILDPLATFORM maven:3.9.11-eclipse-temurin-17 AS sources-plugin
WORKDIR /build
COPY sources-plugin/pom.xml ./
COPY sources-plugin/src ./src
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp verify

FROM ghcr.io/lavalink-devs/lavalink:4.2.2

USER root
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
