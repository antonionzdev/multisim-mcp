"""High-level Multisim operations built on the COM bridge and the SPICE command-line interface."""

from __future__ import annotations

import math
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from . import spice
from .bridge import ComBridge, MultisimError

# Multisim API enum values (see MSInterface type library)
COMPONENT_TYPES = {"all": 0, "rlc": 1, "resistor": 2, "capacitor": 3, "inductor": 4}
IMAGE_FORMATS = {"png": 0, "jpg": 1, "bmp": 2}
SIM_STATES = {0: "stopped", 1: "running", 2: "paused"}

# SPICE CLI commands we are willing to forward. `shell`, `source`, `write`, `cd`, `!` ... are deliberately absent:
# the CLI can run OS commands and write files, which a circuit-design assistant has no business doing.
SAFE_SPICE_COMMANDS = {
    "op", "tran", "ac", "dc", "tf", "noise", "sens", "pz", "disto", "print", "display", "let", "alter",
    "altermod", "reset", "destroy", "meas", "echo", "show", "showmod", "listing", "status", "version", "set", "unset",
}
FORBIDDEN_CHARS = re.compile(r"[>|;!`\n\r]|<")
NODE_NAME = re.compile(r"^[A-Za-z0-9_$:.#\-]+$")

MAX_SPICE_LINES = 400


def check_node(name: str) -> str:
    if not NODE_NAME.match(name):
        raise MultisimError(f"Invalid node name {name!r}: use net names as in the netlist (e.g. '5' or 'OUT').")
    return name


def check_spice_command(cmd: str) -> str:
    cmd = cmd.strip()
    if not cmd:
        raise MultisimError("Empty SPICE command.")
    if FORBIDDEN_CHARS.search(cmd):
        raise MultisimError(f"Command {cmd!r} contains a forbidden character (redirection, pipes, ';' and '!' are not allowed).")
    word = cmd.split()[0].lower()
    if word not in SAFE_SPICE_COMMANDS:
        raise MultisimError(f"SPICE command {word!r} is not allowed. Allowed: {', '.join(sorted(SAFE_SPICE_COMMANDS))}.")
    return cmd


def _num(x: float) -> str:
    return repr(float(x))


def vector(node: str) -> str:
    """SPICE vector name of a net: numbered nets are used as-is, labelled nets are stored lower-case with a '$' prefix."""
    n = node.lstrip("$")
    return n if n.isdigit() else f"${n.lower()}"


def _labels(nodes: list[str]) -> dict[str, str]:
    """Map the column header SPICE prints (e.g. 'v($col)') back to the net name the caller used."""
    return {f"v({vector(n)})": n for n in nodes}


