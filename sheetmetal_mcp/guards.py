import json
import os
from pathlib import Path, PureWindowsPath
import signal
import stat
import subprocess
import sys
import tempfile

MAX_BYTES = 16 * 1024**2
TIMEOUT = 60


class Refusal(Exception):
    pass


def local(raw):
    win = PureWindowsPath(raw)
    if (not Path(raw).is_absolute() or raw.replace("\\", "/").startswith("//")
            or ".." in win.parts or ":" in raw[len(win.drive):]
            or any(p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
                   for p in win.parts[1:])):
        raise Refusal("path")
    path = Path(raw)
    if os.name == "nt":
        import win32file
        if win32file.GetDriveType(path.anchor) != 3:
            raise Refusal("path")
    return path


def unlinked(path):
    for part in [*reversed(path.parents), path]:
        info = part.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise Refusal("path")
    return path.resolve(strict=True)


def directory(raw):
    path = unlinked(local(raw))
    if not path.is_dir() or path == path.parent:
        raise Refusal("path")
    return path


def snapshot(raw, roots, extensions, work):
    path = local(raw)
    if path.suffix.lower() not in extensions:
        raise Refusal("extension")
    if not any(path.is_relative_to(root) for root in roots):
        raise Refusal("path")
    source = unlinked(path)
    if not any(source.is_relative_to(root) for root in roots) or not source.is_file():
        raise Refusal("path")
    with source.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Refusal("path")
        if os.name == "nt":
            import msvcrt
            import win32file
            final = win32file.GetFinalPathNameByHandle(msvcrt.get_osfhandle(stream.fileno()), 0)
            if final.removeprefix("\\\\?\\") != str(source):
                raise Refusal("path")
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Refusal("size")
    if source.suffix.lower() in (".step", ".stp"):
        # Reject multi-file exchange and external document references.
        upper = data.upper()
        if any(token in upper for token in (b"REFERENCE;", b"EXTERNAL_SOURCE",
                                            b"EXTERNALLY_DEFINED", b"DOCUMENT_FILE")):
            raise Refusal("external")
    target = work / ("input" + source.suffix.lower())
    with target.open("xb") as output:
        output.write(data)
    return target.name


def confine(proc):
    if os.name == "nt":
        import win32job as job
        handle = job.CreateJobObject(None, os.urandom(20).hex())
        key = job.JobObjectExtendedLimitInformation
        limits = job.QueryInformationJobObject(handle, key)
        limits["BasicLimitInformation"]["LimitFlags"] |= job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        job.SetInformationJobObject(handle, key, limits)
        job.AssignProcessToJobObject(handle, int(proc._handle))
        return handle


def run_worker(work, request, timeout=TIMEOUT):
    # No CAD path or user argument is part of the executable command.
    env = dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work),
               MPLCONFIGDIR=str(work), FREECAD_USER_HOME=str(work))
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", str(Path(__file__).with_name("worker.py"))],
        cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        # The worker blocks on stdin until the complete process tree is contained.
        handle = confine(proc)
        proc.communicate(json.dumps(request).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            handle.Close()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        raise Refusal("timeout") from None
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if proc.returncode or not (work / "result.json").is_file():
        raise Refusal("geometry")
    return json.loads((work / "result.json").read_bytes())


def execute(name, args, roots, output):
    if directory(str(output)) != output:
        raise Refusal("path")
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        extensions = (".step", ".stp") if name == "step_dfm" else (".dxf",)
        filename = snapshot(args["path"], roots, extensions, work)
        return run_worker(work, dict(args, path=filename, tool=name))
