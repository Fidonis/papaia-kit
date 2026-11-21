# Kit test model (scripted chat completions) for test stacks only; never part of a product image.
FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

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
