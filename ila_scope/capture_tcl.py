#!/usr/bin/env python3
"""Parameterized ILA capture TCL renderer (P1 read-only, generic, offline-safe).

Renders a Vivado-batch capture loop from a param dict. Mirrors the proven
`capture_only_loop.tcl` behavior (connect/open/refresh/run/upload/publish
with `[INFO]`/`[ERROR]` protocol) plus a clean-exit protocol for N-frame
auto-release: `RESULT:DONE_FRAMES=<n>`.

No hardware access here — output is text. Supervisor writes it to disk and
launches Vivado batch against it.
"""
from __future__ import annotations


def _tcl_brace(value: str) -> str:
    """Wrap a value in Tcl braces (no interpolation, safe for Win paths)."""
    if any(ch in value for ch in "{}\r\n\x00") or value.endswith("\\"):
        raise ValueError("value cannot be safely represented as a Tcl-braced literal")
    return "{" + value + "}"


# Vendor CSVs have one header, an optional Radix row, then one capture window.
# Parse quoted fields without requiring tcllib (not bundled by every Vivado).
_CSV_VALIDATION_TCL = r'''
proc csv_fields {line} {
    set result {}
    # Fast path: vendor CSVs only quote fields when a probe name contains a
    # comma. Character-by-character parsing costs ~2.8 s per 16k-row frame;
    # a plain split handles the common case in milliseconds.
    if {[string first "\"" $line] < 0} {
        # Data rows carry no spaces either: a bare split is ~8x cheaper than
        # trim+lappend per field (16k rows would otherwise cost ~1.5 s).
        if {[string first " " $line] < 0} {return [split $line ","]}
        set out {}
        foreach f [split $line ","] {lappend out [string trim $f]}
        return $out
    }
    set field ""
    set quoted 0
    set closed 0
    for {set i 0} {$i < [string length $line]} {incr i} {
        set ch [string index $line $i]
        if {$quoted} {
            if {$ch eq "\""} {
                if {[string index $line [expr {$i+1}]] eq "\""} {
                    append field "\""
                    incr i
                } else {set quoted 0; set closed 1}
            } else {append field $ch}
        } elseif {$ch eq ","} {
            lappend result [string trim $field]
            set field ""
            set closed 0
        } elseif {$ch eq "\"" && $field eq "" && !$closed} {
            set quoted 1
        } elseif {$closed && ![string is space $ch]} {
            error "CSV_VALIDATION invalid quoted field"
        } else {append field $ch}
    }
    if {$quoted} {error "CSV_VALIDATION unterminated quoted field"}
    lappend result [string trim $field]
    return $result
}

proc validate_csv {path expected_points {iq_specs {}} {full_validate 0}} {
    set f [open $path r]
    # catch/return -options also work in Tcl 8.5; do not require 8.6 try.
    set code [catch {
        if {[gets $f line] < 0} {error "CSV_VALIDATION missing header"}
        set header [csv_fields [string trimleft $line \ufeff]]
        set ncols [llength $header]
        if {$ncols < 3 || [lrange $header 0 1] ne {{Sample in Buffer} {Sample in Window}}} {
            error "CSV_VALIDATION invalid header"
        }
        if {[llength [lsort -unique $header]] != $ncols || [lsearch -exact $header ""] >= 0} {
            error "CSV_VALIDATION empty or duplicate header"
        }
        set trigger_col [lsearch -exact $header TRIGGER]
        set iq_checks {}
        foreach {column bits} $iq_specs {
            set col [lsearch -exact $header $column]
            if {$col < 0} {error "CSV_VALIDATION missing configured I/Q column=$column"}
            # For 4k-bit fields, strict hexadecimal digits plus their count
            # already prove the bound. Only partial top nibbles need a number.
            lappend iq_checks $col $bits [expr {($bits + 3) / 4}] [expr {$bits % 4 != 0}]
        }
        set rows 0
        set marks 0
        set deep_stride [expr {$expected_points > 64 ? int($expected_points / 64) : 1}]
        set first 1
        while {[gets $f line] >= 0} {
            set fields [csv_fields $line]
            if {[llength $fields] != $ncols} {error "CSV_VALIDATION column count"}
            if {$first} {
                set metadata 1
                foreach field $fields {
                    set label [string tolower [string trim $field]]
                    if {$label ne "radix" && ![regexp {^(radix - )?(unsigned|signed|hex|binary|octal|decimal|ascii)$} $label]} {
                        set metadata 0
                        break
                    }
                }
                if {$metadata} {
                    set first 0
                    continue
                }
            }
            set first 0
            # Per-field work over 16k rows costs seconds in Tcl. Every row
            # gets structure + trigger checks; field-level I/Q checks run on a
            # deterministic sample plus both ends, and in full when the caller
            # asks for it ($full_validate).
            if {$trigger_col >= 0} {
                set mark [lindex $fields $trigger_col]
                if {$mark ni {0 1}} {error "TRIGGER_MARK invalid value row=$rows"}
                if {$mark eq "1"} {incr marks}
            }
            if {$full_validate || $rows < 8 || ($rows % $deep_stride) == 0} {
                foreach idx {0 1} {
                    set value [lindex $fields $idx]
                    if {![string is digit -strict $value] || $value ne "$rows"} {
                        error "CSV_VALIDATION discontinuous sample index row=$rows"
                    }
                }
                foreach {col bits maxdigits partial_nibble} $iq_checks {
                    set value [lindex $fields $col]
                    # I/Q are HEX regardless of the optional vendor Radix metadata.
                    if {[string range $value 0 1] eq "0x" || [string range $value 0 1] eq "0X"} {
                        set digits [string range $value 2 end]
                    } else {
                        set digits $value
                    }
                    if {![string is xdigit -strict $digits]} {
                        error "CSV_VALIDATION invalid I/Q hex column=[lindex $header $col] row=$rows"
                    }
                    # Values narrower than the field width cannot exceed it, so
                    # the numeric bound only has to run at full width.
                    if {[string length $digits] > $maxdigits
                            || ($partial_nibble && [string length $digits] == $maxdigits
                                && [scan [string index $digits 0] %x top] == 1
                                && $top >= (1 << ($bits % 4)))} {
                        error "CSV_VALIDATION I/Q exceeds $bits bits column=[lindex $header $col] row=$rows"
                    }
                }
            }
            incr rows
        }
        if {$rows == 0 || ($expected_points > 0 && $rows != $expected_points)} {
            error "CSV_VALIDATION point count expected=$expected_points actual=$rows"
        }
        if {$trigger_col >= 0 && $marks != 1} {
            error "TRIGGER_MARK expected exactly one trigger actual=$marks"
        }
    } result options]
    set close_code [catch {close $f} close_error]
    if {$code != 0} {return -options $options $result}
    if {$close_code != 0} {error $close_error}
}
'''


