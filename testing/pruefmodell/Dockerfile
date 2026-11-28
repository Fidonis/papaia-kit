# Kit test model (scripted chat completions) for test stacks only; never part of a product image.
FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# CVE-2026-124851: the base digest (Debian 13.8) still carries libzstd1 1.5.7+dfsg-1.
# Upgrade exactly that package to the fixed version from the Debian security archive
# (apt signature checks on); this step goes once the base digest carries the fix.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends --only-upgrade libzstd1=1.5.7+dfsg-1+deb13u1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /app/requirements.txt
COPY pruefmodell.py /app/pruefmodell.py
COPY scripts/ /app/scripts/

USER 65534:65534
# 8080: chat completions for the model gateway; 8081: control interface of the test suite.
EXPOSE 8080 8081
# 0.0.0.0 inside the container only; both ports stay on the internal test network.
ENTRYPOINT ["python", "-I", "/app/pruefmodell.py", "--host", "0.0.0.0", "--port", "8080", "--control-port", "8081"]
CMD ["--script", "/app/scripts/sample.yaml"]
