"""Parsers and signal helpers for Multisim's SPICE command-line log and netlist report."""

from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass

SENTINEL = "__MSMCP_DONE__"


@dataclass
class CommandOutput:
    command: str
    lines: list[str]


def _undouble(lines: list[str]) -> list[str]:
    """Multisim writes every output line twice; collapse that when the pattern is exact."""
    if len(lines) % 2 == 0 and all(a == b for a, b in zip(lines[0::2], lines[1::2])):
        return lines[0::2]
    return lines


def parse_log(text: str) -> list[CommandOutput]:
    """Split a DoCommandLine log into one entry per command, with the output de-duplicated."""
    blocks: list[CommandOutput] = []
    current: list[str] | None = None
    command = ""
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.startswith("User command performed"):
            if current is not None:
                blocks.append(CommandOutput(command, _finish(current)))
            current, command = [], ""
        elif current is not None:
            if line.startswith("Command:>") and not command:
                command = line[len("Command:>"):]
            elif line == "Output from command":
                continue
            else:
                current.append(line)
    if current is not None:
        blocks.append(CommandOutput(command, _finish(current)))
    return blocks


def _finish(lines: list[str]) -> list[str]:
    # first remaining line is the echo of the command itself (written once, not doubled)
    body = _undouble(lines[1:]) if lines else []
    while body and not body[-1].strip():
        body.pop()
    return body


def is_complete(blocks: list[CommandOutput]) -> bool:
    """True once the trailing `echo` sentinel has produced its output."""
    return any(SENTINEL in b.command and any(SENTINEL in ln for ln in b.lines) for b in blocks)


def errors(blocks: list[CommandOutput]) -> list[str]:
    """Lines that SPICE reports as problems (excluding the sentinel echo)."""
    bad = re.compile(r"^(error|warning)\b|no such vector|there aren't any circuits|singular matrix|doesn't converge|no convergence", re.I)
    return [f"{b.command}: {ln.strip()}" for b in blocks for ln in b.lines if bad.search(ln.strip())]


def _row_values(tokens: list[str], ncols: int) -> list[complex | float] | None:
    """Values of one table row; a complex value is printed as `re, im` (two tokens, first ends in a comma)."""
    vals: list[complex | float] = []
    i = 0
    try:
        for _ in range(ncols):
            tok = tokens[i]
            if tok.endswith(","):
                vals.append(complex(float(tok[:-1]), float(tokens[i + 1])))
                i += 2
            else:
                vals.append(float(tok))
                i += 1
    except (ValueError, IndexError):
        return None
    return vals if i == len(tokens) else None


def parse_table(lines: list[str]) -> dict[str, list[complex | float]]:
    """Parse a SPICE `print` table (Index, scale, vectors...) into {column: values}.

    Real columns hold floats; AC results hold complex numbers. SPICE prints at most three vectors per table, so
    many vectors come as consecutive groups, each repeating every row with its own `Index scale v(a) v(b) v(c)`
    header; the scale column (time/frequency) is taken from the first group only.
    """
    data: dict[str, list[complex | float]] = {}
    current: list[str] = []
    last_header: list[str] | None = None
    group = -1
    for ln in lines:
        s = ln.strip()
        if s.startswith("Index"):
            current = s.split()[1:]
            if current != last_header:  # an identical header is just a page break inside the same group
                group += 1
                last_header = current
            for c in current:
                data.setdefault(c, [])
            continue
        if not current or not s or s.startswith("-"):
            continue
        parts = s.split()
        if not parts[0].isdigit():
            continue
        vals = _row_values(parts[1:], len(current))
        if vals is None:
            continue
        for i, (c, v) in enumerate(zip(current, vals)):
            if group > 0 and i == 0:
                continue
            data[c].append(v)
    return data


def parse_numbers(lines: list[str]) -> list[float]:
    """Numbers from a plain `print vec` listing in a DC analysis (one per line)."""
    out = []
    for ln in lines:
        try:
            out.append(float(ln.strip().split()[-1]))
        except (ValueError, IndexError):
            continue
    return out


