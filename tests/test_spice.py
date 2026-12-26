import math

import pytest

from multisim_mcp import spice
from multisim_mcp.session import MultisimError, check_node, check_spice_command


def doubled(lines):
    """Multisim writes each output line twice."""
    return [ln for ln in lines for _ in (0, 1)]


def log(*blocks):
    out = []
    for cmd, lines in blocks:
        out += ["User command performed   (lunes, 26 de octubre de 2026, 10:42:33)", f"Command:>{cmd}",
                "Output from command", cmd, *doubled(lines)]
    return "\n".join(out)


def test_parse_log_splits_blocks_and_undoubles():
    text = log(("op", []), ("print v(1) v(3)", ["-1.19607e-004", "-1.08426e-004"]))
    blocks = spice.parse_log(text)
    assert [b.command for b in blocks] == ["op", "print v(1) v(3)"]
    assert blocks[1].lines == ["-1.19607e-004", "-1.08426e-004"]
    assert spice.parse_numbers(blocks[1].lines) == [-1.19607e-4, -1.08426e-4]


def test_equal_consecutive_values_survive_undoubling():
    blocks = spice.parse_log(log(("print v(1) v(2)", ["1.0e+000", "1.0e+000"])))
    assert spice.parse_numbers(blocks[0].lines) == [1.0, 1.0]


def test_sentinel_detection():
    partial = spice.parse_log(log(("op", [])))
    assert not spice.is_complete(partial)
    done = spice.parse_log(log(("op", []), (f"echo {spice.SENTINEL}", [spice.SENTINEL])))
    assert spice.is_complete(done)


def test_errors_are_reported():
    blocks = spice.parse_log(log(("print v(9)", ["No such vector v($9)."])))
    assert spice.errors(blocks) == ["print v(9): No such vector v($9)."]


TRAN = [
    "                                 ** Design1 **",
    "Index   time            v(5)            v(2)            ",
    "--------------------------------------------------------------------------------",
    "0\t0.000000e+000\t1.000000e+000\t0.000000e+000\t",
    "1\t1.000000e-003\t2.000000e+000\t0.000000e+000\t",
    "Index   time            v(5)            v(2)            ",
    "2\t2.000000e-003\t1.000000e+000\t0.000000e+000\t",
]


def test_parse_table_real_with_repeated_headers():
    table = spice.parse_table(TRAN)
    assert table["time"] == [0.0, 1e-3, 2e-3]
    assert table["v(5)"] == [1.0, 2.0, 1.0]


def test_parse_table_vector_groups_do_not_mix():
    """Four vectors print as two groups of columns; each group repeats the rows."""
    lines = [
        "Index   time            v(1)            v(2)            v(3)            ",
        "0\t0.0e+000\t1.0e+000\t2.0e+000\t3.0e+000\t",
        "1\t1.0e-003\t1.1e+000\t2.1e+000\t3.1e+000\t",
        "Index   time            v(4)            ",
        "0\t0.0e+000\t-12.0e+000\t",
        "1\t1.0e-003\t-12.1e+000\t",
    ]
    table = spice.parse_table(lines)
    assert table == {"time": [0.0, 1e-3], "v(1)": [1.0, 1.1], "v(2)": [2.0, 2.1], "v(3)": [3.0, 3.1], "v(4)": [-12.0, -12.1]}


def test_parse_table_equal_width_groups_do_not_mix():
    """Regression: a second group with the same width as the first must not be appended to the first group's columns."""
    lines = [
        "Index   time            v(1)            v(2)            v(3)            ",
        "0\t0.0\t1.0\t2.0\t3.0\t",
        "Index   time            v(4)            v(5)            v(6)            ",
        "0\t0.0\t-12.0\t-13.0\t-14.0\t",
    ]
    table = spice.parse_table(lines)
    assert table["v(1)"] == [1.0] and table["v(4)"] == [-12.0] and len(table["time"]) == 1


