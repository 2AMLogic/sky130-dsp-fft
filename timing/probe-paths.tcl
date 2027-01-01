set libdir $::env(OPENROAD_FFT_PROBE_LIBDIR)
read_liberty [file join $libdir lib sky130_fd_sc_hd__$::env(OPENROAD_FFT_PROBE_CORNER).lib]
read_lef [file join $libdir techlef sky130_fd_sc_hd__nom.tlef]
read_lef [file join $libdir lef sky130_fd_sc_hd.lef]
read_verilog $::env(OPENROAD_FFT_PROBE_NETLIST)
link_design fft256_stream
set_cmd_units -time ns -capacitance pF
create_clock -name clk -period 20.0 [get_ports clk]
set detail $::env(OPENROAD_FFT_PROBE_DETAIL)

proc under {pins pattern} {
    set out {}
    foreach pin $pins {
        if {[string match $pattern [get_full_name $pin]]} { lappend out $pin }
    }
    return $out
}

proc describe {pe} {
    return "[format %.3f [expr {[$pe slack] * 1e9}]]\t[get_full_name [get_property $pe startpoint]]\t[get_full_name [get_property $pe endpoint]]"
}

set data {}
set enable {}
foreach pin [all_registers -data_pins] {
    if {[regexp {/DE$} [get_full_name $pin]]} { lappend enable $pin } else { lappend data $pin }
}
foreach {label endpoints} [list \
        enable $enable \
        reorder_data [under $data u_core/u_ro/*] \
        datapath [concat [under $data u_core/u_m*/*] [under $data u_core/u_s*/*]]] {
    if {![llength $endpoints]} {
        puts "PROBE_PATH\t$label\t0\tno_path\t\t"
        continue
    }
    set paths [find_timing_paths -path_delay max -to $endpoints -group_path_count 1 -endpoint_path_count 1]
    set pe [lindex $paths 0]
    puts "PROBE_PATH\t$label\t[llength $endpoints]\t[describe $pe]"
    if {$detail} {
        puts "PROBE_FULL_BEGIN\t$label"
        report_checks -path_delay max -to $endpoints -fields {cap fanout slew} -format full_clock_expanded -digits 3 -group_path_count 1 -endpoint_path_count 1
        puts "PROBE_FULL_END\t$label"
    }
}
# Per-instance view of the datapath (PROBE_BLOCKS=1): the worst path into
# each stage, and into each consecutive register stage of each multiplier,
# the first of them from the sample counter behind the twiddle address
# logic. The endpoints of one register stage are the startpoints of the
# next, so a multiplier shows as many stages as it has register levels.
if {$::env(OPENROAD_FFT_PROBE_BLOCKS)} {
    # Include all startpoints into each multiplier. Its stage breakdown below
    # follows the twiddle input and can miss a path from a butterfly operand.
    foreach inst {u_s0 u_s1 u_s2 u_s3 u_s4 u_s5 u_s6 u_s7 u_m1 u_m3 u_m5} {
        set endpoints [under $data u_core/$inst/*]
        if {![llength $endpoints]} { continue }
        set paths [find_timing_paths -path_delay max -to $endpoints -group_path_count 1]
        puts "PROBE_BLOCK\t$inst\t[describe [lindex $paths 0]]"
    }
    set counter [get_pins u_core/_*_/Q]
    foreach inst {u_m1 u_m3 u_m5} {
        set endpoints [under $data u_core/$inst/*]
        set from $counter
        for {set stage 1} {$stage <= 4} {incr stage} {
            set paths [find_timing_paths -path_delay max -from $from -to $endpoints -group_path_count 10000 -endpoint_path_count 1]
            if {![llength $paths]} { break }
            puts "PROBE_STAGE\t$inst\t$stage\t[describe [lindex $paths 0]]"
            set from {}
            foreach pe $paths {
                set d [get_full_name [get_property $pe endpoint]]
                lappend from [get_pins "[string range $d 0 end-1]Q"]
            }
        }
    }
}
# Worst setup path through each named pin (PROBE_THROUGH), whatever class its
# endpoint is in: the `enable` class above is every DE pin, so its worst path
# need not be the one through the gate that forms `en`.
foreach name $::env(OPENROAD_FFT_PROBE_THROUGH) {
    set paths [find_timing_paths -path_delay max -through [get_pins $name] -group_path_count 1 -endpoint_path_count 1]
    if {![llength $paths]} {
        puts "PROBE_THROUGH\t$name\tno_path\t\t"
        continue
    }
    puts "PROBE_THROUGH\t$name\t[describe [lindex $paths 0]]"
    if {$detail} {
        puts "PROBE_FULL_BEGIN\tthrough $name"
        report_checks -path_delay max -through [get_pins $name] -fields {cap fanout slew} -format full_clock_expanded -digits 3 -group_path_count 1 -endpoint_path_count 1
        puts "PROBE_FULL_END\tthrough $name"
    }
}
puts "PROBE_CAP_BEGIN"
report_check_types -max_capacitance -violators -format end
puts "PROBE_CAP_END"