class MultisimSession:
    """One Multisim connection plus the currently active circuit."""

    def __init__(self) -> None:
        self.bridge = ComBridge()
        self.handle: str | None = None
        self.path: str | None = None
        self.tmp = Path(tempfile.gettempdir()) / "multisim_mcp"
        self.tmp.mkdir(exist_ok=True)
        cutoff = time.time() - 3600
        for stale in self.tmp.glob("*"):
            try:
                if stale.stat().st_mtime < cutoff:
                    stale.unlink()
            except OSError:
                pass

    # ---------- plumbing ----------

    def _request(self, op: str, **fields: Any) -> dict[str, Any]:
        return self.bridge.request(op, **fields)

    def _circuit(self, kind: str, name: str, *args: Any, timeout: float = 60.0) -> Any:
        """Call/get/set on the active circuit; reopens it if the worker was restarted."""
        if self.handle is None:
            raise MultisimError("No circuit is open. Call multisim_open_circuit (or multisim_new_circuit) first.")
        for attempt in (0, 1):
            try:
                return self._request(kind, target="circuit", handle=self.handle, name=name, args=list(args), timeout=timeout)["value"]
            except MultisimError as e:
                if attempt == 0 and "Unknown circuit handle" in str(e) and self.path:
                    self.open(self.path)
                    continue
                raise MultisimError(f"{e} [Multisim says: {self.last_error()}]") from None
        raise AssertionError("unreachable")

    def last_error(self) -> str:
        try:
            return self._request("get", target="circuit", handle=self.handle, name="LastErrorMessage", args=[])["value"] or "(none)"
        except MultisimError:
            return "(unavailable)"

    # ---------- connection & circuits ----------

    def connect(self) -> dict[str, Any]:
        return self._request("connect", timeout=120)["value"]

    def disconnect(self) -> None:
        try:
            self._request("disconnect")
        finally:
            self.handle = self.path = None

    def open(self, path: str) -> dict[str, Any]:
        p = Path(path).expanduser()
        if not p.is_file():
            raise MultisimError(f"File not found: {p}. Pass the full path to a saved Multisim circuit (.ms14).")
        self.connect()
        self.handle = self._request("open", path=str(p.resolve()), timeout=120)["value"]["handle"]
        self.path = str(p.resolve())
        return self.info()

    def new(self) -> dict[str, Any]:
        self.connect()
        self.handle = self._request("new", timeout=120)["value"]["handle"]
        self.path = None
        return self.info()

    def info(self) -> dict[str, Any]:
        state = self._circuit("get", "SimulationState")
        return {
            "name": self._circuit("get", "CircuitName"),
            "file": self._circuit("get", "FileName") or None,
            "active_variant": self._circuit("get", "ActiveVariant"),
            "variants": _as_list(self._circuit("call", "EnumVariants")),
            "simulation_state": SIM_STATES.get(state, str(state)),
        }

    def set_variant(self, name: str) -> str:
        self._circuit("set", "ActiveVariant", name)
        return self._circuit("get", "ActiveVariant")

    # ---------- structure ----------

    def netlist_text(self, probes: bool = False) -> str:
        return self._circuit("call", "ReportNetlist", probes, 0, None)

    def nets(self) -> dict[str, list[str]]:
        return spice.parse_netlist(self.netlist_text())

    def bom_rows(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for real in (False, True):
            text = self._circuit("call", "ReportBOM", real, 0, None)
            rows += spice.parse_bom(text or "")
        return rows

    def components(self, kind: str = "all") -> list[dict[str, Any]]:
        names = _as_list(self._circuit("call", "EnumComponents", COMPONENT_TYPES[kind]))
        described: dict[str, str] = {}
        for row in self.bom_rows():  # virtual parts first: their description carries the value (e.g. 'DC_POWER, 12V')
            for ref in re.split(r"\s*,\s*", row["refdes"]):
                described.setdefault(ref, row["description"])
        out = []
        for name in names:
            item: dict[str, Any] = {"name": name, "description": described.get(name)}
            if name[:1].upper() in "RLC":
                try:
                    item["value"] = spice.sig(self._circuit("get", "RLCValue", name))
                except MultisimError:
                    item["value"] = None
                    item["note"] = "Value not readable through the API (e.g. potentiometer or non-ideal part); see description/schematic."
            out.append(item)
        return out

    def get_value(self, name: str) -> float:
        return self._circuit("get", "RLCValue", name)

    def set_value(self, name: str, value: float) -> float:
        if not math.isfinite(value) or value <= 0:
            raise MultisimError(f"Value must be a positive finite number, got {value}.")
        self._circuit("set", "RLCValue", name, float(value))
        return self.get_value(name)

    # ---------- files ----------

    def save(self) -> str:
        return self._circuit("call", "Save")

    def save_as(self, path: str) -> str:
        p = Path(path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return self._circuit("call", "SaveAs", str(p))

    def image(self, fmt: str = "png") -> Path:
        out = self.tmp / f"circuit_{uuid.uuid4().hex[:8]}.{fmt}"
        self._circuit("call", "GetCircuitImage", IMAGE_FORMATS[fmt], str(out))
        if not out.exists():
            raise MultisimError("Multisim did not produce the image file.")
        return out

    # ---------- SPICE simulation ----------

    def _wait_until_stopped(self, wait: float = 15.0) -> None:
        """Multisim refuses new analyses while a simulation runs. Give a finishing one time to settle, never stop it."""
        deadline = time.monotonic() + wait
        while True:
            state = self._circuit("get", "SimulationState")
            if state == 0:
                return
            if time.monotonic() > deadline:
                raise MultisimError(
                    f"Multisim's simulator is busy (state: {SIM_STATES.get(state, state)}). "
                    "Stop the running simulation in Multisim and try again.")
            time.sleep(0.5)

    def _load_simulator(self) -> None:
        """Load the active circuit into Multisim's simulator so the SPICE CLI can work on it.

        Any Do* analysis does this; calling one with a bogus output name loads the circuit and then fails
        with 'Output not found', which is the cheapest side-effect-free way to get there.
        """
        self._wait_until_stopped()
        try:
            self._circuit("call", "DoDCOperatingPoint", ["__msmcp_load__"], timeout=120)
        except MultisimError as e:
            if "Output not found" not in str(e):
                raise

    @staticmethod
    def _read_log(path: Path) -> list[spice.CommandOutput]:
        """Parse the CLI log; Multisim keeps it locked while writing, which just means 'not ready yet'."""
        try:
            return spice.parse_log(path.read_text(errors="replace")) if path.exists() else []
        except OSError:
            return []

    def run_spice(self, commands: list[str], timeout: float = 120.0) -> list[spice.CommandOutput]:
        """Run SPICE CLI commands against the active circuit and return one output block per command."""
        cmds = [check_spice_command(c) for c in commands]
        self._load_simulator()
        tag = uuid.uuid4().hex[:8]
        cmd_file, log_file = self.tmp / f"cmd_{tag}.txt", self.tmp / f"cmd_{tag}.log"
        cmd_file.write_text("\n".join(cmds + [f"echo {spice.SENTINEL}"]) + "\n", encoding="ascii")
        try:
            self._circuit("call", "DoCommandLine", str(cmd_file), str(log_file), timeout=timeout)
            deadline = time.monotonic() + timeout
            while True:
                blocks = self._read_log(log_file)
                if spice.is_complete(blocks):
                    return [b for b in blocks if spice.SENTINEL not in b.command]
                if time.monotonic() > deadline:
                    raise MultisimError(
                        f"Simulation did not finish within {timeout:.0f}s. Use a shorter stop time or a larger step, "
                        "and check Multisim for a dialog waiting for input."
                    )
                time.sleep(0.2)
        finally:
            for f in (cmd_file, log_file):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass  # Multisim may still hold the log open; stale files are purged on startup

    def _default_nodes(self) -> list[str]:
        return [n for n in self.nets() if n != "0"]

    def operating_point(self, nodes: list[str] | None = None) -> dict[str, Any]:
        nodes = [check_node(n) for n in nodes] if nodes else self._default_nodes()
        sources = [c["name"] for c in self.components() if c["name"][:1].upper() == "V"]
        cmds = ["op"] + [f"print v({vector(n)})" for n in nodes] + [f"print v{s.lower()}#branch" for s in sources]
        blocks = self.run_spice(cmds)
        problems = spice.errors(blocks)
        body = blocks[1:]
        voltages: dict[str, float | None] = {}
        for node, blk in zip(nodes, body):
            nums = spice.parse_numbers(blk.lines)
            voltages[node] = spice.sig(nums[0]) if nums else None
        currents: dict[str, float | None] = {}
        for src, blk in zip(sources, body[len(nodes):]):
            nums = spice.parse_numbers(blk.lines)
            currents[src] = spice.sig(nums[0]) if nums else None
        result: dict[str, Any] = {"node_voltages_V": voltages, "source_currents_A": currents,
                                  "note": "Source current is the SPICE branch current: positive when flowing into the + terminal "
                                          "(so a supply delivering power shows a negative value). Node '0' is ground."}
        if problems:
            result["warnings"] = problems
        return result

    def transient(self, stop: float, step: float | None = None, start: float = 0.0, max_step: float | None = None,
                  nodes: list[str] | None = None, use_initial_conditions: bool = False, max_points: int = 100,
                  include_samples: bool = True, timeout: float = 120.0) -> dict[str, Any]:
        if stop <= start:
            raise MultisimError("stop must be greater than start.")
        nodes = [check_node(n) for n in nodes] if nodes else self._default_nodes()
        span = stop - start
        step = step or span / 1000
        max_step = max_step or span / 2000
        cmd = f"tran {_num(step)} {_num(stop)} {_num(start)} {_num(max_step)}" + (" uic" if use_initial_conditions else "")
        blocks = self.run_spice([cmd, "print " + " ".join(f"v({vector(n)})" for n in nodes)], timeout=timeout)
        problems = spice.errors(blocks)
        labels = _labels(nodes)
        table = {labels.get(c, c): v for c, v in spice.parse_table(blocks[-1].lines).items()} if len(blocks) > 1 else {}
        t = table.pop("time", [])
        if not t:
            raise MultisimError("The transient analysis produced no data. " + ("; ".join(problems) or "Check the circuit for errors in Multisim."))
        signals: dict[str, Any] = {}
        for col, vals in table.items():
            v = [float(x.real) if isinstance(x, complex) else float(x) for x in vals]
            tail = int(len(t) * 0.75)
            signals[col] = {
                "stats": {k: spice.sig(x) if x is not None else None for k, x in spice.signal_stats(t, v).items()},
                "stats_last_quarter": {k: spice.sig(x) if x is not None else None
                                       for k, x in spice.signal_stats(t[tail:], v[tail:]).items()} if len(t) - tail >= 2 else None,
            }
            if include_samples:
                _, rs = spice.resample(t, v, max_points)
                signals[col]["samples"] = [spice.sig(x, 5) for x in rs]
        result: dict[str, Any] = {"raw_points": len(t), "t_start_s": t[0], "t_stop_s": t[-1], "signals": signals}
        if include_samples:
            ts, _ = spice.resample(t, [0.0] * len(t), max_points)
            result["time_s"] = [spice.sig(x, 5) for x in ts]
        if problems:
            result["warnings"] = problems
        return result

    def ac(self, start: float, stop: float, points: int = 20, sweep: str = "dec", nodes: list[str] | None = None,
           max_points: int = 100, timeout: float = 120.0) -> dict[str, Any]:
        if sweep not in ("dec", "oct", "lin"):
            raise MultisimError("sweep must be 'dec', 'oct' or 'lin'.")
        if not 0 < start < stop:
            raise MultisimError("Need 0 < start < stop frequency.")
        nodes = [check_node(n) for n in nodes] if nodes else self._default_nodes()
        # One print only: the vdb()/vm()/vp() functions overwrite the vector in place, and a second print of the
        # same vector fails. Plain v() returns complex values, from which we compute everything ourselves.
        blocks = self.run_spice([f"ac {sweep} {int(points)} {_num(start)} {_num(stop)}",
                                 "print " + " ".join(f"v({vector(n)})" for n in nodes)], timeout=timeout)
        problems = spice.errors(blocks)
        labels = _labels(nodes)
        table = {labels.get(c, c): v for c, v in spice.parse_table(blocks[-1].lines).items()} if len(blocks) > 1 else {}
        freq_col = table.pop("frequency", [])
        if not freq_col:
            raise MultisimError("The AC analysis produced no data. " + ("; ".join(problems) or
                                "The circuit needs an AC source (e.g. AC_POWER or a function generator)."))
        f = [x.real if isinstance(x, complex) else float(x) for x in freq_col]
        signals: dict[str, Any] = {}
        for col, vals in table.items():
            z = [complex(x) for x in vals]
            db = [20 * math.log10(abs(x)) if abs(x) > 0 else -math.inf for x in z]
            phase = _unwrap_degrees([math.degrees(math.atan2(x.imag, x.real)) for x in z])
            signals[col] = {**_ac_features(f, db), "magnitude_db": [], "phase_deg": []}
            idx = _pick_indices(len(f), max_points)
            signals[col]["magnitude_db"] = [spice.sig(db[i], 5) for i in idx]
            signals[col]["phase_deg"] = [spice.sig(phase[i], 5) for i in idx]
        result: dict[str, Any] = {
            "frequency_hz": [spice.sig(f[i], 5) for i in _pick_indices(len(f), max_points)],
            "signals": signals,
            "note": "Magnitudes are relative to the AC source amplitude in the circuit (an AC source of 1 V gives gain directly).",
        }
        if problems:
            result["warnings"] = problems
        return result


# ---------- helpers ----------

def _as_list(v: Any) -> list[Any]:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _pick_indices(n: int, k: int) -> list[int]:
    if n <= k:
        return list(range(n))
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def _unwrap_degrees(ph: list[float]) -> list[float]:
    out: list[float] = []
    offset = 0.0
    for i, p in enumerate(ph):
        if i and p + offset - out[-1] > 180:
            offset -= 360
        elif i and p + offset - out[-1] < -180:
            offset += 360
        out.append(p + offset)
    return out


def _crossing(f: list[float], db: list[float], level: float) -> float | None:
    """First frequency where the response falls through `level` dB (log-frequency interpolation)."""
    for i in range(1, len(f)):
        if db[i - 1] >= level > db[i]:
            frac = (db[i - 1] - level) / (db[i - 1] - db[i])
            return 10 ** (math.log10(f[i - 1]) + frac * (math.log10(f[i]) - math.log10(f[i - 1])))
    return None


def _ac_features(f: list[float], db: list[float]) -> dict[str, Any]:
    finite = [x for x in db if math.isfinite(x)]
    if not finite:
        return {}
    peak = max(finite)
    peak_f = f[db.index(peak)]
    first = db[0]
    return {
        "gain_at_start_db": spice.sig(first, 5),
        "peak_db": spice.sig(peak, 5),
        "peak_frequency_hz": spice.sig(peak_f, 5),
        "minus3db_below_start_hz": _sig_or_none(_crossing(f, db, first - 3)),
        "minus3db_below_peak_hz": _sig_or_none(_crossing(f[db.index(peak):], db[db.index(peak):], peak - 3)),
    }


def _sig_or_none(x: float | None) -> float | None:
    return None if x is None else spice.sig(x, 5)
