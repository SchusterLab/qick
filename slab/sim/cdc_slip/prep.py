"""Writes the two crossings the B29 bench compares into WORKDIR (python3 prep.py REPO WORKDIR):
  cdcsync_stock.sv  axis_cdcsync_v1's cdcsync with the stock FIFO (fifo_dc_axi_xpm, i.e. xpm_fifo_async,
                    or fifo_skew_model.sv in its place), as upstream before the fix
  cdcsync_fixed.sv  cdcsync as in this tree (fifo_dc_fixlat), module renamed cdcsync_fixed
  fixlat_delays.sv  fifo_dc_fixlat with a transport delay on each crossing wire (+dly0 Gray bit 0,
                    +dlyn other Gray bits, +dlyt toggle; fs)
"""
import re, sys
repo, w = sys.argv[1], sys.argv[2]
src = open(repo + "/firmware/ip/axis_cdcsync_v1/src/cdcsync.sv").read()
fixed = re.sub(r"\bmodule cdcsync\b", "module cdcsync_fixed", src, count=1)
open(w + "/cdcsync_fixed.sv", "w").write(fixed)
stock = re.sub(r",\s*\n(\s*//[^\n]*\n)*\s*parameter TGL_GAP = 1", "", src, count=1)
stock = re.sub(r",\s*\n(\s*//[^\n]*\n)*\s*\.TGL_GAP\(TGL_GAP\)", "", stock, count=1)
stock = stock.replace("fifo_dc_fixlat", "fifo_dc_axi_xpm")
assert "TGL_GAP" not in stock
open(w + "/cdcsync_stock.sv", "w").write(stock)
f = open(repo + "/firmware/ip/axis_cdcsync_v1/src/fifo_dc_fixlat.sv").read()
old = "wire [AW:0] wgray_cdc = wgray;\nwire        wtgl_cdc  = wtgl;"
assert old in f
f = f.replace(old, '''integer DLY0, DLYN, DLYT;
initial begin
   if (!$value$plusargs("dly0=%d", DLY0)) DLY0 = 200000;
   if (!$value$plusargs("dlyn=%d", DLYN)) DLYN = 200000;
   if (!$value$plusargs("dlyt=%d", DLYT)) DLYT = 200000;
end
reg [AW:0] wgray_cdc = 0; reg wtgl_cdc = 0;
genvar gk;
generate for (gk = 0; gk <= AW; gk = gk + 1) begin : DG
   always @(wgray[gk]) wgray_cdc[gk] <= #((gk == 0) ? DLY0 : DLYN) wgray[gk];
end endgenerate
always @(wtgl) wtgl_cdc <= #(DLYT) wtgl;''')
open(w + "/fixlat_delays.sv", "w").write(f)
