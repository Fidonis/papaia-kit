# Kit test issuer (OIDC) for CI test stacks only; never part of a product image.
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r /app/requirements.txt
COPY issuer.py /app/issuer.py

USER 65534:65534
EXPOSE 8080
# 0.0.0.0 inside the container only; publish the port on 127.0.0.1 of the host.
# The issuer refuses to start without --public-url here: pass it with `docker run`.
ENTRYPOINT ["python", "-I", "/app/issuer.py", "--host", "0.0.0.0", "--port", "8080"]
