# Probe add-on: MCP server of the integration contract (PLT-49).
# Build context: the repository root (the image carries the kit from this repository).
FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

# CVE-2026-124851: the base digest (Debian 13.8) still carries libzstd1 1.5.7+dfsg-1.
# Upgrade exactly that package to the fixed version from the Debian security archive
# (apt signature checks on); this step goes once the base digest carries the fix.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends --only-upgrade libzstd1=1.5.7+dfsg-1+deb13u1 \
    && rm -rf /var/lib/apt/lists/*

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

LABEL de.fidonis.platform-kit="0.1.0"
LABEL org.opencontainers.image.licenses="MIT"
USER 65534:65534
VOLUME ["/data"]
EXPOSE 8000
# -P: no script directory on sys.path; the packages come from PYTHONPATH=/app (root-owned).
ENTRYPOINT ["python", "-P", "-m", "probe_mcp"]
CMD ["serve"]
