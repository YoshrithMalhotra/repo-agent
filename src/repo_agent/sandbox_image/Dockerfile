# Base image for running untrusted repository code and agent commands.
# Per-repo images can extend this (see README).
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git procps ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'

RUN pip install --no-cache-dir pytest

WORKDIR /workspace
