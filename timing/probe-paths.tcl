set libdir $::env(FFT_PROBE_LIBDIR)
read_liberty [file join $libdir lib sky130_fd_sc_hd__$::env(FFT_PROBE_CORNER).lib]
read_lef [file join $libdir techlef sky130_fd_sc_hd__nom.tlef]
read_lef [file join $libdir lef sky130_fd_sc_hd.lef]
read_verilog $::env(FFT_PROBE_NETLIST)
link_design fft256_stream
set_cmd_units -time ns -capacitance pF
create_clock -name clk -period 20.0 [get_ports clk]
set detail $::env(FFT_PROBE_DETAIL)

proc under {pins pattern} {
    set out {}
    foreach pin $pins {
        if {[string match $pattern [get_full_name $pin]]} { lappend out $pin }
    }
    return $out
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
    puts "PROBE_PATH\t$label\t[llength $endpoints]\t[format %.3f [expr {[$pe slack] * 1e9}]]\t[get_full_name [get_property $pe startpoint]]\t[get_full_name [get_property $pe endpoint]]"
    if {$detail} {
        puts "PROBE_FULL_BEGIN\t$label"
        report_checks -path_delay max -to $endpoints -fields {cap fanout slew} -format full_clock_expanded -digits 3 -group_path_count 1 -endpoint_path_count 1
        puts "PROBE_FULL_END\t$label"
    }
}
puts "PROBE_CAP_BEGIN"
report_check_types -max_capacitance -violators -format end
puts "PROBE_CAP_END"
