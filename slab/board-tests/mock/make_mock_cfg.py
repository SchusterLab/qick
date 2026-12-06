"""Make the offline configurations mock/soccfg_<image>.json used by --dry-run and the offline tests.

    python3 make_mock_cfg.py REF_SOCCFG

REF_SOCCFG is a real ZCU216 tProc v2 standard-design configuration; the one used is the board server's
fake configuration on branch lab/board-server (`git show lab/board-server:qick_lib/qick/boardserver/fake_soccfg.json`,
library 0.2.367). The image-specific values (generator types and memory sizes, readout buffers, tProc
revision and lab parameters, clocks of the integer plan) come from each image's .hwh and NOTEBOOK; the
offline test test_mock_matches_image checks them against the .hwh when the images are available.
Replace these files with the configurations t00_identify.py dumps on the board.
"""
import copy
import json
import os
import sys

ref = json.load(open(sys.argv[1]))
OUT = os.path.dirname(os.path.abspath(__file__)) + os.sep

def build(alias, name, intclk=False, sgb=False, zc=False):
    c = copy.deepcopy(ref)
    c['sw_version'] = '0.2.450.1'
    c['fw_timestamp'] = 'mock'
    c['rf']['dac_power'] = '20mA'   # hwh: C_DAC_Output_Current 0
    c['mock'] = ("Offline stand-in for image %s, for the dry runs and tests in slab/board-tests. "
                 "Built from a real ZCU216 tProc v2 standard config (library 0.2.367) with the image's "
                 "parameters from its .hwh (generators 0-3, readouts 0-2, tProc revision 31 flags). "
                 "Not the board's own config: replace with the soccfg dumped by t00_identify.py." % name)
    g0 = c['gens'][0]
    gens = []
    gentypes = ['axis_sg_b_v1' if sgb else 'axis_signal_gen_v6'] + ['axis_signal_gen_v6'] * 3
    Ns = [12, 10, 11, 10] if sgb else [12, 12, 12, 12]
    for i in range(4):
        g = copy.deepcopy(g0)
        g['type'] = gentypes[i]
        g['fullpath'] = ('axis_sg_b_v1_0' if (sgb and i == 0) else 'axis_signal_gen_v6_%d' % i)
        g['maxlen'] = 2**Ns[i] * 16
        g['dac'] = '0%d' % i
        g['tproc_ch'] = i
        if gentypes[i] == 'axis_sg_b_v1':
            g['revision'] = 1
            g['compat_half'] = True
            g['time_zero'] = True
            g['latency_vs_v6'] = 2
        if zc:
            g['zc'] = {'block': 'dac_zc_0', 'ch': i}     # make_bd.py --zc: stage channel i in front of DAC 0i
        gens.append(g)
    c['gens'] = gens
    r0 = c['readouts'][0]
    ros = []
    for i, (adc, nbuf, port) in enumerate([('20', 14, 10), ('22', 14, 11), ('10', 10, 12)]):
        r = copy.deepcopy(r0)
        r.update(adc=adc, avg_maxlen=2**13, buf_maxlen=2**nbuf, has_weights=True, wgt_maxlen=2**13,
                 trigger_port=port, tproc_ch=i, avgbuf_type='axis_weighted_buffer', avgbuf_version='1.2',
                 avgbuf_revision=4, avgbuf_fullpath='axis_weighted_buffer_%d' % i,
                 ro_fullpath='axis_dyn_readout_v1_%d' % i)
        ros.append(r)
    c['readouts'] = ros
    c['rf']['adcs']['10'] = dict(c['rf']['adcs']['20'], index=[1, 0])
    c['rf']['tiles']['adc']['1'] = dict(copy.deepcopy(c['rf']['tiles']['adc']['2']), blocks=['10'])
    t = c['tprocs'][0]
    t.update(revision=31, pmem_size=2**13, dmem_size=2**14, wmem_size=2**10, out_trig_qty=19,
             queue_flags=True, fifo_guard=8, late_flags=True, time_sync_period=28,
             f_core=215.04, f_time=430.08)
    t['clk_srcs']['core clock']['f_clk'] = 215.04
    t['output_pins'] = [['trig', i, 0, 'PMOD0_%d_LS' % i] for i in range(8)]
    if intclk:
        # integer plan N=39: B=299.52; DAC tile 0 9584.64, tiles 1-3 4792.32 (x4), ADC 2396.16,
        # readout fabric 299.52, tProc time 449.28, core 149.76, TIME_SYNC_PERIOD 3
        for k, d in c['rf']['dacs'].items():
            if not k.startswith('0'):
                d.update(fs=4792.32, fs_mult=39, fs_div=2, f_fabric=299.52)
        for k, d in c['rf']['adcs'].items():
            d.update(fs=2396.16, fs_mult=39, fs_div=4, f_fabric=299.52)
        for r in ros:
            r.update(fs=2396.16, fs_mult=39, fs_div=4, f_fabric=299.52, f_dds=2396.16, f_output=299.52)
        t.update(f_time=449.28, f_core=149.76, time_sync_period=3)
        t['clk_srcs']['timing clock']['f_clk'] = 449.28
        t['clk_srcs']['core clock']['f_clk'] = 149.76
    for tt in ('dac', 'adc'):
        for k, d in c['rf']['tiles'][tt].items():
            pass
    for k in ('mr_buf', 'ddr4_buf'):
        c[k]['readouts'] = ['axis_weighted_buffer_0']
    c['image'] = name
    json.dump(c, open(OUT + 'soccfg_%s.json' % alias, 'w'), indent=1, sort_keys=True)

build('r31', 'slab_tprocv2_216rfb_2026-11-29_standard-r31')
build('intclk', 'slab_tprocv2_216rfb_2026-11-29_standard-intclk-r31', intclk=True)
build('sgb', 'slab_tprocv2_216rfb_2026-11-30_standard-sgb', sgb=True)
build('zc', 'slab_tprocv2_216rfb_2026-12-05_standard-sgb-zc', sgb=True, zc=True)
build('zc-b29', 'slab_tprocv2_216rfb_2026-12-05_standard-sgb-zc-b29', sgb=True, zc=True)
build('l2zc', 'slab_tprocv2_216rfb_2026-12-05_standard-zc', zc=True)