def test_parse_table_complex_columns():
    lines = ["Index   frequency                       v(2)            ",
             "0\t1.000000e+001,\t0.000000e+000\t9.0e-001,\t-1.0e-001"]
    table = spice.parse_table(lines)
    assert table["frequency"] == [complex(10, 0)]
    assert table["v(2)"] == [complex(0.9, -0.1)]


def test_parse_display():
    names = spice.parse_display(["    $1                  : voltage, real, 1 long", "    vv1#branch          : current, real, 1 long",
                                 "    time                : time, real, 29 long [default scale]"])
    assert names == {"$1": "voltage", "vv1#branch": "current", "time": "time"}


NETLIST = """Netlist Report (From Document: Design1)
-----------------------------------------------------------------------
Net                Sheet           Component               Pin
-----------------------------------------------------------------------
0                  Design1         C1                      2
0                  Design1         Ground                  1
1                  Design1         C1                      1
1                  Design1         U2                      IN+
"""


def test_parse_netlist():
    assert spice.parse_netlist(NETLIST) == {"0": ["C1.2"], "1": ["C1.1", "U2.IN+"]}


def test_parse_bom():
    text = "Quantity Description                     RefDes          Package\n" \
           "2        CAPACITOR, 100nF                C1, C2                                     \n" \
           "2        DC_POWER, 12V                   V1, V2          Generic"
    assert spice.parse_bom(text) == [
        {"quantity": "2", "description": "CAPACITOR, 100nF", "refdes": "C1, C2"},
        {"quantity": "2", "description": "DC_POWER, 12V", "refdes": "V1, V2"}]


def test_signal_stats_sine():
    f, n = 1000.0, 4000
    t = [i / (f * 50) for i in range(n)]
    v = [2.5 + 3 * math.sin(2 * math.pi * f * x) for x in t]
    s = spice.signal_stats(t, v)
    assert s["max"] == pytest.approx(5.5, abs=0.01)
    assert s["mean"] == pytest.approx(2.5, abs=0.02)
    assert s["rms"] == pytest.approx(math.sqrt(2.5**2 + 3**2 / 2), rel=0.01)
    assert s["frequency_hz"] == pytest.approx(f, rel=0.01)


def test_frequency_none_for_flat_signal():
    assert spice.estimate_frequency([0, 1, 2], [1, 1, 1], 1) is None


def test_resample_endpoints_and_length():
    t = [0, 1, 3, 10, 20]
    v = [0, 1, 3, 10, 20]
    ts, vs = spice.resample(t, v, 3)
    assert ts == [0, 10, 20] and vs == pytest.approx(ts)
    assert spice.resample(t, v, 10) == (t, v)


@pytest.mark.parametrize("cmd", ["shell calc", "print v(1) > c:\\x.txt", "op; shell dir", "source evil.cir", "write out.raw", "!dir"])
def test_forbidden_spice_commands(cmd):
    with pytest.raises(MultisimError):
        check_spice_command(cmd)


@pytest.mark.parametrize("cmd", ["op", "tran 1u 1m", "print v(5) v(2)", "ac dec 10 1 1meg", "dc V1 0 10 1", "print vv1#branch"])
def test_allowed_spice_commands(cmd):
    assert check_spice_command(cmd) == cmd


def test_vector_names_and_labels():
    from multisim_mcp.session import _labels, vector
    assert [vector(n) for n in ("5", "$5", "col", "OUT", "$Base")] == ["5", "5", "$col", "$out", "$base"]
    assert _labels(["5", "col"]) == {"v(5)": "5", "v($col)": "col"}


@pytest.mark.parametrize("node", ["5", "OUT", "$5", "n1:x", "a-b"])
def test_valid_nodes(node):
    assert check_node(node) == node


@pytest.mark.parametrize("node", ["5) ; shell", "a b", "v(1)", "", "x>y"])
def test_invalid_nodes(node):
    with pytest.raises(MultisimError):
        check_node(node)
