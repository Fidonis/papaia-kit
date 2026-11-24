# Probe add-on: MCP server of the integration contract (PLT-49).
# Build context: the repository root (the image carries the kit from this repository).
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY probe-addon/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /app/requirements.txt \
    && mkdir -p /data && chown 65534:65534 /data && chmod 0700 /data

# The kit package with its data directories where an installed wheel keeps them.
COPY py/papaia_kit /app/papaia_kit
COPY schemas /app/papaia_kit/_data/schemas
COPY contract /app/papaia_kit/_data/contract
COPY policy /app/papaia_kit/_data/policy
COPY testing/vectors /app/papaia_kit/_data/vectors
COPY probe-addon/probe_mcp /app/probe_mcp
COPY probe-addon/papaia-app.yaml /app/papaia-app.yaml

LABEL de.fidonis.platform-kit="0.1.2"
LABEL org.opencontainers.image.licenses="MIT"
USER 65534:65534
VOLUME ["/data"]
EXPOSE 8000
# -P: no script directory on sys.path; the packages come from PYTHONPATH=/app (root-owned).
ENTRYPOINT ["python", "-P", "-m", "probe_mcp"]
CMD ["serve"]
