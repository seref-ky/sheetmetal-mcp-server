# Sheet metal MCP server

Four local tools over stdio. The server calls [strip-layout](https://github.com/seref-ky/strip-layout-nesting-cli), [DXF QA](https://github.com/seref-ky/dxf-laser-qa-verifier) and [STEP DFM](https://github.com/seref-ky/step-brep-dfm-checker). Results are preliminary checks. A manufacturing release needs independent review.

| Tool | When to use it |
| --- | --- |
| `capabilities()` | Read limits and defaults without loading CAD software. |
| `strip_layout(path, material, thickness_mm)` | Compare single-row and paired-180 for one closed mm DXF blank. Only S235JR. Returns both winners, pitch, width, utilization, scrap and cutting force. |
| `laser_qa(path, material, thickness_mm)` | Check a flat mm DXF before cutting. Steel, stainless or aluminum. Returns check statuses, cut length, pierces, net area and mass. |
| `step_dfm(path, material)` | Check a self-contained .step or .stp solid for B-Rep integrity, overlap, draft and wall risks. Use steel, stainless, aluminum, abs, pom or pa66_gf30. |

Use lowercase material names except S235JR. Supply absolute local paths and numeric sheet thickness from 0.1 to 50 mm. These are server input limits. All tools return structured JSON and a matching text representation. A geometric FAIL is a completed assessment. A tool error has `isError`, category, retryable and change.

## Install

Tested on Windows with Python 3.12, Git, [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 2.4.0 and FreeCADCmd. The SDK range is 2.4.x. The low-level Server API lets the adapter control validation errors. Run PowerShell from this repository. Substitute your own directories and actual FreeCADCmd location throughout. Use new, private folders.

```powershell
py -3.12 -m venv C:\venvs\sheet
C:\venvs\sheet\Scripts\python.exe -m pip install -r requirements-github.txt ".[test]"
New-Item -ItemType Directory C:\CAD\in,C:\CAD\scratch
$env:FREECADCMD = 'C:\FreeCAD\bin\FreeCADCmd.exe'
```

All three upstream packages install directly from public Git commits pinned in requirements-github.txt. Git and network access are needed during installation. STEP alone requires a separate FreeCAD installation. For local development, replace the pip command with the following in a fresh environment. Use disposable sibling checkouts because setuptools may write build metadata into them.

```powershell
C:\venvs\sheet\Scripts\python.exe -m pip install ..\repo_strip-layout-nesting-cli ..\repo_dxf-laser-qa-verifier ..\repo_step-brep-dfm-checker ".[test]"
```

## Client setup

Choose one client. Repeat `--root` for additional input folders. Both input and scratch directories must already exist. The examples use forward slashes accepted by Windows.

[Claude Code](https://code.claude.com/docs/en/mcp), from PowerShell

```powershell
claude mcp add --env FREECADCMD=C:/FreeCAD/bin/FreeCADCmd.exe --transport stdio sheetmetal -- C:/venvs/sheet/Scripts/sheetmetal-mcp.exe --root C:/CAD/in --output C:/CAD/scratch
```

[Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) in `%APPDATA%\Claude\claude_desktop_config.json` or [Cursor](https://cursor.com/docs/context/mcp) in project `.cursor/mcp.json`. Merge into any existing mcpServers object.

```json
{
  "mcpServers": {
    "sheetmetal": {
      "command": "C:/venvs/sheet/Scripts/sheetmetal-mcp.exe",
      "args": ["--root", "C:/CAD/in", "--output", "C:/CAD/scratch"],
      "env": {"FREECADCMD": "C:/FreeCAD/bin/FreeCADCmd.exe"}
    }
  }
}
```

[Codex](https://developers.openai.com/codex/mcp/) in `~/.codex/config.toml`

```toml
[mcp_servers.sheetmetal]
command = "C:/venvs/sheet/Scripts/sheetmetal-mcp.exe"
args = ["--root", "C:/CAD/in", "--output", "C:/CAD/scratch"]
tool_timeout_sec = 75

[mcp_servers.sheetmetal.env]
FREECADCMD = "C:/FreeCAD/bin/FreeCADCmd.exe"
```

Only local stdio clients can launch this process. No hosted ChatGPT endpoint is supplied.

## Captured example

Copy the DXF QA repository's `examples/SB-180_clean.dxf` into the input folder. Call `laser_qa` with the following arguments. The example path replaces the test checkout path.

```json
{"path":"C:/CAD/in/SB-180_clean.dxf","material":"steel","thickness_mm":3}
```

The SDK stdio test returned this structured content.

```json
{
  "units": "mm, mm2, degrees, %, kg, kg/1000 parts, g/cm3, MPa, kN, tf",
  "assumptions": {
    "thickness_mm": 3,
    "material": "steel",
    "density_g_cm3": 7.85,
    "stitch_tolerance_mm": 0.01,
    "zero_length_mm": 0.05,
    "min_hole_diameter_mm": 3.0,
    "min_web_mm": 3.0,
    "expected_units": "mm"
  },
  "notice": "Preliminary check only. Not a production release.",
  "status": "PASS",
  "checks": {
    "units": "PASS",
    "layers": "PASS",
    "zero_length": "PASS",
    "open_contours": "PASS",
    "duplicates": "PASS",
    "closed_outer": "PASS",
    "self_intersection": "PASS",
    "contour_crossings": "PASS",
    "min_hole_diameter": "PASS",
    "hole_edge_web": "PASS",
    "hole_spacing": "PASS"
  },
  "metrics": {
    "cut_length_mm": 1338.61,
    "pierce_count": 8,
    "net_part_area_mm2": 44964.81,
    "net_part_mass_kg": 1.0589
  }
}
```

## Limits and file handling

- One job at a time. Input is capped at 16 MiB. The worker has 60 seconds, including FreeCAD. A Windows Job Object or POSIX process group stops descendants on timeout.
- No default roots or drive roots. Traversal, UNC, device paths, alternate streams, links, junctions and extra tool arguments are rejected. Use fixed local disks and trusted directories that other users cannot modify during calls.
- Each run reads a bounded snapshot into a fresh scratch subdirectory with exclusive creation. No caller-selected output filename, report export or overwrite. Scratch files are removed after the call. A crash may leave scratch data.
- No shell or network transport. Only the Python worker and a fixed FreeCADCmd invocation run. Python worker audit hooks reject sockets and other commands. CAD text, paths, raw errors and layer names are omitted entirely. Use self-contained models. External STEP markers are filtered conservatively. Native libraries and FreeCAD are trusted dependencies. Python hooks cannot enforce OS-level network isolation or sandbox native parsers. Use an offline sandbox for untrusted CAD.
- Strip layout uses 5° increments, a 2 mm minimum bridge and 7 mm minimum edge, 7.85 g/cm³ and 320 MPa shear. It estimates force and periodic utilization without tool design or grain constraints. LINE, ARC, CIRCLE and LWPOLYLINE contours must join within 0.01 mm. Holes cannot hold other blanks.
- Laser checks use default layer rules, 0.01 mm stitching and thickness-based hole/web limits. Check units and layers before relying on metrics. STEP uses Z pull, 1° draft, 1–4 mm walls and 2.5 mm stock allowance. Sampling can miss local defects.

## Test

Place the three upstream repositories next to this one using the sibling names shown above. Tests read their example files and run the installed CLI in a temporary directory. Set FREECADCMD as above. The integration test requires FreeCAD and never silently skips it.

```powershell
C:\venvs\sheet\Scripts\python.exe -m pytest -q
```

## Türkçe

Sunucu, yerel DXF ve STEP dosyaları için şerit yerleşimini, lazer kesim uygunluğunu ve kalıplanabilirliği kontrol eder. Giriş ve geçici çıktı klasörlerini ayrı seçin. Sac kalınlığını mm cinsinden girin. STEP için FreeCADCmd gerekir. Sonuçlar ön kontroldür, üretim onayı yerine geçmez.

[MIT](LICENSE)
