import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp import Client, StdioServerParameters

BASE = Path(__file__).resolve().parents[2]
STRIP = BASE / "repo_strip-layout-nesting-cli/examples/input/l_bracket_blank.dxf"
LASER = BASE / "repo_dxf-laser-qa-verifier/examples/SB-180_clean.dxf"
STEP = BASE / "repo_step-brep-dfm-checker/examples/bad_zero_draft_thin_wall.step"


def test_stdio(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    params = StdioServerParameters(command=sys.executable, env={"FREECADCMD": os.environ["FREECADCMD"]},
        args=["-m", "sheetmetal_mcp.server", "--output", str(scratch),
              *[x for p in (STRIP, LASER, STEP) for x in ("--root", str(p.parent))]])

    async def exercise():
        async with Client(params) as client:
            listed = await client.list_tools()
            assert {t.name for t in listed.tools} == {"strip_layout", "laser_qa", "step_dfm", "capabilities"}

            async def call(name, **args):
                result = await client.call_tool(name, args)
                assert not result.is_error, result
                data = result.structured_content
                assert data["units"] and data["assumptions"] and "Preliminary" in data["notice"]
                return data

            assert (await call("capabilities"))["timeout_s"] == 60
            bad = await client.call_tool("laser_qa", {"path": str(tmp_path)})
            assert bad.is_error and bad.structured_content["category"] == "arguments"
            assert str(tmp_path) not in str(bad) and "Traceback" not in str(bad)
            qa = await call("laser_qa", path=str(LASER), thickness_mm=3, material="steel")
            print(json.dumps(qa, indent=2))
            assert qa["status"] == "PASS" and qa["metrics"]["pierce_count"] == 8
            layout = await call("strip_layout", path=str(STRIP), thickness_mm=3, material="S235JR")
            subprocess.run([sys.executable, "-m", "strip_layout", "optimize", str(STRIP),
                            "--thickness", "3", "--material", "S235JR", "--out-dir", str(tmp_path)],
                           check=True, capture_output=True, timeout=60)
            cli = json.loads((tmp_path / "strip_report.json").read_bytes())
            for key in ("best", "best_by_mode", "edge_mm", "bridge_mm", "outer_chord_allowance_mm"):
                assert layout[key] == cli[key]
            assert layout["assumptions"] == cli["settings"]
            step = await call("step_dfm", path=str(STEP), material="abs")
            assert step["checks"]["B-Rep"] == "PASS" and step["verdict"] == "FAIL"
            assert step["wall_mm"]["min"] == 0.45 and step["draft"]["zero"] == 8
            assert not list(scratch.iterdir())

    asyncio.run(exercise())
