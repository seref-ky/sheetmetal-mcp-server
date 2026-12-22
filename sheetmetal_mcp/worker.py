"""One isolated process per analysis. No MCP or model-controlled command lines."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def offline(event, args):
    if event.startswith(("socket.", "os.system", "os.spawn")):
        raise PermissionError
    if event != "subprocess.Popen":
        return
    allowed = [os.getenv("FREECADCMD", ""), "occ_worker.py"]
    if args[1] != (subprocess.list2cmdline(allowed) if os.name == "nt" else allowed):
        raise PermissionError


def select(data, *keys):
    return {key: data[key] for key in keys if key in data}


def compute(tool, path, material, thickness_mm=None):
    if tool == "strip_layout":
        from strip_layout.geometry import load_blank
        from strip_layout.optimizer import Settings, optimize
        settings = Settings(thickness=thickness_mm, material=material)
        r = optimize(load_blank(Path(path)), settings)
        return dict(assumptions=r["settings"], **select(
            r, "bridge_mm", "edge_mm", "outer_chord_allowance_mm", "best", "best_by_mode"))
    if tool == "laser_qa":
        from dxf_qa import Config, analyze
        r = analyze(path, Config(thickness=thickness_mm, material=material)).report
        return dict(assumptions=r["parameters"], status=r["summary"]["status"],
                    checks={c["id"]: c["status"] for c in r["checks"]},
                    metrics=select(r["metrics"], "cut_length_mm", "pierce_count",
                                   "net_part_area_mm2", "net_part_mass_kg"))
    from step_dfm import report
    exe = os.environ["FREECADCMD"]
    shutil.copyfile(Path(report.__file__).with_name("occ_worker.py"), "occ_worker.py")
    env = dict(os.environ, STEP_INPUT=str(Path(path).absolute()),
               STEP_OUTPUT=os.getcwd(), STEP_AXIS="Z")
    subprocess.run([exe, "occ_worker.py"], env=env, check=True, stdin=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    r = report.analyze(json.loads(Path("metrics.json").read_bytes()), material)
    return dict(assumptions=select(r, "material", "density_g_cm3", "pull_axis",
                                   "allowance_mm", "min_draft_deg", "wall_limits_mm"),
                **select(r, "checks", "verdict", "solids", "bbox_mm", "draft", "wall_mm"))


if __name__ == "__main__":
    sys.addaudithook(offline)
    result = compute(**json.load(sys.stdin.buffer))
    with open("result.json", "x", encoding="utf8") as stream:
        json.dump(result, stream, allow_nan=False)
