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
# ocr = local anchoring substrate for scans; api = the FastAPI service the VPC product runs.
# Both are needed in a deployable image: the CLI, the Shadow Audit, and the HTTP service.
RUN pip install --no-cache-dir -e ".[ocr,api]"

COPY configs ./configs
COPY scripts ./scripts

# Run as a non-root user: this container processes client documents.
RUN useradd --create-home --uid 10001 ledger \
 && mkdir -p /data /app/.ledger_cache \
 && chown -R ledger:ledger /app /data
USER ledger

# Shipped schemas live at /app/configs, and WORKDIR is /data so a bind-mounted document
# directory is the natural relative root. That means the README's `--schema configs/...`
# does NOT resolve inside the container -- verified by running it. Point at the absolute
# path, or mount your own configs over /data:
#
#   docker run --rm -v "$PWD:/data" ledger:latest \
#       extract invoice.pdf --schema /app/configs/invoice.json
#
ENV LEDGER_CONFIG_DIR=/app/configs
ENV LEDGER_SCHEMAS=/app/configs

# Data posture, stated accurately (the earlier "nothing leaves the container" was false):
# OCR, page rendering and deterministic anchoring are local, but EXTRACTION sends the document
# to a model. The default `claude_cli` backend ships it to Anthropic via the CLI; a production
# deployment sets LEDGER_BACKEND=anthropic_sdk on the client's own key (or Bedrock/Vertex in
# the client's cloud) so document bytes stay inside their trust boundary. Only page hashes are
# logged; the HTTP service does not persist extracted values unless LEDGER_PERSIST_TRANSCRIPTS
# is set. A genuinely offline (no-model) deployment is not possible with this architecture.
VOLUME ["/data"]
WORKDIR /data

ENTRYPOINT ["ledger"]
CMD ["--help"]
