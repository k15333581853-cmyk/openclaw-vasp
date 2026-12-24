"""Run one VESTA-core process per call.

VESTA has no resident API. The launcher selects VESTA-core when argv contains
the exact token ``-nogui``, and libVESTA.so only executes commands in that
mode. Arguments are passed as an argv array. The launcher quotes non-flag
arguments itself, so this module never invokes a shell.
"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

DEFAULT_HOME = Path("/home/YOUR_USER/.local/opt/VESTA")
DEFAULT_LIB = Path("/home/YOUR_USER/.local/lib/vesta")
DEFAULT_TIMEOUT = 120.0
MAX_TIMEOUT = 600.0
MAX_ARGS = 64
MAX_ARG_CHARS = 4096
MAX_CAPTURE_CHARS = 200_000
TEXT_PREVIEW_CHARS = 32_000
IMAGE_SUFFIXES = {
    ".bmp",
    ".eps",
    ".jpg",
    ".jpeg",
    ".jp2",
    ".pdf",
    ".png",
    ".ppm",
    ".ps",
    ".raw",
    ".rgb",
    ".svg",
    ".tga",
    ".tif",
    ".tiff",
}
TEXT_SUFFIXES = {
    ".cif",
    ".txt",
    ".xyz",
    ".pdb",
    ".xsf",
    ".in",
    ".ins",
    ".out",
    ".dat",
    ".mol",
    ".cssr",
    ".vasp",
    ".mcif",
    ".scif",
}
FAILURE_MARKERS = (
    "Failed to read",
    "Unsupported file type",
    "Failed to saved data",
    "Invalid data",
    "This file type is not supported",
    "Segmentation fault",
    "core dumped",
    "vesta_offscreen: no frame",
    "vesta_offscreen: failed to write",
)


class VestaError(RuntimeError):
    """Caller input cannot be turned into a VESTA invocation."""


def vesta_home() -> Path:
    path = Path(os.environ.get("VESTA_HOME", str(DEFAULT_HOME))).expanduser()
    if not path.is_dir():
        raise VestaError(f"VESTA install directory not found: {path}")
    return path


def vesta_bin() -> Path:
    """Headless binary. The GUI launcher swallows VESTA-core's exit status."""
    path = vesta_home() / "VESTA-core"
    if not path.is_file():
        raise VestaError(f"VESTA-core not found: {path}")
    if not os.access(path, os.X_OK):
        raise VestaError(f"VESTA-core is not executable: {path}")
    return path


def vesta_gui() -> Path:
    path = vesta_home() / "VESTA-gui"
    if not path.is_file():
        raise VestaError(f"VESTA-gui not found: {path}")
    if not os.access(path, os.X_OK):
        raise VestaError(f"VESTA-gui is not executable: {path}")
    return path


def _offscreen_library() -> Path:
    here = Path(__file__).resolve()
    candidates = [
        here.parent / "vesta_offscreen.so",
        here.parents[1] / "offscreen" / "vesta_offscreen.so",
    ]
    home = os.environ.get("VESTA_HOME")
    if home:
        candidates.append(Path(home).expanduser().resolve().parent / "vesta-mcp" / "offscreen" / "vesta_offscreen.so")
    else:
        candidates.append(DEFAULT_HOME.parent / "vesta-mcp" / "offscreen" / "vesta_offscreen.so")
    for path in candidates:
        if path.is_file():
            return path
    raise VestaError(
        "offscreen capture library not found: "
        + ", ".join(str(path) for path in candidates)
    )


def existing_file(path: str) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise VestaError(f"input file not found: {resolved}")
    return resolved


def output_file(path: str) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.parent.is_dir():
        raise VestaError(f"output directory not found: {resolved.parent}")
    if resolved.is_dir():
        raise VestaError(f"output path is a directory: {resolved}")
    return resolved


def working_directory(path: str | None) -> Path | None:
    if path is None:
        return None
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_dir():
        raise VestaError(f"working directory not found: {resolved}")
    return resolved


def format_number(value: float) -> str:
    """Format a number with a dot decimal mark for sscanf."""
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise VestaError(f"not a finite number: {value}")
    return format(number, ".12g")


