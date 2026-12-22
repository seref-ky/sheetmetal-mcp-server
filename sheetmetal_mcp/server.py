import argparse
import asyncio
import json
import math
import os
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import stdio_server, types
from mcp.server import Server

from .guards import MAX_BYTES, TIMEOUT, Refusal, directory, execute

NOTICE = "Preliminary check only. Not a production release."
UNITS = "mm, mm2, degrees, %, kg, kg/1000 parts, g/cm3, MPa, kN, tf"
METALS = ["steel", "stainless", "aluminum"]
DESCRIPTIONS = {
    "capabilities": "Read available checks, limits and defaults before choosing a tool. No file access.",
    "strip_layout": "Compare single-row vs paired-180 feed on one closed mm DXF blank with optional holes. "
                    "S235JR only, density 7.85 g/cm3, shear 320 MPa, 5 degree sweep. "
                    "Returns pitch and width (mm), utilization (%), scrap (kg/1000) and force (kN).",
    "laser_qa": "Screen a flat mm DXF before laser cutting. Check layers, topology and minimum holes/web "
                "at one sheet thickness. No unit conversion. Returns status, length, pierces, area and mass.",
    "step_dfm": "Screen a self-contained STEP/STP solid for integrity, interference and moldability. "
                "Z pull, 1 degree draft, 1–4 mm walls. Sampling can miss features. Requires FreeCADCmd.",
}
FIX = {
    "arguments": "Use only the listed fields, material and thickness range.",
    "path": "Use an existing regular file in an allowed local directory without links.",
    "extension": "Use DXF for layout/laser or STEP/STP for solids.",
    "external": "Export one self-contained STEP without external documents.",
    "size": "Reduce the file to 16 MiB or less.",
    "timeout": "Simplify the geometry before retrying.",
    "geometry": "Check the geometry, installed dependencies and FreeCAD setup for STEP.",
    "dependency": "Set FREECADCMD to the absolute FreeCADCmd executable before startup.",
    "internal": "Check the installation and scratch directory permissions.",
}


def schema(name):
    fields = {}
    if name != "capabilities":
        materials = {"strip_layout": ["S235JR"], "laser_qa": METALS,
                     "step_dfm": METALS + ["abs", "pom", "pa66_gf30"]}
        fields = dict(path=dict(type="string", maxLength=1024,
                                description="Absolute local path under an approved root, up to 16 MiB."),
                      material=dict(type="string", enum=materials[name]))
        if name != "step_dfm":
            fields["thickness_mm"] = dict(type="number", minimum=0.1, maximum=50)
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def response(data, error=False):
    body = dict(units=UNITS, assumptions={}, notice=NOTICE) | data
    return types.CallToolResult(structuredContent=body, isError=error, content=[
        types.TextContent(type="text", text=json.dumps(body, allow_nan=False))])


def dispatch(name, args, roots, output):
    try:
        if name not in DESCRIPTIONS or not Draft202012Validator(schema(name)).is_valid(args):
            raise Refusal("arguments")
        if not math.isfinite(args.get("thickness_mm", 1)):
            raise Refusal("arguments")
        if name == "capabilities":
            return response(dict(tools=DESCRIPTIONS, max_bytes=MAX_BYTES, timeout_s=TIMEOUT,
                                 assumptions={"input": "local mm drawings; no external references",
                                              "thickness_mm": [0.1, 50]}))
        if name == "step_dfm":
            exe = Path(os.getenv("FREECADCMD", ""))
            if not exe.is_absolute() or exe.name.lower() not in ("freecadcmd.exe", "freecadcmd") or not exe.is_file():
                raise Refusal("dependency")
        return response(execute(name, args, roots, output))
    except Refusal as exc:
        category = str(exc)
    except OSError:
        category = "path"
    except Exception:
        category = "internal"
    return response(dict(category=category, retryable=category in ("timeout", "internal"),
                         change=FIX[category]), True)


async def serve(roots, output):
    lock = asyncio.Lock()

    async def listing(ctx, params):
        return types.ListToolsResult(tools=[
            types.Tool(name=k, description=v, inputSchema=schema(k)) for k, v in DESCRIPTIONS.items()])

    async def call(ctx, params):
        async with lock:
            return await asyncio.to_thread(dispatch, params.name, params.arguments or {}, roots, output)

    server = Server("sheetmetal", on_list_tools=listing, on_call_tool=call)
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", action="append", required=True)
    parser.add_argument("--output", required=True)
    opts = parser.parse_args()
    try:
        roots = [directory(r) for r in opts.root]
        output = directory(opts.output)
    except Exception:
        parser.error("Provide existing absolute local directories without links or drive roots.")
    asyncio.run(serve(roots, output))


if __name__ == "__main__":
    main()
