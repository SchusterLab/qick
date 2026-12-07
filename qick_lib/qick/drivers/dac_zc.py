"""
Driver for the lab zero-crossing test stage dac_zc (lab ZCU216 images built with make_bd.py --zc).

The stage sits between the generators of RF-DAC tile 0 and the RF data converter, one channel per
DAC. Per channel it adds a DC offset and dither to the generator's samples, or replaces them with
raw codes (constant, square, triangle). With every feature off (the reset state) it is the 6-clock
register slice of the stock design, bit for bit. Register map: hdl/dac_zc.v in
firmware/projects/slab_tprocv2_216; background: slab/notes/dac-zero-crossing.md.

Use it through QickSoc.set_dac_zc() / get_dac_zc() / dac_zc_off(); images without the stage have no
'zc' entry in soccfg['gens'][ch] and those methods raise.

Some images carry the dither-only stage (bypass and gated uniform dither, the same registers and the
same output for those settings). Its INFO register says which features it lacks; the driver keeps
them in cfg['features'] and refuses offset, raw codes, sign mode and dither shapes other than 'rpdf'
on it with an error.
"""
from qick.ip import SocIP
from qick.dac_zc_regs import ZC_ID, REG, CH_STRIDE, INFO, zc_encode, zc_decode, zc_features, zc_check, zc_restrict  # noqa: F401


class DacZc(SocIP):
    """The lab zero-crossing test stage (hdl/dac_zc.v): offset, dither and raw codes per DAC."""
    bindto = ['xilinx.com:module_ref:dac_zc:1.0']

    def _init_config(self, description):
        self.cfg['dacs'] = {}           # stage channel -> DAC blockname, filled by configure_connections
        self.cfg['tile'] = int(description['parameters'].get('TILE', 0)) if 'parameters' in description else 0
        self.cfg['lanes'] = int(description['parameters'].get('LANES', 16)) if 'parameters' in description else 16

    def _init_firmware(self):
        self.cfg['id'] = int(self.mmio.read(0x100))
        p = int(self.mmio.read(INFO))
        self.cfg['nch'] = p & 0xff
        self.cfg['features'] = zc_features(p)
        if self.cfg['id'] != ZC_ID:
            raise RuntimeError("dac_zc: ID register reads 0x%08X, expected 0x%08X" % (self.cfg['id'], ZC_ID))

    def configure_connections(self, soc):
        for c in range(self.cfg.get('nch', 4)):
            block, port, _ = soc.metadata.trace_forward(self['fullpath'], 'm%d_axis' % c, ["usp_rf_data_converter"])
            # port names are of the form 's00_axis'
            self.cfg['dacs'][c] = port[1:3]

    @property
    def features(self):
        return self.cfg.get('features', zc_features(0))

    @property
    def dither_only(self):
        return not any(self.features.values())

    def write_regs(self, c, regs):
        base = CH_STRIDE * c
        for name, v in zc_restrict(self.features, regs).items():
            self.mmio.write(base + REG[name], int(v) & 0xffffffff)
        self.mmio.write(base + REG['update'], 1)

    def read_regs(self, c):
        base = CH_STRIDE * c
        names = zc_restrict(self.features, {n: 0 for n in REG if n != 'update'}).keys()
        got = {name: int(self.mmio.read(base + REG[name])) for name in names}
        # registers the stage does not have read as 0
        return {name: got.get(name, 0) for name in REG if name != 'update'}

    def set(self, c, **kw):
        """Program stage channel c (see zc_encode for the arguments); returns the read-back settings."""
        zc_check(self.features, **kw)
        regs = zc_encode(**kw)
        self.write_regs(c, regs)
        got = self.read_regs(c)
        if zc_restrict(self.features, got) != zc_restrict(self.features, regs):
            raise RuntimeError("dac_zc channel %d: wrote %s, read back %s" % (c, regs, got))
        return zc_decode(got)

    def get(self, c):
        return zc_decode(self.read_regs(c))

    def off(self, c):
        return self.set(c)
