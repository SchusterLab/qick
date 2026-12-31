"""What the configurator knows about the hardware: the ZCU216 with the QICK-box RF board v2.

Sources: the stock design qick_tprocv2_216_rfbv2_standard (bd_2023-1.tcl: converter tiles,
clock distribution, RF-board control IPs; ios.xdc: pins), qick_lib/qick/rfboard.py (which
converter feeds which daughter-card slot), slab/notes/clock-plan.md (integer clock plan),
XCZU49DR-2 data sheet DS926 (limits quoted there).
"""

REFCLK_MHZ = 245.76          # LMK04828 on the CLK104, into DAC tile 2 (230) and ADC tile 2 (226)

# [clocks] tile_sync (slab/notes/qick2-phase.md section 5.1): what the LMK04828 sends to the fabric, and where
PL_CLK_MHZ = 122.88
SYSREF_MHZ = 7.68
SYNC_PINS = dict(pl_clk_p="E10", pl_sysref_p="E11")      # LVDS_25; the n pins follow
# target latency of the converters' sync by N: {N: dict(dac=.., adc=..)}, from the first board runs (the largest latency
# seen plus a margin). Absent: -1, not measured yet: the driver then takes the largest latency it finds, at each sync.
SYNC_TARGETS = {}

# device: xczu49dr-ffvf1760-2-e (report_utilization "Available")
DEVICE = dict(part="xczu49dr-ffvf1760-2-e", board_part="xilinx.com:zcu216:part0:2.0",
              lut=425280, ff=850560, bram36=1080, uram=80, dsp=4272)

DAC_TILES = (0, 1, 2, 3)     # 228..231
ADC_TILES = (0, 1, 2, 3)     # 224..227
BLOCKS = (0, 1, 2, 3)
DAC_CLOCK_TILE = 2           # the DAC reference enters here and is distributed
ADC_CLOCK_TILE = 2

# Clock-region layout of the xczu49dr (measured with get_sites / get_clock_regions on a routed
# build, 2026-12-03): columns X0..X5, rows Y0..Y7. UltraRAM only in column X0, rows 3..7 (16 each);
# X0Y0..X0Y2 hold no fabric; DSP in every other region (48..120 each); 24 RAMB36 per region (not
# X0Y0..2). RF-ADC tile t in X5Y<t>, RF-DAC tile t in X5Y<4 + t>. Fabric columns for tone pairs:
# X0..X3; the column pair next to the converters: X4..X5.
CR_ROWS = 8
URAM_ROWS = (3, 4, 5, 6, 7)
PAIR_COLS = (0, 3)
SIDE_COLS = (4, 5)

# PMOD pins of the ZCU216 (LVCMOS18), by the stock images' names (qick_tprocv2_216_standard/ios.xdc): there tProc trigger k
# is PMOD0_<k>, and also in the lab image (the ports PMOD_LED*, slab_tprocv2_216/hdl/pmod_trig.v), so a trigger cable stays
# where it is. PMOD1_0 is the external start input of the stock eval-board image: an output here.
PMOD_PINS = {f"PMOD{h}_{k}": pin for h, pins in (("0", "G15 G16 H14 H15 G13 H13 J13 J14"), ("1", "L17 M17 M14 N14 M15 N15 M16 N16"))
             for k, pin in enumerate(pins.split())}
PMOD_IOSTANDARD = "LVCMOS18"


def adc_row(tile):
    return tile


def dac_row(tile):
    return 4 + tile


# Converter limits used by the checks (DS926 / PG269, as quoted in slab/notes/clock-plan.md)
DAC_FS_MAX_BYPASS = 9850.0   # MS/s, datapath modes 2-4
ADC_FS_MAX = 2500.0
PL_MAX_MHZ = 625.0

# RF board v2: DAC tile t feeds DAC slot t (ports 4t..4t+3, one per block);
# ADC tiles 1 and 2 feed ADC slots 0..3: slot = 2 (tile - 1) + block // 2, card channel block % 2.
ENV_SIZES = (32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384)


def env_memory(words):
    """Where a generator's envelope (words of 16 samples, 512 bits) goes: LUT RAM up to 64
    words, block RAM up to 512 (8 RAMB36 at 512 x 72 each), UltraRAM above (8 URAM288 per
    4096 words: the 512-bit width needs 8 whatever the depth)."""
    return "lutram" if words <= 64 else "block" if words <= 512 else "ultra"


def env_cost(words):
    """(LUT, RAMB36, URAM) of a generator's envelope memory of `words` words (estimate for
    LUT RAM and block RAM; UltraRAM measured)."""
    m = env_memory(words)
    if m == "lutram":        # RAM32M16 (32 x 14 per 8 LUTs) or RAM64M8 (64 x 7 per 8 LUTs)
        return ((512 + 13) // 14 * 8, 0, 0) if words <= 32 else ((512 + 6) // 7 * 8, 0, 0)
    if m == "block":         # RAMB36 as 512 x 72 (simple dual port): 8 across 512 bits
        return (0, 8, 0)
    return (0, 0, 8 * max(1, words // 4096))


def band_limited(tn):
    """A band-limited multi-tone block (configuration tone: kind multi, band limited; plan or
    description tone: multi.band limited)."""
    m = tn.get("multi")
    if isinstance(m, dict):
        return m.get("band") == "limited"
    return tn.get("kind") == "multi" and tn.get("band", "full") == "limited"


def tone_env_memory(tn, words=None):
    """env_memory for a tone: a band-limited block keeps only lanes 5 and 13 of each word (two
    32-bit block RAMs of `words` entries, q2_mtbl_top em5 / em13), whatever the depth."""
    words = words if words is not None else tn.get("envelope_words", tn.get("env_words"))
    return "block" if band_limited(tn) else env_memory(words)


def tone_env_cost(tn, words=None):
    """env_cost for a tone; a band-limited block: two RAMB36 columns of words x 32 bits
    (RAMB36 as 1024 x 36 or 4096 x 9: ceil(words / 1024) each), nothing else."""
    words = words if words is not None else tn.get("envelope_words", tn.get("env_words"))
    if band_limited(tn):
        return (0, 2 * max(1, -(-words // 1024)), 0)
    return env_cost(words)


def rawcap_uram(words):
    """UltraRAM of a q2_rawcap of `words` words of 128 bit: two URAM288 (4096 x 72) across, one
    pair per 4096 words."""
    return 2 * max(1, words // 4096)


def avg_uram(aw, mem="ultra"):
    """UltraRAM of a q2_avg table of 2^aw entries of 144 bit (two URAM288 across, one pair per
    4096 entries); 0 in block RAM."""
    return 2 * max(1, (1 << aw) // 4096) if mem == "ultra" else 0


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
