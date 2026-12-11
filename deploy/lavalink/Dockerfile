# syntax=docker/dockerfile:1.7
FROM --platform=$BUILDPLATFORM alpine:3.22 AS ytdlp

ARG TARGETARCH
ARG YT_DLP_VERSION=2026.12.06
RUN case "${TARGETARCH}" in \
      amd64) yt_dlp_asset="yt-dlp_linux"; yt_dlp_sha="babeaad74de6d6457ea026b3934fff8de57e0d65a353d93895957af07c427046" ;; \
      arm64) yt_dlp_asset="yt-dlp_linux_aarch64"; yt_dlp_sha="08f4e51c5b8ed97db1a9ee4b0a30d4865472223f8ebb8684dc343f726e2cac31" ;; \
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
