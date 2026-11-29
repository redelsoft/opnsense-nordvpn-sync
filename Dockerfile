FROM python:3.12-slim

LABEL org.opencontainers.image.title="opnsense-nordvpn-sync" \
      org.opencontainers.image.description="Sync OPNsense OpenVPN client remotes with NordVPN recommended servers"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Europe/Amsterdam

# tzdata so TZ / UPDATE_TIME are interpreted in local time; ca-certificates for HTTPS
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Unprivileged user; uid/gid can be overridden with `user:` in docker-compose
RUN groupadd -g 1000 app && useradd -u 1000 -g app -M -s /usr/sbin/nologin app \
 && mkdir -p /logs && chown app:app /logs

WORKDIR /app
COPY app/ /app/

USER app
VOLUME ["/logs"]

ENTRYPOINT ["python", "/app/main.py"]