# UG908: ALWAYS stores unconditionally; BASIC evaluates storage qualification.
# Discover only real properties/enum values. Errors are reported, never treated
# as evidence that a failed write happened to mean "unsupported".
_CAPTURE_SETUP_TCL = r"""
proc capture_equal {property actual expected} {
    set actual [string tolower [string trim $actual]]
    set expected [string tolower [string trim $expected]]
    if {$actual eq $expected} {return 1}
    if {$property eq "CAPTURE_COMPARE_VALUE" && $expected eq "eq1'bx"} {
        return [regexp {^eq[0-9]+'[bho][x_]+$} $actual]
    }
    return 0
}
proc capture_set_verified {property expected object} {
    set actual [get_property $property $object]
    if {![capture_equal $property $actual $expected]} {
        set_property $property $expected $object
    }
    set actual [get_property $property $object]
    if {![capture_equal $property $actual $expected]} {
        error "CAPTURE_READBACK property=$property object=$object expected=$expected actual=$actual"
    }
}
proc configure_depth {ila expected} {
    if {$expected <= 0} {return}
    set properties [list_property $ila]
    if {[lsearch -exact $properties CONTROL.DATA_DEPTH] < 0} {
        error "CAPTURE_UNSUPPORTED missing CONTROL.DATA_DEPTH expected=$expected; cannot prove CSV depth"
    }
    set actual [get_property CONTROL.DATA_DEPTH $ila]
    if {![string is integer -strict $actual] || $actual < 1} {
        error "CAPTURE_READBACK property=CONTROL.DATA_DEPTH expected=$expected actual=$actual"
    }
    if {$actual != $expected} {
        if {[catch {set_property CONTROL.DATA_DEPTH $expected $ila} err]} {
            error "CAPTURE_DEPTH_WRITE property=CONTROL.DATA_DEPTH expected=$expected actual=$actual detail=$err"
        }
        set actual [get_property CONTROL.DATA_DEPTH $ila]
    }
    if {![string is integer -strict $actual] || $actual != $expected} {
        error "CAPTURE_READBACK property=CONTROL.DATA_DEPTH expected=$expected actual=$actual"
    }
}
proc configure_capture {ila requested probe value condition points} {
    # DATA_DEPTH is independent of storage qualification. Configure and read it
    # back before touching any arm/run command; CSV validation uses the same
    # requested point count below.
    configure_depth $ila $points
    set properties [list_property $ila]
    if {[lsearch -exact $properties CONTROL.CAPTURE_MODE] < 0} {
        error "CAPTURE_UNSUPPORTED missing CONTROL.CAPTURE_MODE; cannot prove storage behavior"
    }
    set current [string toupper [get_property CONTROL.CAPTURE_MODE $ila]]
    set qualifiers {}
    set selected {}
    foreach candidate [get_hw_probes -quiet -of_objects $ila] {
        set props [list_property $candidate]
        if {[lsearch -exact $props CAPTURE_COMPARE_VALUE] >= 0} {
            lappend qualifiers $candidate
            if {[get_property NAME $candidate] eq $probe} {lappend selected $candidate}
        }
    }
    if {$requested eq "conditional"} {
        if {[llength $selected] != 1} {
            error "CAPTURE_PROBE_NOT_UNIQUE or CAPTURE_UNSUPPORTED probe=$probe (storage qualification required)"
        }
        if {[lsearch -exact $properties CONTROL.CAPTURE_CONDITION] < 0} {
            error "CAPTURE_UNSUPPORTED missing CONTROL.CAPTURE_CONDITION"
        }
        set desired BASIC
    } elseif {$current in {ALWAYS BASIC}} {
        set desired $current
    } else {
        set modes [list_property_value CONTROL.CAPTURE_MODE $ila]
        if {[lsearch -exact $modes ALWAYS] >= 0} {set desired ALWAYS} else {set desired BASIC}
    }
    if {$current ne $desired} {
        set modes [list_property_value CONTROL.CAPTURE_MODE $ila]
        if {[lsearch -exact $modes $desired] < 0} {
            error "CAPTURE_UNSUPPORTED requested=$requested current=$current allowed=$modes"
        }
    }
    capture_set_verified CONTROL.CAPTURE_MODE $desired $ila
    if {$desired eq "BASIC" && [llength $qualifiers] == 0} {
        error "CAPTURE_UNSUPPORTED BASIC without readable storage comparators; cannot prove continuous storage"
    }
    # Sweep ALL storage comparators, independently of trigger comparators.
    foreach candidate $qualifiers {
        if {$requested eq "conditional" && $candidate eq [lindex $selected 0]} {
            capture_set_verified CAPTURE_COMPARE_VALUE $value $candidate
        } else {
            capture_set_verified CAPTURE_COMPARE_VALUE {eq1'bX} $candidate
        }
    }
    if {$requested eq "conditional"} {
        capture_set_verified CONTROL.CAPTURE_CONDITION $condition $ila
    } elseif {$desired eq "BASIC"} {
        set cond [string toupper [get_property CONTROL.CAPTURE_CONDITION $ila]]
        if {$cond ni {AND OR}} {error "CAPTURE_UNSUPPORTED continuous BASIC condition=$cond"}
    }
    # Re-read the effective setup after every write, before run_hw_ila.
    set actual [string toupper [get_property CONTROL.CAPTURE_MODE $ila]]
    if {$actual ne $desired} {error "CAPTURE_READBACK mode expected=$desired actual=$actual"}
    foreach candidate $qualifiers {
        set expected {eq1'bX}
        if {$requested eq "conditional" && $candidate eq [lindex $selected 0]} {set expected $value}
        set actual [get_property CAPTURE_COMPARE_VALUE $candidate]
        if {![capture_equal CAPTURE_COMPARE_VALUE $actual $expected]} {
            error "CAPTURE_READBACK comparator=$candidate expected=$expected actual=$actual"
        }
    }
    if {$requested eq "conditional" && [string toupper [get_property CONTROL.CAPTURE_CONDITION $ila]] ne $condition} {
        error "CAPTURE_READBACK condition expected=$condition"
    }
}
"""


