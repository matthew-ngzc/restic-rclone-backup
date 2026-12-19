FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates python3 rclone restic tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 1000 -g 1000 -m 0700 /state

WORKDIR /app
COPY runner.py schedule.py healthchecks.py ./
ENV RESTIC_CACHE_DIR=/state/cache
USER 1000:1000
ENTRYPOINT ["python3", "/app/runner.py"]
CMD ["serve"]
