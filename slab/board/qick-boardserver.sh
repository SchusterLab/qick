#!/bin/bash
# Start the QICK board server with a board's full environment. The arguments go to
# python -m qick.boardserver. See slab/notes/board-server-install.md, section 4.
#
# /etc/environment and /etc/profile.d/*.sh set XILINX_XRT and BOARD and put the PYNQ
# Python first in PATH. Without XILINX_XRT every image load fails with "No Devices Found".
args=("$@")
set --                          # the sourced files must not see our arguments
set -a                          # /etc/environment has plain NAME=value lines: export them
[ -r /etc/environment ] && . /etc/environment
set +a
for f in /etc/profile.d/*.sh; do
    [ -r "$f" ] && . "$f"
done
exec "${QICK_PYTHON:-python3}" -m qick.boardserver "${args[@]}"