def _capture_parts(params: dict, *, grouped=False) -> tuple[str, str, str, str]:
    hw_url = str(params.get("hw_url", "localhost:3121")).strip()
    ltx_file = str(params.get("ltx_file", "")).strip()
    csv_file = str(params.get("csv_file", "")).strip()
    interval_ms = int(params.get("interval_ms", 500))
    jtag_freq_hz = int(params.get("jtag_freq_hz", 0) or 0)
    # Field lesson: -trigger_now costs seconds per frame versus a plain
    # run_hw_ila on an immediate-trigger design, so it is opt-in only.
    force_now = bool(params.get("force_now", False))
    max_frames = int(params.get("max_frames", 0))
    fuse_limit = max(1, int(params.get("fuse_limit", 5)))
    points = 0 if params.get("points") is None else int(params["points"])
    ila_name = str(params.get("ila_name", "hw_ila_1")).strip() or "hw_ila_1"
    # Optional device selector (PART like "xc7z045" or instance like
    # "xc7z045_1"). Empty keeps auto-pick: the first device that reports PART.
    device_sel = str(params.get("device", "")).strip()
    # JTAG target selector, same meaning as the scan: the serial is the last path component
    # of the target name, matched exactly (case-insensitive). Empty only auto-selects a
    # lone target; the first of several is never taken.
    jtag_serial = str(params.get("jtag_serial", "") or "").strip()
    trigger = params.get("trigger", {"mode": "immediate"})
    if not isinstance(trigger, dict):
        raise ValueError("trigger must be a dict")
    mode = str(trigger.get("mode", "immediate")).strip().lower()

    if not ltx_file:
        raise ValueError("ltx_file is required")
    if not csv_file:
        raise ValueError("csv_file is required")
    if interval_ms < 50:
        raise ValueError("interval_ms too small (<50ms)")
    if not 0 <= jtag_freq_hz <= 200_000_000:
        raise ValueError("jtag_freq_hz must be 0 (leave as-is) or 1..2e8")
    if max_frames < 0:
        raise ValueError("max_frames must be >= 0 (0 = infinite)")
    if params.get("points") is not None and points < 1:
        raise ValueError("points must be positive when supplied")
    if mode not in ("immediate", "value"):
        raise ValueError(f"unknown trigger mode: {mode!r} (P1: immediate|value)")
    # Optional only for legacy text-rendering callers. Production passes the
    # current Profile's selected columns and widths, never guessed I/Q names.
    # An explicit empty list keeps the 4th argument (full_validate) in its own
    # slot when no probes are configured.
    full_validation = "1" if "probe_pairs" in params else "[expr {$cap_idx == 1}]"
    iq_args = " [list]"
    if "probes" in params or "probe_pairs" in params:
        pairs = params.get("probe_pairs", [params.get("probes")])
        if not isinstance(pairs, list) or not pairs:
            raise ValueError("probe_pairs must be a non-empty list")
        iq_specs = []
        widths = {}
        for probes in pairs:
            if not isinstance(probes, dict):
                raise ValueError("probes.i/q must be {column, bits}")
            columns = []
            for channel in ("i", "q"):
                spec = probes.get(channel)
                if not isinstance(spec, dict):
                    raise ValueError(f"probes.{channel} must be {{column, bits}}")
                column, bits = spec.get("column"), spec.get("bits")
                if not isinstance(column, str) or not column.strip():
                    raise ValueError(f"probes.{channel}.column is required")
                column = column.strip()
                if type(bits) is not int or not 1 <= bits <= 32:
                    raise ValueError(f"probes.{channel}.bits must be int in 1..32")
                if column in widths and widths[column] != bits:
                    raise ValueError("Incompatible shared column widths")
                if column not in widths:
                    iq_specs.append(f"{_tcl_brace(column)} {bits}")
                widths[column] = bits
                columns.append(column)
            if columns[0] == columns[1]:
                raise ValueError("probes.i.column and probes.q.column must differ")
        iq_args = " [list " + " ".join(iq_specs) + "]"
    trig_probe = str(trigger.get("probe", "")).strip()
    trig_value = str(trigger.get("value", "eq1'b1")).strip()
    if mode == "value" and not trig_probe:
        raise ValueError("value trigger requires trigger.probe")
    unique_trigger_failure = ('error "TRIGGER_PROBE_NOT_UNIQUE"' if grouped else
                              'lerr "TRIGGER_PROBE_NOT_UNIQUE"; exit 12')

    # Capture Setup (storage qualification) is a different register from the
    # trigger: CONTROL.CAPTURE_CONDITION + probe CAPTURE_COMPARE_VALUE decide
    # which samples are stored, CONTROL.TRIGGER_* only decides where the frame
    # starts. Field-confirmed on UltraScale+ FPGA: setting the capture condition to
    # rx1_decode_clk==R stores one sample per data clock (16384 points =
    # 853 us at 19.2 MSPS) while X stores every ILA clock (20x repeats).
    capture = params.get("capture", {"mode": "continuous"})
    if not isinstance(capture, dict):
        raise ValueError("capture must be a dict")
    capture_mode = str(capture.get("mode", "continuous")).strip().lower()
    if capture_mode not in ("continuous", "conditional"):
        raise ValueError(f"unknown capture mode: {capture_mode!r} (continuous|conditional)")
    capture_probe = str(capture.get("probe", "")).strip()
    capture_value = str(capture.get("value", "eq1'bR")).strip()
    capture_cond = str(capture.get("condition", "AND")).strip().upper() or "AND"
    if capture_cond not in ("AND", "OR"):
        raise ValueError("capture.condition must be AND or OR")
    if capture_mode == "conditional" and not capture_probe:
        raise ValueError("conditional capture requires capture.probe")
    if capture_mode == "conditional" and not capture_value:
        raise ValueError("conditional capture requires capture.value")

    if mode == "value":
        trigger_block = (
            # UG835 reset_hw_ila restores CONTROL defaults and all probe
            # comparators to X; UG908 documents BASIC_ONLY and AND.
            "reset_hw_ila $ila\n"
            "set_property CONTROL.TRIGGER_MODE BASIC_ONLY $ila\n"
            "set_property CONTROL.TRIGGER_CONDITION AND $ila\n"
            f"set trigger_probe {_tcl_brace(trig_probe)}\n"
            f"set trigger_value {_tcl_brace(trig_value)}\n"
            "set trig {}\n"
            "foreach candidate [get_hw_probes -quiet -of_objects $ila] {\n"
            "    if {[get_property NAME $candidate] eq $trigger_probe} { lappend trig $candidate }\n"
            "}\n"
            f"if {{[llength $trig] != 1}} {{ {unique_trigger_failure} }}\n"
            "set_property TRIGGER_COMPARE_VALUE $trigger_value $trig\n"
            "log \"TRIGGER value probe=$trigger_probe value=$trigger_value\"\n"
        )
    else:
        trigger_block = (
            "# immediate trigger: fire on next run_hw_ila without compare value\n"
            "log \"TRIGGER immediate\"\n"
        )

    capture_block = (
        _CAPTURE_SETUP_TCL
        + f"\nset capture_probe {_tcl_brace(capture_probe)}\n"
        + f"set capture_value {_tcl_brace(capture_value)}\n"
        + "if {[catch {configure_capture $ila " + capture_mode
        + " $capture_probe $capture_value " + capture_cond + " " + str(points) + "} err]} {\n"
        + '    set detail [string map [list "\\r" " " "\\n" " "] $err]\n'
        + ('    error "CAPTURE_SETUP requested=' + capture_mode + ' FAIL: $detail"\n}\n' if grouped else
           '    lerr "CAPTURE_SETUP requested=' + capture_mode + ' FAIL: $detail"; exit 12\n}\n')
        + f'log "CAPTURE {capture_mode}"\n'
    )

    if max_frames > 0:
        limit_block = (
            f"set max_frames {max_frames}\n"
            "if {$success_count >= $max_frames} {\n"
            "    puts \"RESULT:DONE_FRAMES=$success_count\"\n"
            "    flush stdout\n"
            "    exit 0\n"
            "}\n"
        )
    else:
        limit_block = "# max_frames=0: run until killed by supervisor\n"

    publication_file = str(params.get("publication_file", ""))
    error_detail = r'set detail [string map [list "\\" "\\\\" "\r" "\\r" "\n" "\\n"] $err]'
    bootstrap = f"""# Generic ILA capture loop (rendered by ila_scope.capture_tcl — P1 read-only).
# Params: hw_url={hw_url} interval_ms={interval_ms} max_frames={max_frames} trigger={mode} ila={ila_name}
set hw_url {_tcl_brace(hw_url)}
set ltx_file {_tcl_brace(ltx_file)}
set csv_file {_tcl_brace(csv_file)}
set csv_tmp  "$csv_file.tmp"
set publication_file {_tcl_brace(publication_file)}
set interval_ms {interval_ms}
set ila_name {_tcl_brace(ila_name)}

proc log {{msg}} {{ puts "\\[INFO\\] $msg"; flush stdout }}
proc lerr {{msg}} {{ puts "\\[ERROR\\] $msg"; flush stdout }}

puts "=== ila_capture_loop (generic, read-only) ==="
log "Connecting hw_server: $hw_url"
open_hw
if {{[catch {{connect_hw_server -url $hw_url}} err]}} {{ lerr "connect FAIL: $err"; exit 1 }}
catch {{refresh_hw_server}}
set targets [get_hw_targets -quiet]
if {{[llength $targets] == 0}} {{
    after 1500
    catch {{refresh_hw_server}}
    set targets [get_hw_targets -quiet]
}}
log "TARGETS: $targets"
if {{[llength $targets] == 0}} {{ lerr "NO_JTAG_TARGET"; exit 2 }}
# Pick the target before anything is opened: a wrong or ambiguous board must fail here,
# ahead of any device refresh, probe load or ILA arm.
set want_serial {_tcl_brace(jtag_serial)}
set picked {{}}
if {{$want_serial ne ""}} {{
    foreach t $targets {{
        if {{[string equal -nocase [lindex [split $t /] end] $want_serial]}} {{ lappend picked $t }}
    }}
    if {{[llength $picked] == 0}} {{
        lerr "JTAG_SERIAL_NOT_FOUND serial=$want_serial candidates=$targets"; exit 2
    }}
    if {{[llength $picked] > 1}} {{
        lerr "JTAG_SERIAL_AMBIGUOUS serial=$want_serial matches=$picked"; exit 2
    }}
}} else {{
    if {{[llength $targets] > 1}} {{
        lerr "AMBIGUOUS_TARGET candidates=$targets (set the Profile jtag_serial)"; exit 2
    }}
    set picked $targets
}}
if {{[catch {{open_hw_target [lindex $picked 0]}} err]}} {{ lerr "open_target FAIL: $err"; exit 2 }}
puts "RESULT:OPENED=[current_hw_target]"
set jtag_freq {jtag_freq_hz}
if {{$jtag_freq > 0}} {{
    if {{[catch {{set_property PARAM.FREQUENCY $jtag_freq [current_hw_target]}} err]}} {{
        log "JTAG_FREQ set FAIL: $err"
    }} else {{
        log "JTAG_FREQ requested=$jtag_freq"
    }}
}}
if {{![catch {{set freq_now [get_property PARAM.FREQUENCY [current_hw_target]]}}]}} {{
    puts "RESULT:JTAG_FREQ=$freq_now"
}} else {{
    puts "RESULT:JTAG_FREQ=unknown"
}}
# Device selection is board-agnostic: any chain member that reports a PART is
# a programmable FPGA; Zynq/ZynqMP ARM DAPs report none. A profile "device"
# value (instance name, PART, or glob such as xc7z*) wins; with several FPGAs
# the LTX's own part string picks the right one; anything still ambiguous
# fails loudly with the candidate list instead of driving the wrong die.
set want_dev "{device_sel}"
set dev ""
set fpga_list ""
set fpga_parts ""
set other_parts ""
foreach d [get_hw_devices] {{
    set part ""
    catch {{set part [get_property PART $d]}}
    log "DEV=$d PART=$part"
    if {{$part eq ""}} {{ continue }}
    # Some Zynq/ZynqMP debug access ports report a PART of their own
    # (arm_dap). Xilinx programmable parts always start with "x"
    # (xc7z045, xcku040, xczu9eg, xcvu9p); DAPs never do.
    if {{[string match -nocase "x*" $part] && ![string match -nocase "*dap*" $part]}} {{
        lappend fpga_list $d
        lappend fpga_parts $part
    }} else {{
        lappend other_parts "$d=$part"
    }}
}}
if {{$want_dev ne ""}} {{
    foreach d $fpga_list {{
        set part ""
        catch {{set part [get_property PART $d]}}
        if {{$want_dev eq $d || $want_dev eq $part
                || [string match $want_dev $d] || [string match $want_dev $part]}} {{
            set dev $d
            break
        }}
    }}
    if {{$dev eq ""}} {{
        lerr "DEVICE '$want_dev' not found (devices=[get_hw_devices] parts=$fpga_parts)"
        exit 3
    }}
}}
if {{$dev eq "" && [llength $fpga_list] == 1}} {{ set dev [lindex $fpga_list 0] }}
if {{$dev eq "" && [llength $fpga_list] > 1}} {{
    if {{[file exists $ltx_file]}} {{
        set fh [open $ltx_file r]
        set head [read $fh 262144]
        close $fh
        foreach d $fpga_list {{
            set part ""
            catch {{set part [get_property PART $d]}}
            if {{$part ne "" && [string first $part $head] >= 0}} {{ set dev $d; break }}
        }}
    }}
    if {{$dev eq ""}} {{
        lerr "AMBIGUOUS_DEVICE candidates=$fpga_list parts=$fpga_parts others=$other_parts (set profile device)"
        exit 3
    }}
}}
if {{$dev eq ""}} {{
    # No PART anywhere (unusual cable/device): fall back to the first non-DAP entry.
    foreach d [get_hw_devices] {{
        if {{![string match -nocase "*dap*" $d]}} {{ set dev $d; break }}
    }}
}}
if {{$dev eq ""}} {{ lerr "NO_HW_DEVICE devices=[get_hw_devices]"; exit 3 }}
puts "RESULT:DEVICE=$dev FPGAS=$fpga_list PARTS=$fpga_parts"
current_hw_device $dev
set_property PROBES.FILE $ltx_file $dev
if {{[catch {{refresh_hw_device $dev}} err]}} {{ lerr "refresh FAIL: $err"; exit 3 }}
puts "RESULT:VIO=[llength [get_hw_vios -quiet]] RESULT:ILA=[llength [get_hw_ilas -quiet]]"

"""
    setup = f"""set ila [get_hw_ilas $ila_name]
if {{[llength $ila] == 0}} {{
    log "DEVICES=[get_hw_devices] ILAS=[get_hw_ilas -quiet]"
    {'error "$ila_name not found (device=[current_hw_device])"' if grouped else 'lerr "$ila_name not found (device=[current_hw_device])"; exit 12'}
}}
{('reset_hw_ila $ila' + chr(10)) if grouped and mode == 'immediate' else ''}catch {{set_property CONTROL.TRIGGER_POSITION 16 $ila}}
{trigger_block}
{capture_block}
"""
    helpers = f"""{_CSV_VALIDATION_TCL}
proc publish_csv {{tmp dst}} {{
    # Atomic publish: viewer reads dst only; retry covers Windows share locks.
    set last_err ""
    for {{set attempt 1}} {{$attempt <= 20}} {{incr attempt}} {{
        if {{![catch {{file rename -force $tmp $dst}} err]}} {{
            return
        }}
        set last_err $err
        after 100
    }}
    error "unable to publish CSV after 20 attempts: $last_err"
}}

"""
    failure_block = (r'return -code error "CAPTURE idx=$cap_idx FAIL: stage=$stage $detail"' if grouped else
                     f'''lerr "CAPTURE idx=$cap_idx FAIL: stage=$stage $detail"
        incr consec_failures
        if {{$consec_failures >= {fuse_limit}}} {{ exit 20 }}
        after 2000''')
    group_prefix = ('GROUP=' + str(params['group_id']) + ' ') if grouped else ''
    loop = f"""set cap_idx 0
set success_count 0
set consec_failures 0
while {{1}} {{
{'    incr cap_idx' if not grouped else ''}
    set t_run 0; set t_wait 0; set t_upload 0; set t_write 0; set t_validate 0; set t_publish 0
    set t_start [clock milliseconds]
    set t_prev $t_start
    if {{[catch {{
        set stage run
        {'run_hw_ila -trigger_now $ila' if (mode == 'immediate' and force_now) else 'run_hw_ila $ila'}
        set t_run [expr {{[clock milliseconds] - $t_prev}}]; set t_prev [clock milliseconds]
        set stage wait
        # Vivado timeout is in minutes. Let the existing failure/retry path report it.
        wait_on_hw_ila -timeout 1 $ila
        set t_wait [expr {{[clock milliseconds] - $t_prev}}]; set t_prev [clock milliseconds]
        set stage upload
        set data [upload_hw_ila_data $ila]
        set t_upload [expr {{[clock milliseconds] - $t_prev}}]; set t_prev [clock milliseconds]
        set stage csv_write
        write_hw_ila_data -force -csv_file $csv_tmp $data
        set t_write [expr {{[clock milliseconds] - $t_prev}}]; set t_prev [clock milliseconds]
        set stage csv_validate
        if {{[file size $csv_tmp] < 64}} {{ error "CSV_EMPTY size=[file size $csv_tmp]" }}
        validate_csv $csv_tmp {points}{iq_args} {full_validation}
        set t_validate [expr {{[clock milliseconds] - $t_prev}}]; set t_prev [clock milliseconds]
        set stage csv_publish
        # The configured CSV is the sole durable frame store.  A separate
        # publication snapshot is intentionally not created; csv_tmp is
        # validated first and then atomically replaces csv_file below.
        if {{$publication_file ne "" && $publication_file ne $csv_file}} {{
            file copy -force $csv_tmp "$publication_file.tmp"
        }}
        publish_csv $csv_tmp $csv_file
        if {{$publication_file ne "" && $publication_file ne $csv_file}} {{
            publish_csv "$publication_file.tmp" $publication_file
        }}
        set t_publish [expr {{[clock milliseconds] - $t_prev}}]
    }} err]}} {{
        {error_detail}
        {failure_block}
    }} else {{
        set consec_failures 0
        incr success_count
        puts "ILA_SCOPE {group_prefix}EVENT=FRAME_PUBLISHED frames=$success_count attempt=$cap_idx"
        puts "ILA_SCOPE {group_prefix}TIMING frames=$success_count run=$t_run wait=$t_wait upload=$t_upload write=$t_write validate=$t_validate publish=$t_publish total=[expr {{[clock milliseconds] - $t_start}}]"
        flush stdout
        {'return' if grouped else limit_block + '        after $interval_ms'}
    }}
}}
"""
    if grouped:
        # Only the owner loops; a group call performs exactly one attempt.
        prefix = 'set cap_idx 0\nset success_count 0\nset consec_failures 0\nwhile {1} {\n'
        assert loop.startswith(prefix) and loop.endswith('}\n')
        loop = loop[len(prefix):-2]
    return bootstrap, setup, helpers, loop


def render_capture_tcl(params: dict) -> str:
    return ''.join(_capture_parts(params))
