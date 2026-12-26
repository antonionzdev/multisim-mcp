"""End-to-end check: start the server over stdio and exercise the tools against a real Multisim.

Usage: python scripts/selfcheck.py <circuit.ms14> [ac_circuit.ms14]
Read-only tools run on the given file; anything that edits runs on a temporary copy.
"""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent


def show(label, result, limit=1800):
    texts = [c.text for c in result.content if getattr(c, "type", "") == "text"]
    images = [c for c in result.content if getattr(c, "type", "") == "image"]
    body = "\n".join(texts)
    print(f"\n=== {label} {'[ERROR]' if result.is_error else ''}\n{body[:limit]}{' ...' if len(body) > limit else ''}")
    if images:
        print(f"(+ {len(images)} image, {len(images[0].data)} b64 chars)")


async def main(circuit: str, ac_circuit: str | None):
    work = Path(tempfile.gettempdir()) / "mstl" / "e2e"
    work.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(command=sys.executable, args=["-m", "multisim_mcp"], cwd=str(ROOT))
    failures = []
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("tools:", [t.name for t in tools.tools])

            async def call(tool, /, expect_error=False, **args):
                res = await s.call_tool(tool, args)
                show(f"{tool} {json.dumps(args)[:100]}", res)
                if res.is_error and not expect_error:
                    failures.append(tool)
                return res

            await call("multisim_open_circuit", path=circuit)
            await call("multisim_get_netlist")
            await call("multisim_list_components")
            await call("multisim_get_schematic_image")
            await call("multisim_operating_point")
            await call("multisim_transient_analysis", stop_time=20e-6, max_points=5)
            await call("multisim_run_spice", commands=["op", "display"])
            await call("multisim_run_spice", expect_error=True, commands=["shell calc"])

            copy = work / "e2e_copy.ms14"
            shutil.copyfile(circuit, copy)
            await call("multisim_open_circuit", path=str(copy))
            listed = await call("multisim_list_components", kind="resistor")
            resistors = json.loads(listed.content[0].text)["components"]
            if resistors:
                r = resistors[0]
                await call("multisim_set_component_value", name=r["name"], value=r["value"] * 2)
                await call("multisim_operating_point")

            if ac_circuit:
                acopy = work / "e2e_ac.ms14"
                shutil.copyfile(ac_circuit, acopy)
                await call("multisim_open_circuit", path=str(acopy))
                await call("multisim_ac_analysis", start_frequency=10, stop_frequency=100000, points=5, max_points=8)
    print("\nFAILED:" if failures else "\nAll calls OK", *failures)
    return bool(failures)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)))
