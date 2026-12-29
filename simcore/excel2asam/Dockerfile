# syntax=docker/dockerfile:1
ARG BASE_MIRROR=docker.io/library/
ARG BASE_IMAGE=ubuntu:22.04
ARG PYTHON_VERSION=3.14

FROM ${BASE_MIRROR}${BASE_IMAGE}
ARG PYTHON_VERSION

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /uvx /bin/

ENV DEBIAN_FRONTEND=noninteractive \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/excel2asam/.venv \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_DEFAULT_INDEX=https://mirrors.tencent.com/pypi/simple/

RUN apt-get update \
    && apt-get --no-install-recommends install -y \
        build-essential git wget curl cmake ninja-build p7zip-full \
        protobuf-compiler libprotobuf-dev libgoogle-glog-dev \
        libproj-dev libspatialite-dev libcurl4-openssl-dev \
        libsqlite3-dev libxml2-dev libboost-dev libeigen3-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work

COPY pyproject.toml uv.lock README.md ./
COPY excel2asam ./excel2asam

RUN uv sync --frozen --group dev --group build --python "${PYTHON_VERSION}"

ENV PATH="/opt/excel2asam/.venv/bin:${PATH}"

CMD ["bash"]
