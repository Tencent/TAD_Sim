ARG PYTHON_VERSION=3.14

FROM ubuntu:22.04
ARG PYTHON_VERSION

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /uvx /bin/

ENV DEBIAN_FRONTEND=noninteractive \
    UV_LINK_MODE=copy \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    UV_PYTHON_PREFERENCE=only-managed

RUN apt-get update \
    && apt-get --no-install-recommends install -y \
        build-essential git curl cmake ninja-build p7zip-full \
        protobuf-compiler libprotobuf-dev libgoogle-glog-dev \
        libproj-dev libspatialite-dev libcurl4-openssl-dev \
        libsqlite3-dev libboost-dev libeigen3-dev \
        openjdk-11-jre-headless ca-certificates wget \
    && wget -q https://repo.maven.apache.org/maven2/io/qameta/allure/allure-commandline/2.24.0/allure-commandline-2.24.0.tgz \
    && tar -zxf allure-commandline-2.24.0.tgz -C /opt \
    && rm allure-commandline-2.24.0.tgz \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN uv python install "${PYTHON_VERSION}"

ENV PATH="/opt/allure-2.24.0/bin:${PATH}"

WORKDIR /work
CMD ["bash"]
