# Fatin application image. Build offline with a vendor/ wheel folder:  docker build --build-arg OFFLINE=1 -t fatin .
FROM python:3.13-slim

ARG OFFLINE=0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    FATIN_HOST=0.0.0.0 FATIN_PORT=8000 FATIN_DATA_DIR=/data

WORKDIR /app
# every package (and every transitive dependency) is pinned and hash-checked: requirements.lock
COPY requirements.lock ./
COPY vendor* /tmp/vendor/
RUN if [ "$OFFLINE" = "1" ]; then pip install --require-hashes --no-deps --no-index --find-links /tmp/vendor -r requirements.lock; \
    else pip install --require-hashes --no-deps -r requirements.lock; fi && rm -rf /tmp/vendor

COPY fatin ./fatin
COPY kb ./kb
COPY migrations ./migrations
COPY alembic.ini ./
COPY web ./web
COPY eval ./eval
# the cleaned knowledge base and the raw questions travel with the image; the entrypoint seeds an empty volume
COPY data/build/kb.jsonl data/build/systems.json data/build/report.json data/build/review.csv ./seed/build/
COPY data/raw ./seed/raw
COPY deploy/entrypoint.sh /entrypoint.sh

RUN useradd --system --uid 10001 --home /data fatin && mkdir -p /data && chown -R fatin /data && chmod +x /entrypoint.sh
USER fatin
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["/entrypoint.sh"]
CMD ["serve"]
