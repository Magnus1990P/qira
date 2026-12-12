# QIRA (Python 3 port + QEMU plugin tracer) on Debian 13 (default) or Ubuntu 26.04.
#
#   docker/build.sh                      # both images: qira:debian13, qira:ubuntu26.04
#   docker build -f docker/Dockerfile --build-arg BASE=ubuntu:26.04 -t qira:ubuntu26.04 .
#   docker run --rm -p 3002:3002 qira:debian13            # traces /opt/qira/examples/loop
#   docker run --rm -p 3002:3002 -v "$PWD:/work" qira:debian13 /work/<binary>
#
# Stages: qemu-build (upstream QEMU with TCG plugins + libqira.so), qiradb-build (the qiradb
# wheel in /dist, `--target qiradb-build`), app-build (the uv project in a venv, with that
# wheel), test (runs the test suite, incl. the qiradb conformance suite against the installed
# wheel, `--target test`), runtime (default).
# The legacy reference image (qira-legacy, Ubuntu 16.04) is built from commit 862c3aa,
# not from this file (UPGRADE.md, "Legacy reference").

ARG BASE=debian:13
# QEMU release the plugin is built against (docs/tracer-assessment.md: pin 11.1.x)
ARG QEMU_TAG=v11.1.3
# linux-user targets to build; the data-driven plugin tracer supports all of these (Task 12)
ARG QEMU_TARGETS=x86_64-linux-user,i386-linux-user,arm-linux-user,aarch64-linux-user,mips-linux-user,mipsel-linux-user,ppc-linux-user,riscv64-linux-user
# zip timestamps of the qiradb wheel; with the build path mapped away (qiradb/setup.py) the same
# sources, base image and compiler give a byte-identical wheel
ARG SOURCE_DATE_EPOCH=1767225600

# uv image: a literal tag, so Dependabot can bump it (.github/dependabot.yml)
FROM ghcr.io/astral-sh/uv:0.13 AS uv

# ---- upstream QEMU with plugins, and the QIRA plugin ---------------------------------
FROM ${BASE} AS qemu-build
ARG QEMU_TAG
ARG QEMU_TARGETS
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential ca-certificates git meson ninja-build pkg-config libglib2.0-dev \
      python3 python3-venv flex bison \
 && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${QEMU_TAG}" https://github.com/qemu/qemu.git /src/qemu
WORKDIR /src/qemu/build
RUN ../configure --prefix=/opt/qemu --target-list="${QEMU_TARGETS}" --enable-plugins \
      --disable-tools --disable-docs --disable-rust --disable-werror \
 && make -j"$(nproc)" \
 && make install
COPY tracers/qemu-plugin /src/qemu-plugin
RUN meson setup /src/qemu-plugin/build /src/qemu-plugin -Dqemu_plugin_include=/opt/qemu/include \
 && meson compile -C /src/qemu-plugin/build

# ---- the qiradb wheel (Stage 1C) in /dist ----------------------------------------------
FROM ${BASE} AS qiradb-build
ARG SOURCE_DATE_EPOCH
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential ca-certificates python3 python3-dev \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON=/usr/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
# only the qiradb project: it builds on its own, outside the qira workspace
COPY qiradb /src/qiradb
WORKDIR /src/qiradb
# the sdist first, then the wheel from the sdist (which checks that the sdist is complete)
RUN uv build --out-dir /dist \
 && sha256sum /dist/*

# ---- the Python package in /opt/qira/venv --------------------------------------------
FROM ${BASE} AS app-build
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential ca-certificates python3 python3-dev \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
# the distribution's Python, never a downloaded one; the venv is copied into runtime as is
ENV UV_PYTHON=/usr/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/qira/venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1
WORKDIR /src/qira
COPY . .
COPY --from=qiradb-build /dist/ /dist/
# everything but qiradb from the lock; qiradb is the wheel built above
RUN uv sync --frozen --no-dev --no-editable --no-install-package qiradb \
 && uv pip install --python /opt/qira/venv/bin/python --no-deps /dist/qiradb-*.whl

# ---- test suite: docker build --target test ------------------------------------------
FROM app-build AS test
COPY --from=qemu-build /opt/qemu/bin/ /opt/qira/tracers/qemu/
COPY --from=qemu-build /src/qemu-plugin/build/libqira.so /opt/qira/tracers/qemu-plugin/libqira.so
# the source-built qemu-<arch> and libqira.so link glib at runtime (same deps the runtime
# stage installs); without them the tracer tests fail to launch qemu
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libglib2.0-0t64 libstdc++6 \
 && rm -rf /var/lib/apt/lists/*
ENV QIRA_TRACER_DIR=/opt/qira/tracers PATH=/opt/qira/tracers/qemu:$PATH
# ui tests need Firefox and are not run in the image. --inexact keeps the qiradb wheel from
# app-build (a plain sync removes it), so qiradb/tests runs against the wheel itself.
RUN uv sync --frozen --no-editable --no-install-package qiradb --inexact \
 && uv run --no-sync pytest -m "not ui"

# ---- runtime ---------------------------------------------------------------------------
FROM ${BASE} AS runtime
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 libglib2.0-0t64 libstdc++6 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash qira
COPY --from=app-build /opt/qira/venv /opt/qira/venv
COPY --from=qemu-build /opt/qemu/bin/ /opt/qira/tracers/qemu/
COPY --from=qemu-build /src/qemu-plugin/build/libqira.so /opt/qira/tracers/qemu-plugin/libqira.so
COPY tests/fixtures/bin/ /opt/qira/examples/
ENV PATH=/opt/qira/venv/bin:/opt/qira/tracers/qemu:$PATH \
    QIRA_TRACER_DIR=/opt/qira/tracers
USER qira
WORKDIR /home/qira
# web UI, socat (--server) and fork ports
EXPOSE 3002 4000 4001
ENTRYPOINT ["qira"]
CMD ["/opt/qira/examples/loop"]