def check_arg(arg: str) -> str:
    if not isinstance(arg, str):
        raise VestaError(f"argument must be a string, got {type(arg).__name__}")
    if arg == "":
        raise VestaError("argument must not be empty")
    if "\x00" in arg or "\n" in arg or "\r" in arg:
        raise VestaError("argument must not contain NUL or newline characters")
    if len(arg) > MAX_ARG_CHARS:
        raise VestaError(f"argument exceeds {MAX_ARG_CHARS} characters")
    return arg


def with_nogui(args: list[str]) -> list[str]:
    if len(args) > MAX_ARGS:
        raise VestaError(f"at most {MAX_ARGS} arguments")
    cleaned = [check_arg(arg) for arg in args]
    if "-nogui" not in cleaned:
        cleaned = ["-nogui", *cleaned]
    return cleaned


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_CAPTURE_CHARS:
        return text, False
    return text[:MAX_CAPTURE_CHARS], True


def _file_report(path: Path) -> dict:
    report: dict = {"path": str(path), "exists": path.is_file()}
    if not report["exists"]:
        return report
    report["bytes"] = path.stat().st_size
    if path.suffix.lower() not in TEXT_SUFFIXES:
        return report
    raw = path.read_bytes()[: TEXT_PREVIEW_CHARS + 1]
    if b"\x00" in raw:
        return report
    preview = raw[:TEXT_PREVIEW_CHARS].decode("utf-8", "replace")
    report["text_preview"] = preview
    report["text_preview_truncated"] = len(raw) > TEXT_PREVIEW_CHARS
    return report


GPU_ENV_KEYS = (
    "__NV_PRIME_RENDER_OFFLOAD",
    "__GLX_VENDOR_LIBRARY_NAME",
    "__VK_LAYER_NV_optimus",
    "DRI_PRIME",
    "GDK_BACKEND",
    "VESTA_IMAGE_BACKEND",
)


def _env_file() -> Path | None:
    here = Path(__file__).resolve()
    home = os.environ.get("VESTA_HOME")
    project = (
        Path(home).expanduser().resolve().parent / "vesta-mcp"
        if home
        else DEFAULT_HOME.parent / "vesta-mcp"
    )
    for path in (here.parents[1] / "vesta.env", project / "vesta.env"):
        if path.is_file():
            return path
    return None


def _gpu_defaults() -> dict[str, str]:
    path = _env_file()
    if path is None:
        return {}
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        if key in GPU_ENV_KEYS:
            values[key] = value.strip().strip('"').strip("'")
    return values


def _runtime_dir(env: dict[str, str]) -> Path:
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = runtime
    return Path(runtime)


def _x11_display() -> str | None:
    sockets = sorted(Path("/tmp/.X11-unix").glob("X*"))
    if not sockets:
        return None
    return ":" + sockets[0].name[1:]


def _display_backends(env: dict[str, str]) -> list[str]:
    """Wayland is tried first. X11 is the fallback when that session cannot draw."""
    runtime = _runtime_dir(env)
    choice = os.environ.get("VESTA_IMAGE_BACKEND", "").strip().lower()
    if not choice:
        for key, value in _gpu_defaults().items():
            if key == "VESTA_IMAGE_BACKEND":
                choice = value.strip().lower()
    wayland = bool(env.get("WAYLAND_DISPLAY")) or (runtime / "wayland-0").exists()
    x11 = _x11_display() is not None
    if choice == "wayland":
        return ["wayland"] if wayland else []
    if choice == "x11":
        return ["x11"] if x11 else []
    backends: list[str] = []
    if wayland:
        backends.append("wayland")
    if x11:
        backends.append("x11")
    return backends


def _select_display(env: dict[str, str], backend: str) -> None:
    runtime = _runtime_dir(env)
    if backend == "wayland":
        env["WAYLAND_DISPLAY"] = env.get("WAYLAND_DISPLAY") or "wayland-0"
        env["XDG_SESSION_TYPE"] = "wayland"
        env.pop("GDK_BACKEND", None)
        env.pop("DISPLAY", None)
        return
    env.pop("WAYLAND_DISPLAY", None)
    env["DISPLAY"] = _x11_display() or env.get("DISPLAY", "")
    env["GDK_BACKEND"] = "x11"
    env["XDG_SESSION_TYPE"] = "x11"
    auths = sorted(runtime.glob(".mutter-Xwaylandauth.*"))
    home_auth = Path.home() / ".Xauthority"
    if auths:
        env["XAUTHORITY"] = str(auths[-1])
    elif home_auth.is_file():
        env["XAUTHORITY"] = str(home_auth)