_VEC = re.compile(r"^\s*(\S+)\s*:\s*(voltage|current|time|frequency|notype)\b")


def parse_display(lines: list[str]) -> dict[str, str]:
    """Vector names (and kinds) from SPICE `display`."""
    return {m.group(1): m.group(2) for ln in lines if (m := _VEC.match(ln))}


def parse_netlist(text: str) -> dict[str, list[str]]:
    """Parse Multisim's connectivity report into {net: ["R1.2", "U2.OUT", ...]} (ground symbols omitted)."""
    nets: dict[str, list[str]] = {}
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) != 4 or ln.startswith(("Net ", "-")):
            continue
        net, _sheet, comp, pin = parts
        if comp.lower() == "ground":
            nets.setdefault(net, [])
            continue
        nets.setdefault(net, []).append(f"{comp}.{pin}")
    return nets


def parse_bom(text: str) -> list[dict[str, str]]:
    """Parse the fixed-width BOM text report into rows of quantity/description/refdes."""
    rows = []
    for ln in text.splitlines():
        m = re.match(r"^(\d+)\s+(.+?)\s{2,}(\S.*?)(?:\s{2,}|$)", ln)
        if m:
            rows.append({"quantity": m.group(1), "description": m.group(2).strip(), "refdes": m.group(3).strip()})
    return rows


# ---------- signal analysis ----------

def _trapz(t: list[float], v: list[float]) -> float:
    return sum((t[i + 1] - t[i]) * (v[i] + v[i + 1]) / 2 for i in range(len(t) - 1))


def signal_stats(t: list[float], v: list[float]) -> dict[str, float | None]:
    """Time-weighted statistics of a (non-uniformly sampled) waveform."""
    if len(t) < 2:
        return {"min": min(v, default=None), "max": max(v, default=None)}
    span = t[-1] - t[0]
    mean = _trapz(t, v) / span if span > 0 else v[0]
    rms = math.sqrt(_trapz(t, [x * x for x in v]) / span) if span > 0 else abs(v[0])
    stats: dict[str, float | None] = {
        "min": min(v), "max": max(v), "peak_to_peak": max(v) - min(v), "mean": mean, "rms": rms,
        "final": v[-1],
    }
    stats["frequency_hz"] = estimate_frequency(t, v, mean)
    return stats


def estimate_frequency(t: list[float], v: list[float], level: float) -> float | None:
    """Mean frequency from rising crossings of `level`; None if there are fewer than 3 crossings."""
    pp = max(v) - min(v)
    if pp <= 0:
        return None
    hyst = pp * 0.05
    crossings: list[float] = []
    armed = False
    for i in range(1, len(v)):
        if v[i - 1] < level - hyst:
            armed = True
        if armed and v[i - 1] < level <= v[i]:
            frac = (level - v[i - 1]) / (v[i] - v[i - 1])
            crossings.append(t[i - 1] + frac * (t[i] - t[i - 1]))
            armed = False
    if len(crossings) < 3:
        return None
    return (len(crossings) - 1) / (crossings[-1] - crossings[0])


def resample(t: list[float], v: list[float], n: int) -> tuple[list[float], list[float]]:
    """Linear resampling onto n evenly spaced time points (returns inputs unchanged if already short)."""
    if len(t) <= n or n < 2:
        return t, v
    t0, t1 = t[0], t[-1]
    ts = [t0 + (t1 - t0) * k / (n - 1) for k in range(n)]
    vs = []
    for x in ts:
        j = bisect.bisect_right(t, x)
        if j <= 0:
            vs.append(v[0])
        elif j >= len(t):
            vs.append(v[-1])
        else:
            dt = t[j] - t[j - 1]
            vs.append(v[j - 1] if dt == 0 else v[j - 1] + (v[j] - v[j - 1]) * (x - t[j - 1]) / dt)
    return ts, vs


def sig(x: float, digits: int = 6) -> float:
    """Round to significant digits so JSON output stays compact."""
    if x == 0 or not math.isfinite(x):
        return x
    return round(x, digits - 1 - int(math.floor(math.log10(abs(x)))))
