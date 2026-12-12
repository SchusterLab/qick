# Installing a lab release on a board and a PC

For release `0.2.450.2` with its default image `standard-r31`. Other releases
work the same way: the release notes (`qick_lib/qick/LAB_RELEASE.md`, or
`qick.lab_release.notes()`) say which image goes with which release, and
`qick.lab_release.default_firmware()` gives that image's name and sha256s.

The library on the board and on the PC must be the same release. Install each
release into its own virtual environment, so that going back is a matter of
using the previous environment.

## Library

On a PC:

    python3 -m venv ~/venvs/qick-slab-0.2.450.2
    ~/venvs/qick-slab-0.2.450.2/bin/pip install "git+https://github.com/SchusterLab/qick@slab-0.2.450.2"
    ~/venvs/qick-slab-0.2.450.2/bin/python -c "import qick; print(qick.__version__)"   # 0.2.450.2

On the board (PYNQ image): the library needs `pynq` and `xrfdc` from the PYNQ
environment, so the new environment sees that one's packages through a `.pth`
file, and its own copy of `qick` comes first:

    sudo -i
    source /etc/profile.d/pynq_venv.sh            # the PYNQ environment (has pynq, xrfdc)
    PYNQ_SITE=$(python3 -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
    python3 -m venv /opt/qick-venvs/slab-0.2.450.2
    NEW_SITE=$(/opt/qick-venvs/slab-0.2.450.2/bin/python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
    echo "$PYNQ_SITE" > "$NEW_SITE/pynq_venv.pth"
    /opt/qick-venvs/slab-0.2.450.2/bin/pip install "git+https://github.com/SchusterLab/qick@slab-0.2.450.2"
    /opt/qick-venvs/slab-0.2.450.2/bin/python -c "import qick, pynq; print(qick.__version__, qick.__file__)"

The last line must print `0.2.450.2` and a path inside
`/opt/qick-venvs/slab-0.2.450.2`. Start the board server (Pyro) and notebooks
with that environment's `python`. The PYNQ environment's path differs between
PYNQ versions, which is why it is read from `pynq_venv.sh` rather than written out.

Reported from the first lab installs (2026-12-12):
- On a PYNQ 3.8 board image, the check line and anything else that constructs
  the board fails with `KeyError: 'BOARD'` from `xrfclk` unless `/etc/profile`
  has been sourced: `sudo -i` does not source it for a command run without a
  login shell. Run `source /etc/profile` first (or start the server from a
  login shell).
- On a PC without git, pip accepts the tag's archive instead:
  `pip install "qick @ https://github.com/SchusterLab/qick/archive/refs/tags/slab-0.2.450.2.zip"`
  (the same form works as a labdev `--extra-requirement`).

## Firmware

Copy both files of the image to the board, side by side and with the same base
name (pynq reads the `.hwh` next to the `.bit`):

| File | sha256 |
|---|---|
| `slab_tprocv2_216rfb_standard.bit` | `d24e985c75fe62aded899bcad5809e77779da1997e40fb6a488767183b5fd11f` |
| `slab_tprocv2_216rfb_standard.hwh` | `632cf2697594310c5776e026b4efe954e67d9486ee230722b02751de1e308073` |

They are the build `slab_tprocv2_216rfb_2026-11-29_standard-r31` (firmware
UID `0x22DB0931`). The files are not in git; they are kept with the lab's
firmware builds, in `build/slab_tprocv2_216rfb_2026-11-29_standard-r31/` of
the lab checkout. Check them on the board before loading:

    sha256sum slab_tprocv2_216rfb_standard.bit slab_tprocv2_216rfb_standard.hwh
    python -c "import qick.lab_release as lr; print(lr.identify('slab_tprocv2_216rfb_standard.bit')['name'])"

Load the image by giving it to the board class; the same image serves QICK
boxes and bare ZCU216 boards:

    from qick.rfboard import RFQickSoc216V1      # QICK box (RF board v2)
    soc = RFQickSoc216V1(bitfile='/path/to/slab_tprocv2_216rfb_standard.bit')
    print(soc.rfb_gate_status)                   # 0xf: RF board seen, outputs enabled

    from qick import QickSoc                     # bare ZCU216
    soc = QickSoc(bitfile='/path/to/slab_tprocv2_216rfb_standard.bit')

With the board server, pass the same `bitfile` to the server's start-up.
On this image the RF-board connector pins stay high-impedance until the
library opens the gate (`RFQickSoc216V1` does it before configuring the
cards) and only when an RF board is detected. An older library on this image
cannot reach the RF board.

To confirm the loaded image: `hex(soc.fw_uid_gpio.read(0))` gives `0x22db0931`.

## Going back

Library: use the previous environment again (start the server and notebooks
with its `python`), or install the previous tag into a fresh one:
`pip install "git+https://github.com/SchusterLab/qick@slab-0.2.450.1"`.
Do it on the board and on the PC together.

Image: load the bitstream the board ran before, with its own `.hwh` (for
example the stock `qick_216_rfbv2.bit` on a QICK box). Library 0.2.450.2 also
works with the stock images and the earlier lab images, since every r31
feature switches on only when the loaded firmware has it, so the image can be
rolled back without changing the library. Library 0.2.450.1 cannot drive the
RF board on the r31 image, so roll the image back before (or with) the
library.

Nothing is written to the board's flash or SD card by loading an image; the
image the board boots with is unchanged unless you change it yourself.
