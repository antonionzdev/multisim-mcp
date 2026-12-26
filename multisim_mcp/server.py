"""MCP server that lets an assistant inspect and simulate circuits in NI Multisim 14.x (Windows)."""

from __future__ import annotations

import asyncio
import atexit
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Callable, Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import spice
from .bridge import MultisimError
from .session import MAX_SPICE_LINES, MultisimSession

INSTRUCTIONS = """\
Tools to read, analyse and simulate circuits in a running NI Multisim 14.x.

Workflow: multisim_open_circuit(path) first (use multisim_find_circuits to discover files; the circuit must be
saved to disk). Then multisim_get_schematic_image / multisim_get_netlist / multisim_list_components to understand
it, and multisim_operating_point / multisim_transient_analysis / multisim_ac_analysis to simulate.

Conventions:
- Nodes are the net names from the netlist ('0' is ground, others are numbers such as '5' or user labels).
  Pass them to the analysis tools exactly as multisim_get_netlist shows them.
- The Multisim automation API cannot place components or draw wires. Changes you can make are component values
  (multisim_set_component_value) and variants; anything structural has to be done by the user in Multisim.
- The server runs its own background Multisim session. It sees circuits as saved on disk (not unsaved edits in the
  user's window) and nothing it does shows up on the user's screen.
- Edits are applied to the open document but not saved until multisim_save / multisim_save_as is called.
- AC analysis needs an AC source in the circuit. A transient of an oscillator needs a start-up kick or
  use_initial_conditions, because an ideal simulation starts at the exact equilibrium point.
"""

DEFAULT_CIRCUIT_DIR = Path.home() / "Documents" / "National Instruments" / "Circuit Design Suite 14.1"

mcp = MCPServer("multisim_mcp", instructions=INSTRUCTIONS)
session = MultisimSession()
atexit.register(session.bridge.close)


def _ann(title: str, *, read_only: bool, destructive: bool = False, idempotent: bool = True) -> ToolAnnotations:
    return ToolAnnotations(title=title, readOnlyHint=read_only, destructiveHint=destructive,
                           idempotentHint=idempotent, openWorldHint=False)


