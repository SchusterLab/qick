# Lab: vivado -mode batch -source proj.tcl -tclargs <variant>   (default: standard)
# make_bd.py --variant <variant> must have written bd_2024-1_<variant>.tcl
set variant "standard"
if { $argc > 0 } { set variant [lindex $argv 0] }

# Set the reference directory for source file relative paths (by default the value is script directory path)
set origin_dir "."

# Use origin directory path location variable, if specified in the tcl shell
if { [info exists ::origin_dir_loc] } {
  set origin_dir $::origin_dir_loc
}

# Set the project name
set _xil_proj_name_ "top"

# Set the directory path for the original project from where this script was exported
set orig_proj_dir "[file normalize "$origin_dir/"]"

# Create project
create_project ${_xil_proj_name_} ./${_xil_proj_name_} -part xczu49dr-ffvf1760-2-e

# Set the directory path for the new project
set proj_dir [get_property directory [current_project]]

# Set project properties
set obj [current_project]
set_property -name "board_part" -value "xilinx.com:zcu216:part0:2.0" -objects $obj
set_property -name "default_lib" -value "xil_defaultlib" -objects $obj
set_property -name "enable_vhdl_2008" -value "1" -objects $obj
set_property -name "ip_cache_permissions" -value "read write" -objects $obj
set_property -name "ip_output_repo" -value "$proj_dir/${_xil_proj_name_}.cache/ip" -objects $obj
set_property -name "mem.enable_memory_map_generation" -value "1" -objects $obj
set_property -name "platform.board_id" -value "zcu216" -objects $obj
set_property -name "sim.central_dir" -value "$proj_dir/${_xil_proj_name_}.ip_user_files" -objects $obj
set_property -name "sim.ip.auto_export_scripts" -value "1" -objects $obj
set_property -name "simulator_language" -value "Mixed" -objects $obj

# Set IP repository paths
set obj [get_filesets sources_1]
set_property "ip_repo_paths" "[file normalize "$origin_dir/../../ip"]" $obj

# Rebuild user ip_repo's index before adding any source files
update_ip_catalog -rebuild

# Set 'sources_1' fileset object
set obj [get_filesets sources_1]
set files [list \
	[ file normalize "$origin_dir/hdl/rfb_gate.v"]	\
	[ file normalize "$origin_dir/hdl/fw_uid.v"]	\
	[ file normalize "$origin_dir/hdl/pmod_trig.v"]	\
]
# modules only some variants use (integer clock plan): added when the block design references them
set fp [open "$origin_dir/bd_2024-1_${variant}.tcl"]; set bdtext [read $fp]; close $fp
foreach m {mmcm_relock} {
  if {[string first "-reference $m " $bdtext] >= 0} { lappend files [file normalize "$origin_dir/hdl/$m.v"] }
}
add_files -norecurse -fileset $obj $files
update_compile_order -fileset sources_1

# Set 'constrs_1' fileset object
set obj [get_filesets constrs_1]

# Add/Import constrs file and set constrs file properties
set files [list \
	[ file normalize "$origin_dir/timing.xdc"] 	\
	[ file normalize "$origin_dir/ios.xdc"] 	\
]
# variant-specific timing constraints written by make_bd.py (integer clock plan)
if {[file exists "$origin_dir/timing_${variant}.xdc"]} { lappend files [file normalize "$origin_dir/timing_${variant}.xdc"] }
add_files -fileset $obj $files
# fixed-latency tProc crossings (axis_cdcsync_v1 / fifo_dc_fixlat): bus skew on the toggle and pointer
# routes, implementation only
add_files -fileset $obj [file normalize "$origin_dir/cdcsync_fixlat.tcl"]
set_property USED_IN_SYNTHESIS false [get_files [file normalize "$origin_dir/cdcsync_fixlat.tcl"]]
set_property PROCESSING_ORDER LATE [get_files [file normalize "$origin_dir/cdcsync_fixlat.tcl"]]

# Source Block Design.
set file "[file normalize "$origin_dir/bd_2024-1_${variant}.tcl"]"
source $file

# Update compile order.
#update_compile_order -fileset sources_1

# Set sources_1 fileset object
set obj [get_filesets sources_1]

# Create HDL Wrapper.
make_wrapper -files [get_files d_1.bd] -top

# Add files to sources_1 fileset
set files [list \
  [file normalize "${origin_dir}/top/top.srcs/sources_1/bd/d_1/hdl/d_1_wrapper.v" ]\
]
add_files -fileset $obj $files
# Name the top: with module-reference sources in the fileset (sg_b option),
# automatic top selection picks axis_sg_b_v1 instead of the wrapper.
set_property top d_1_wrapper $obj
update_compile_order -fileset sources_1

set_property strategy "Flow_PerfOptimized_high" [get_runs synth_1]
#set_property strategy "Flow_AlternateRoutability" [get_runs synth_1]

#set_property strategy "Performance_ExtraTimingOpt" [get_runs impl_1]
#set_property strategy "Performance_Explore" [get_runs impl_1]
#set_property strategy "Flow_RunPostRoutePhysOpt" [get_runs impl_1]
set_property strategy "Performance_NetDelay_high" [get_runs impl_1]
