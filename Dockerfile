# Pinned by digest-free tag plus an explicit version so a rebuild is reproducible enough to
# debug, without pretending to byte-identical determinism we do not have.
FROM python:3.12-slim-bookworm

# poppler-utils provides pdftoppm, the free page renderer. No paid OCR anywhere in the image.
RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependency layer first so source edits do not invalidate the install.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e ".[ocr]"

COPY configs ./configs
COPY scripts ./scripts

# Run as a non-root user: this container processes client documents.
RUN useradd --create-home --uid 10001 ledger \
 && mkdir -p /data /app/.ledger_cache \
 && chown -R ledger:ledger /app /data
USER ledger

# Local-only by default. Nothing leaves the container unless the operator wires it out.
VOLUME ["/data"]
WORKDIR /data

ENTRYPOINT ["ledger"]
CMD ["--help"]
