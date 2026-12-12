"""Read-only hardware scan: render the Tcl that discovers what a board exposes.

Nothing here programs the FPGA, writes registers or changes the design state;
it only enumerates targets, devices, debug cores, probe names and widths so a
Profile can be filled in without hand-copying values out of Vivado.

Target/device selection never guesses: a JTAG serial picks the target whose
name ends in that serial, a device selector uses the capture Tcl's meaning
(instance name, PART or glob), and anything still ambiguous is reported with
its candidates instead of opening or scanning "the first one".
"""
from __future__ import annotations

from typing import Any


def _brace(value: object) -> str:
    text = str(value or "").strip()
    # Backslashes are literal inside Tcl braces (Windows paths are fine);
    # only unbalanced braces would break out of the braced word.
    if "{" in text or "}" in text:
        raise ValueError(f"unsupported brace in scan parameter: {text!r}")
    return "{" + text + "}"


def render_scan_tcl(params: dict[str, Any]) -> str:
    hw_url = str(params.get("hw_url", "localhost:3121")).strip() or "localhost:3121"
    ltx = str(params.get("ltx_file", "") or "").strip()
    serial = str(params.get("jtag_serial", "") or "").strip()
    device = str(params.get("device", "") or "").strip()
    return f"""# ILA Scope read-only hardware scan (no programming, no register writes).
set hw_url {_brace(hw_url)}
set ltx_file {_brace(ltx)}
set want_serial {_brace(serial)}
set want_dev {_brace(device)}
set allow_stale_device {int(bool(params.get("allow_stale_device")))}

# One record per line; a multi-line vendor message must not break the framing.
proc emit {{line}} {{
    puts "SCAN|[string map [list "\\r" " " "\\n" " "] $line]"
    flush stdout
}}
proc target_serial {{t}} {{ return [lindex [split $t /] end] }}
proc is_fpga_part {{part}} {{
    return [expr {{[string match -nocase "x*" $part] && ![string match -nocase "*dap*" $part]}}]
}}

# Batch mode has no GUI: open_hw is the hardware-manager entry point there.
# open_hw_manager exists only in the GUI console, so try it only as fallback.
if {{[catch {{open_hw}} err]}} {{
    if {{[catch {{open_hw_manager}} err2]}} {{ emit "ERROR|open_hw|$err / $err2"; exit 1 }}
}}
if {{[catch {{connect_hw_server -url $hw_url}} err]}} {{ emit "ERROR|connect|$err"; exit 1 }}
catch {{refresh_hw_server}}
set targets [get_hw_targets -quiet]
if {{[llength $targets] == 0}} {{
    after 1500
    catch {{refresh_hw_server}}
    set targets [get_hw_targets -quiet]
}}
if {{[llength $targets] == 0}} {{ emit "ERROR|targets|none"; exit 2 }}
emit "TARGETS|[join $targets ,]"

# Never take "the first target": an explicit JTAG serial selects by the serial
# component of the target name; without one only a single target is unambiguous.
set picked {{}}
if {{$want_serial ne ""}} {{
    foreach t $targets {{
        if {{[string equal -nocase [target_serial $t] $want_serial]}} {{ lappend picked $t }}
    }}
    if {{[llength $picked] == 0}} {{
        emit "ERROR|target_not_found|jtag_serial $want_serial matches none of the targets"
        exit 2
    }}
    if {{[llength $picked] > 1}} {{
        emit "ERROR|target_ambiguous|jtag_serial $want_serial matches [llength $picked] targets"
        exit 2
    }}
}} else {{
    if {{[llength $targets] > 1}} {{
        emit "ERROR|target_ambiguous|[llength $targets] JTAG targets and no jtag_serial selected"
        exit 2
    }}
    set picked $targets
}}
set picked [lindex $picked 0]
if {{[catch {{open_hw_target $picked}} err]}} {{ emit "ERROR|open_target|$err"; exit 2 }}
set opened $picked
catch {{set opened [current_hw_target]}}
emit "TARGET|$opened"

# Devices first: a chain may carry a DAP plus one or more FPGAs.
set fpga_list {{}}
foreach d [get_hw_devices] {{
    set part ""
    catch {{set part [get_property PART $d]}}
    emit "DEVICE|$d|$part"
    if {{[is_fpga_part $part]}} {{ lappend fpga_list $d }}
}}

# Same meaning as the capture Tcl: a selector (instance, PART or glob) wins, a
# lone FPGA is unambiguous, several FPGAs are told apart by the PART string the
# LTX itself carries. Whatever is still ambiguous stops here with candidates.
set dev ""
set dev_how ""
if {{$want_dev ne ""}} {{
    set matches {{}}
    foreach d $fpga_list {{
        set part ""
        catch {{set part [get_property PART $d]}}
        if {{$want_dev eq $d || $want_dev eq $part
                || [string match $want_dev $d] || [string match $want_dev $part]}} {{
            lappend matches $d
        }}
    }}
    if {{[llength $matches] == 0}} {{
        if {{!$allow_stale_device || [llength $fpga_list] != 1 || $ltx_file eq "" || ![file isfile $ltx_file]}} {{
            emit "ERROR|device_not_found|device $want_dev matches none of the FPGA devices ($fpga_list)"
            exit 3
        }}
        set dev [lindex $fpga_list 0]
        set dev_how stale_selector_single
        emit "WARN|device_selector|Old selector $want_dev not found; enumerating sole FPGA $dev for scan only"
    }} elseif {{[llength $matches] > 1}} {{
        emit "ERROR|device_ambiguous|device $want_dev matches several FPGAs ($matches)"
        exit 3
    }} else {{
        set dev [lindex $matches 0]
        set dev_how selector
    }}
}} elseif {{[llength $fpga_list] == 1}} {{
    set dev [lindex $fpga_list 0]
    set dev_how single
}} elseif {{[llength $fpga_list] > 1}} {{
    set matches {{}}
    if {{$ltx_file ne "" && [file exists $ltx_file]}} {{
        set fh [open $ltx_file r]
        set head [read $fh 262144]
        close $fh
        foreach d $fpga_list {{
            set part ""
            catch {{set part [get_property PART $d]}}
            if {{$part ne "" && [string first $part $head] >= 0}} {{ lappend matches $d }}
        }}
    }}
    if {{[llength $matches] != 1}} {{
        emit "ERROR|device_ambiguous|[llength $fpga_list] FPGAs ($fpga_list) and no device selected"
        exit 3
    }}
    set dev [lindex $matches 0]
    set dev_how ltx_part
}} else {{
    emit "ERROR|device_not_found|no FPGA device on the target"
    exit 3
}}
set dev_part ""
catch {{set dev_part [get_property PART $dev]}}
emit "SELECTED|$dev|$dev_part|$dev_how"

# Applying the LTX is what makes debug cores enumerable on a fresh session.
if {{$ltx_file eq ""}} {{
    emit "LTX|$dev|skipped|empty ltx"
}} elseif {{![file exists $ltx_file]}} {{
    emit "LTX|$dev|missing|$ltx_file"
}} else {{
    if {{[catch {{set_property PROBES.FILE $ltx_file $dev}} err]}} {{
        emit "LTX|$dev|fail|$err"
    }} else {{
        if {{[catch {{refresh_hw_device -update_hw_probes false $dev}} err]}} {{ emit "WARN|refresh_hw_device|$err" }}
        if {{[catch {{refresh_hw_device $dev}} err]}} {{ emit "WARN|refresh_hw_device|$err" }}
        emit "LTX|$dev|ok|"
    }}
}}

# Only the selected device's cores: cores of another FPGA never reach the selector.
if {{[catch {{current_hw_device $dev}} err]}} {{ emit "WARN|current_hw_device|$err" }}
set n_ila 0
set n_probe 0
foreach ila [get_hw_ilas -quiet -of_objects $dev] {{
    incr n_ila
    set depth ""
    catch {{set depth [get_property CONTROL.DATA_DEPTH $ila]}}
    emit "ILA|$ila|$depth|$dev"
    foreach p [get_hw_probes -of_objects $ila -quiet] {{
        incr n_probe
        set width ""
        catch {{set width [get_property WIDTH $p]}}
        emit "PROBE|$ila|$p|$width"
    }}
}}
foreach vio [get_hw_vios -quiet -of_objects $dev] {{ emit "VIO|$vio" }}
emit "DONE|ilas=$n_ila|probes=$n_probe"
"""
