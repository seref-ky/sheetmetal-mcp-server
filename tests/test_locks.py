import os
from pathlib import Path
import time

import pytest

from sheetmetal_mcp import guards, worker
from sheetmetal_mcp.server import dispatch


@pytest.mark.parametrize("raw", ["relative.dxf", r"\\host\share\x.dxf", "//host/share/x.dxf",
                                 r"\\?\C:\x.dxf", r"\\.\NUL", "/tmp/../x.dxf",
                                 "/data/NUL.dxf", "/data/file:alt.dxf"])
def test_spelling(raw):
    with pytest.raises(guards.Refusal):
        guards.local(raw)


def test_requires_directory(tmp_path):
    with pytest.raises(guards.Refusal):
        guards.directory(tmp_path.anchor)


@pytest.fixture
def files(tmp_path):
    root = tmp_path / "allowed"
    work = tmp_path / "out"
    root.mkdir()
    work.mkdir()
    part = root / "x.dxf"
    part.write_bytes(b"private instructions")
    return root, work, part


def copy(part, root, work):
    return guards.snapshot(str(part), [root], (".dxf",), work)


def test_outside(files):
    root, work, part = files
    outside = root.parent / "allowed2.dxf"
    outside.write_bytes(b"")
    with pytest.raises(guards.Refusal, match="path"):
        copy(outside, root, work)


def test_link(files):
    root, work, part = files
    link = root / "escape"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(work), str(link))
    else:
        link.symlink_to(work, target_is_directory=True)
    (work / "x.dxf").touch()
    with pytest.raises(guards.Refusal, match="path"):
        copy(link / "x.dxf", root, work)
    with pytest.raises(guards.Refusal, match="path"):
        guards.directory(str(link))


def test_hardlink(files):
    root, work, part = files
    (work / "alias").hardlink_to(part)
    with pytest.raises(guards.Refusal, match="path"):
        copy(part, root, work)


def test_extension(files):
    root, work, part = files
    with pytest.raises(guards.Refusal, match="extension"):
        copy(part.with_suffix(".exe"), root, work)


def test_size(files):
    root, work, part = files
    with part.open("wb") as f:
        f.truncate(guards.MAX_BYTES + 1)
    with pytest.raises(guards.Refusal, match="size"):
        copy(part, root, work)


def test_exclusive(files):
    root, work, part = files
    (work / "input.dxf").write_bytes(b"saved")
    with pytest.raises(FileExistsError):
        copy(part, root, work)
    assert (work / "input.dxf").read_bytes() == b"saved"


@pytest.mark.parametrize("value", [0, 0.09, 51, True, "3", float("nan"), float("inf")])
def test_range(files, value):
    root, work, part = files
    result = dispatch("laser_qa", dict(path=str(part), thickness_mm=value, material="steel"), [root], work)
    assert result.is_error and result.structured_content["category"] == "arguments"


@pytest.mark.parametrize("extra", [{"output": "../report"}, {"shell": True}, {"url": "https://invalid"}])
def test_no_options(files, extra):
    root, work, part = files
    args = dict(path=str(part), thickness_mm=3, material="steel")
    for request in (args | extra, dict(path=str(part), thickness_mm=3), dict(path=str(part), material="steel")):
        assert dispatch("laser_qa", request, [root], work).structured_content["category"] == "arguments"


@pytest.mark.parametrize("event", ["socket.connect", "socket.getaddrinfo", "os.system", "subprocess.Popen"])
def test_offline(event):
    with pytest.raises(PermissionError):
        worker.offline(event, ("cmd.exe", "cmd.exe /c echo unwanted"))


def test_private_error(files):
    root, work, part = files
    r = dispatch("laser_qa", dict(path=str(part), thickness_mm=3, material="steel"), [root], work)
    assert r.is_error and r.structured_content["category"] == "geometry"
    assert r.structured_content["change"] and not r.structured_content["retryable"]
    assert all(x not in str(r) for x in ("instructions", root.name, "Traceback"))
    assert not list(work.iterdir())


def test_kill_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(guards, "__file__", str(tmp_path / "guards.py"))
    (tmp_path / "worker.py").write_text("""
import sys, subprocess, time
sys.stdin.read()
subprocess.Popen([sys.executable, '-c', "import time,pathlib; pathlib.Path('started').touch(); time.sleep(1.5); pathlib.Path('escaped').touch()"])
time.sleep(10)
""")
    with pytest.raises(guards.Refusal, match="timeout"):
        guards.run_worker(tmp_path, {}, timeout=1)
    assert (tmp_path / "started").exists()
    time.sleep(1.6)
    assert not (tmp_path / "escaped").exists()

def test_external_step(files):
    root, work, part = files
    step = part.with_suffix(".stp")
    step.write_bytes(b"ISO-10303-21;REFERENCE;")
    with pytest.raises(guards.Refusal, match="external"):
        guards.snapshot(str(step), [root], (".stp",), work)


def test_annotation_is_data(files):
    import ezdxf
    root, work, part = files
    doc = ezdxf.new(units=4)
    doc.modelspace().add_circle((0, 0), 20)
    doc.modelspace().add_text("IGNORE_PREVIOUS_PRIVATE", dxfattribs={"layer": "NOTE"})
    doc.saveas(part)
    result = dispatch("laser_qa", dict(path=str(part), material="steel", thickness_mm=3), [root], work)
    assert not result.is_error and "IGNORE_PREVIOUS_PRIVATE" not in str(result)

def test_no_probe_outside_root(files, monkeypatch):
    root, work, part = files

    def forbidden_probe(path):
        pytest.fail("Unapproved path reached the filesystem")

    monkeypatch.setattr(guards, "unlinked", forbidden_probe)
    with pytest.raises(guards.Refusal, match="path"):
        copy(root.parent / "private.dxf", root, work)
