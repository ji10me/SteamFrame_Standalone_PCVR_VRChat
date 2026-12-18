#!/bin/bash
# Runs inside the Valve SDK image (sdk-x86_64-llvm), no network: kit, FrameSetup.exe and the Windows distribution.
#   /in/assets  dfr/ wine/ video/ fex/ (outputs of the component builds)    /in/BUILD.json  record of those builds
#   /in/openvr  openvr.h LICENSE (pinned)    /in/openssh.zip (pinned)       /repo  this repository, read-only
set -euo pipefail
export PATH=/opt/llvm-mingw/bin:$PATH PYTHONDONTWRITEBYTECODE=1
[ -n "${SOURCE_DATE_EPOCH:-}" ] || { echo 'SOURCE_DATE_EPOCH is not set' >&2; exit 1; }
exec python3 /repo/installer/build_windows.py --assets /in/assets --toolchain /opt/llvm-mingw/bin --openvr /in/openvr \
  --openssh /in/openssh.zip --build-record /in/BUILD.json --output /work/kit
