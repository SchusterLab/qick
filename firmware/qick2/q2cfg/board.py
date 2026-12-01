"""What the configurator knows about the hardware: the ZCU216 with the QICK-box RF board v2.

Sources: the stock design qick_tprocv2_216_rfbv2_standard (bd_2023-1.tcl: converter tiles,
clock distribution, RF-board control IPs; ios.xdc: pins), qick_lib/qick/rfboard.py (which
converter feeds which daughter-card slot), slab/notes/clock-plan.md (integer clock plan),
XCZU49DR-2 data sheet DS926 (limits quoted there).
"""

REFCLK_MHZ = 245.76          # LMK04828 on the CLK104, into DAC tile 2 (230) and ADC tile 2 (226)

# device: xczu49dr-ffvf1760-2-e (report_utilization "Available")
DEVICE = dict(part="xczu49dr-ffvf1760-2-e", board_part="xilinx.com:zcu216:part0:2.0",
              lut=425280, ff=850560, bram36=1080, uram=80, dsp=4272)

DAC_TILES = (0, 1, 2, 3)     # 228..231
ADC_TILES = (0, 1, 2, 3)     # 224..227
BLOCKS = (0, 1, 2, 3)
DAC_CLOCK_TILE = 2           # the DAC reference enters here and is distributed
ADC_CLOCK_TILE = 2

# Converter limits used by the checks (DS926 / PG269, as quoted in slab/notes/clock-plan.md)
DAC_FS_MAX_BYPASS = 9850.0   # MS/s, datapath modes 2-4
ADC_FS_MAX = 2500.0
PL_MAX_MHZ = 625.0

# RF board v2: DAC tile t feeds DAC slot t (ports 4t..4t+3, one per block);
# ADC tiles 1 and 2 feed ADC slots 0..3: slot = 2 (tile - 1) + block // 2, card channel block % 2.
def dac_slot(tile, block):
    return tile, block


def adc_slot(tile, block):
    if tile not in (1, 2):
        return None, None
    return 2 * (tile - 1) + block // 2, block % 2


CARD_KINDS_DAC = ("rf_out", "dc_out", "balun_out", "none")
CARD_KINDS_ADC = ("rf_in", "dc_in", "balun_in", "none")


def clock_plan(plan, N):
    """Clocks of the integer plan (clock-plan.md, family H3/2'): B = 245.76 N / 32 MHz."""
    if plan != "integer":
        raise ValueError(plan)
    B = REFCLK_MHZ * N / 32
    return dict(plan=plan, N=N, B_MHz=B, dac_fs_MSps=32 * B, adc_fs_MSps=8 * B,
                G_MHz=2 * B, R_MHz=B, dac_samples_per_G=16, adc_samples_per_R=8,
                dac_pll=dict(N=N, M=1, vco_MHz=REFCLK_MHZ * N), adc_pll=dict(N=N, M=4, vco_MHz=REFCLK_MHZ * N))
