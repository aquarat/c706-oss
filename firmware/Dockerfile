# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build image for c706-micropython-oss: the official ESP-IDF image, pinned by
# the digest of its multi-arch index (amd64 + arm64), with nothing installed on
# top. It builds the firmware, mpy-cross, the MicroPython unix port and the
# host C library. MicroPython itself is not baked in: `make -C firmware fetch`
# checks out the pinned commit into firmware/micropython/ (see firmware/Makefile).
#
# CI uses the same digest directly as the job container (no image build there),
# so anything added here must also work without it. Keep this file and the
# IDF_IMAGE line in tools/build.sh and the CI workflows in step.
#
# ESP-IDF v5.4.2, index digest from `skopeo inspect docker://docker.io/espressif/idf:v5.4.2`
# (2026-12-27). Changing it needs a decision record (docs/decisions/).
FROM docker.io/espressif/idf:v5.4.2@sha256:4317595a911886e04cbc6d731315d5fc2918e510b6733fc7d03381ab2d270082

# The container runs as the invoking user (podman --userns=keep-id), whose home
# directory does not exist in the image. The entrypoint writes git's
# safe.directory list to $HOME/.gitconfig, so HOME must be writable.
ENV HOME=/tmp \
    IDF_GIT_SAFE_DIR=* \
    IDF_CCACHE_ENABLE=1

LABEL org.opencontainers.image.title="c706-micropython-oss build" \
      org.opencontainers.image.licenses="GPL-3.0-or-later"