def _input_argument(args: list[str]) -> str | None:
    for index, arg in enumerate(args):
        if arg == "-i" and index + 1 < len(args):
            return args[index + 1]
    return None


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    # zh_CN can fail VESTA's "1.5" decimal probe, and en_US.UTF-8 is not installed.
    env["LC_ALL"] = "C.UTF-8"
    env["LANG"] = "C.UTF-8"
    env["LC_NUMERIC"] = "C.UTF-8"
    for key, value in _gpu_defaults().items():
        env.setdefault(key, value)
    lib_dir = Path(os.environ.get("VESTA_LIB_DIR", str(DEFAULT_LIB))).expanduser()
    prefix = f"{vesta_home()}:{lib_dir}"
    current = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = prefix if not current else f"{prefix}:{current}"
    return env


def _execute(
    command: list[str],
    env: dict[str, str],
    *,
    cwd: Path | None,
    timeout: float,
    expected_outputs: list[Path] | None,
) -> dict:
    try:
        process = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        raise VestaError(f"failed to start VESTA: {exc}") from exc

    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(process.pid, signal.SIGKILL)
        stdout, stderr = process.communicate()
    stdout, stdout_truncated = _clip(stdout or "")
    stderr, stderr_truncated = _clip(stderr or "")
    combined = f"{stdout}\n{stderr}"
    failure = next((marker for marker in FAILURE_MARKERS if marker in combined), None)
    outputs = [_file_report(path) for path in expected_outputs or []]
    missing_output = any(not item["exists"] for item in outputs)
    empty_output = any(item.get("bytes") == 0 for item in outputs)
    if failure is None and empty_output:
        image = any(
            Path(item["path"]).suffix.lower() in IMAGE_SUFFIXES
            for item in outputs
            if item.get("bytes") == 0
        )
        failure = (
            "offscreen VESTA did not produce an image"
            if image
            else "output file is empty"
        )
    exit_code = process.returncode
    ok = (
        not timed_out
        and exit_code == 0
        and failure is None
        and not missing_output
    )
    return {
        "ok": ok,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "failure": failure,
        "argv": command,
        "cwd": str(cwd) if cwd is not None else None,
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        "outputs": outputs,
    }


def _clear_empty_images(images: list[Path]) -> None:
    for path in images:
        if path.is_file() and path.stat().st_size == 0:
            path.unlink()


def run_vesta(
    args: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    expected_outputs: list[Path] | None = None,
) -> dict:
    """Execute VESTA and return a JSON-ready result. Does not raise on VESTA errors."""
    if timeout <= 0 or timeout > MAX_TIMEOUT:
        raise VestaError(f"timeout_seconds must be within (0, {MAX_TIMEOUT:g}]")
    images = [
        path
        for path in expected_outputs or []
        if path.suffix.lower() in IMAGE_SUFFIXES
    ]
    env = _child_env()
    if not images:
        return _execute(
            [str(vesta_bin()), *with_nogui(args)],
            env,
            cwd=cwd,
            timeout=timeout,
            expected_outputs=expected_outputs,
        )
    source = _input_argument(args)
    if source is None:
        raise VestaError("image export needs -i and an input file")
    backends = _display_backends(env)
    if not backends:
        raise VestaError("image export needs a running desktop session")
    env["VESTA_OFFSCREEN_OUTPUT"] = str(images[0])
    env["VESTA_OFFSCREEN_HIDE"] = "1"
    library = str(_offscreen_library())
    current_preload = env.get("LD_PRELOAD", "")
    env["LD_PRELOAD"] = library if not current_preload else f"{library}:{current_preload}"
    command = [str(vesta_gui()), source]
    result: dict | None = None
    for backend in backends:
        _clear_empty_images(images)
        attempt = env.copy()
        _select_display(attempt, backend)
        result = _execute(
            command,
            attempt,
            cwd=cwd,
            timeout=timeout,
            expected_outputs=expected_outputs,
        )
        if result["ok"]:
            return result
    assert result is not None
    return result