async def _run(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a blocking COM call off the event loop; Multisim errors reach the client with their full message."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except MultisimError as e:
        raise ToolError(str(e)) from None


Node = Annotated[list[str] | None, Field(description="Net names to analyse, as listed by multisim_get_netlist "
                                                      "(e.g. ['1','5']). Default: every net except ground.")]


# ---------- connection & files ----------

@mcp.tool(name="multisim_connect", annotations=_ann("Connect to Multisim", read_only=False))
async def multisim_connect() -> dict[str, Any]:
    """Attach to the running Multisim (starts it if needed) and report its version. Other tools connect automatically."""
    return await _run(session.connect)


@mcp.tool(name="multisim_find_circuits", annotations=_ann("Find circuit files", read_only=True))
async def multisim_find_circuits(
    directory: Annotated[str | None, Field(description="Folder to search recursively. Default: Documents\\National Instruments\\Circuit Design Suite 14.1")] = None,
    limit: Annotated[int, Field(ge=1, le=200)] = 30,
) -> dict[str, Any]:
    """List Multisim circuit files (*.ms14 and older), most recently modified first."""
    root = Path(directory).expanduser() if directory else DEFAULT_CIRCUIT_DIR
    if not root.is_dir():
        return {"error": f"Folder not found: {root}"}
    files = sorted((p for p in root.rglob("*") if p.suffix.lower() in {".ms14", ".ms13", ".ms12", ".ms11", ".ms10"}),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return {"directory": str(root), "files": [
        {"path": str(p), "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")} for p in files[:limit]]}


@mcp.tool(name="multisim_open_circuit", annotations=_ann("Open circuit", read_only=False))
async def multisim_open_circuit(path: Annotated[str, Field(description="Full path to a saved .ms14 circuit file")]) -> dict[str, Any]:
    """Open a saved circuit file and make it the active circuit.

    The server works in its own background Multisim session, not in the user's visible window: it only sees what is
    saved on disk (unsaved edits are invisible) and its changes do not appear on screen. Ask the user to save first."""
    return await _run(session.open, path)


@mcp.tool(name="multisim_new_circuit", annotations=_ann("New circuit", read_only=False, idempotent=False))
async def multisim_new_circuit() -> dict[str, Any]:
    """Create an empty circuit in Multisim and make it active. Components must be placed by the user in Multisim."""
    return await _run(session.new)


@mcp.tool(name="multisim_get_circuit_info", annotations=_ann("Circuit info", read_only=True))
async def multisim_get_circuit_info() -> dict[str, Any]:
    """Name, file, active variant, variants and simulation state of the active circuit."""
    return await _run(session.info)


@mcp.tool(name="multisim_save", annotations=_ann("Save circuit", read_only=False, destructive=True))
async def multisim_save() -> str:
    """Save the active circuit to its file, overwriting it (includes any unsaved edits the user has made in Multisim)."""
    return await _run(session.save)


@mcp.tool(name="multisim_save_as", annotations=_ann("Save circuit as", read_only=False, destructive=True))
async def multisim_save_as(path: Annotated[str, Field(description="Destination .ms14 path; an existing file is overwritten")]) -> str:
    """Save the active circuit under a new name. Use this to keep the original untouched when experimenting."""
    return await _run(session.save_as, path)


# ---------- structure ----------

@mcp.tool(name="multisim_get_schematic_image", annotations=_ann("Schematic image", read_only=True), structured_output=False)
async def multisim_get_schematic_image(format: Literal["png", "jpg", "bmp"] = "png") -> list[Any]:
    """Return an image of the schematic. Look at it first to see how the circuit is built (values, symbols, instruments)."""
    path = await _run(session.image, format)
    data = path.read_bytes()
    path.unlink(missing_ok=True)
    return [f"Schematic of the active circuit ({len(data) // 1024} KiB {format})", Image(data=data, format=format)]


@mcp.tool(name="multisim_get_netlist", annotations=_ann("Netlist", read_only=True))
async def multisim_get_netlist(
    format: Annotated[Literal["nets", "text"], Field(description="'nets': {net: [component.pin, ...]} (compact); 'text': Multisim's own report")] = "nets",
) -> dict[str, Any]:
    """Connectivity of the circuit: which component pins join at each net. Net '0' is ground."""
    text = await _run(session.netlist_text)
    return {"nets": spice.parse_netlist(text)} if format == "nets" else {"report": text}


@mcp.tool(name="multisim_list_components", annotations=_ann("List components", read_only=True))
async def multisim_list_components(
    kind: Annotated[Literal["all", "rlc", "resistor", "capacitor", "inductor"], Field(description="Filter by type")] = "all",
) -> dict[str, Any]:
    """Reference designators with their value (R/L/C, in ohm/henry/farad) and BOM description (sources, op-amps...)."""
    return {"components": await _run(session.components, kind)}


@mcp.tool(name="multisim_get_bom", annotations=_ann("Bill of materials", read_only=True))
async def multisim_get_bom() -> dict[str, Any]:
    """Bill of materials rows (quantity, description, reference designators), virtual and real parts."""
    return {"rows": await _run(session.bom_rows)}


@mcp.tool(name="multisim_set_component_value", annotations=_ann("Set component value", read_only=False, destructive=True))
async def multisim_set_component_value(
    name: Annotated[str, Field(description="Reference designator of a resistor, capacitor or inductor, e.g. 'R3'")],
    value: Annotated[float, Field(gt=0, description="New value in SI units: ohm, farad or henry (e.g. 4.7e-9 for 4.7 nF)")],
) -> dict[str, Any]:
    """Change the value of a resistor, capacitor or inductor in the open circuit (not saved until multisim_save)."""
    previous = await _run(session.get_value, name)
    now = await _run(session.set_value, name, value)
    return {"component": name, "previous": previous, "value": now, "saved": False}


@mcp.tool(name="multisim_set_variant", annotations=_ann("Set variant", read_only=False))
async def multisim_set_variant(name: Annotated[str, Field(description="Variant name from multisim_get_circuit_info")]) -> str:
    """Switch the active circuit variant."""
    return await _run(session.set_variant, name)


# ---------- simulation ----------

@mcp.tool(name="multisim_operating_point", annotations=_ann("DC operating point", read_only=True))
async def multisim_operating_point(nodes: Node = None) -> dict[str, Any]:
    """DC operating point: voltage of each node and the current through each voltage source."""
    return await _run(session.operating_point, nodes)


@mcp.tool(name="multisim_transient_analysis", annotations=_ann("Transient analysis", read_only=True))
async def multisim_transient_analysis(
    stop_time: Annotated[float, Field(gt=0, description="End time in seconds (e.g. 5e-3)")],
    nodes: Node = None,
    start_time: Annotated[float, Field(ge=0, description="Time from which data is returned, in seconds")] = 0.0,
    step: Annotated[float | None, Field(gt=0, description="Suggested print step in seconds. Default (stop-start)/1000")] = None,
    max_step: Annotated[float | None, Field(gt=0, description="Largest internal time step in seconds. Default (stop-start)/2000; "
                                                                "lower it for high-frequency signals")] = None,
    use_initial_conditions: Annotated[bool, Field(description="Start from initial conditions instead of the DC solution")] = False,
    max_points: Annotated[int, Field(ge=2, le=1000, description="Samples returned per node (evenly resampled)")] = 100,
    include_samples: Annotated[bool, Field(description="False returns only the statistics (min, max, rms, mean, frequency...)")] = True,
) -> dict[str, Any]:
    """Time-domain simulation. Returns per-node statistics (including estimated frequency) and resampled waveforms."""
    return await _run(session.transient, stop_time, step, start_time, max_step, nodes, use_initial_conditions, max_points, include_samples)


@mcp.tool(name="multisim_ac_analysis", annotations=_ann("AC analysis", read_only=True))
async def multisim_ac_analysis(
    start_frequency: Annotated[float, Field(gt=0, description="Hz")],
    stop_frequency: Annotated[float, Field(gt=0, description="Hz")],
    nodes: Node = None,
    points: Annotated[int, Field(ge=1, le=1000, description="Points per decade/octave, or total for linear sweep")] = 20,
    sweep: Annotated[Literal["dec", "oct", "lin"], Field(description="Frequency spacing")] = "dec",
    max_points: Annotated[int, Field(ge=2, le=1000, description="Points returned per node")] = 100,
) -> dict[str, Any]:
    """Frequency response: gain (dB) and phase (degrees, unwrapped) per node, plus peak and -3 dB frequencies. Needs an AC source."""
    return await _run(session.ac, start_frequency, stop_frequency, points, sweep, nodes, max_points)


@mcp.tool(name="multisim_run_spice", annotations=_ann("Run SPICE commands", read_only=True))
async def multisim_run_spice(
    commands: Annotated[list[str], Field(min_length=1, max_length=30,
                                          description="SPICE CLI commands, e.g. ['dc V1 0 10 1', 'print v(5)']")],
    timeout: Annotated[float, Field(gt=0, le=600, description="Seconds to wait for completion")] = 120.0,
) -> dict[str, Any]:
    """Advanced: run raw commands in Multisim's SPICE command line on the active circuit and return each command's output.

    Allowed: op, tran, ac, dc, tf, noise, sens, pz, disto, print, display, let, alter, altermod, reset, destroy, meas,
    echo, show, showmod, listing, status, version, set, unset. Redirection and shell escapes are rejected.
    Net 'n' is the vector v(n). In AC, only the first `print` after the analysis works, and vdb()/vm()/vp() overwrite
    their vector, so print plain v(n) (complex) instead. Prefer the dedicated analysis tools when they fit.
    """
    blocks = await _run(session.run_spice, commands, timeout)
    out = []
    for b in blocks:
        lines = b.lines
        item: dict[str, Any] = {"command": b.command, "output": "\n".join(lines[:MAX_SPICE_LINES])}
        if len(lines) > MAX_SPICE_LINES:
            item["truncated"] = f"{len(lines) - MAX_SPICE_LINES} more lines omitted"
        out.append(item)
    return {"results": out}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
