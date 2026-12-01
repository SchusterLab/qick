# Out-of-context synthesis and implementation of one conductor candidate.
#   vivado -mode batch -source ooc.tcl -tclargs WORKDIR TOP PERIOD_NS
# WORKDIR holds files.f (one source per line), defines.f (NAME or NAME=VALUE per line),
# incdirs.f, and any $readmem files. TOP: cond_top (core + memories) or the bare core.
set W [lindex $argv 0]
set TOP [lindex $argv 1]
set PER [lindex $argv 2]
cd $W
set_param general.maxThreads 2
proc lines {f} { if {![file exists $f]} { return {} }; set h [open $f]; set l [split [string trim [read $h]] "\n"]; close $h; return $l }
set defs {}
foreach d [lines defines.f] { if {$d ne ""} { lappend defs -verilog_define $d } }
set incs [lines incdirs.f]
foreach f [lines files.f] { if {$f ne ""} { read_verilog -sv $f } }
synth_design -top $TOP -part xczu49dr-ffvf1760-2-e -mode out_of_context {*}$defs -include_dirs $incs
create_clock -name clk -period $PER [get_ports clk]
report_utilization -file synth_util.txt
opt_design
place_design
phys_opt_design -directive AggressiveExplore
route_design
phys_opt_design -directive AggressiveExplore
report_timing_summary -file timing.txt
report_utilization -file util.txt
report_timing -max_paths 20 -nworst 1 -unique_pins -file paths.txt
report_design_analysis -logic_level_distribution -file levels.txt
