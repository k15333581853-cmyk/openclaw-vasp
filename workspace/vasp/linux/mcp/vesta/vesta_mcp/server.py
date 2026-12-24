"""stdio MCP server for the local VESTA 3.90.9a installation."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from vesta_mcp.runner import (
    DEFAULT_TIMEOUT,
    VestaError,
    existing_file,
    format_number,
    output_file,
    run_vesta,
    vesta_bin,
    working_directory,
)

SAVE_OPTIONS = (
    "omit_hidden",
    "cartesian",
    "pcell",
    "reduced",
    "nitech",
    "as_displayed",
)
LIST_SECTIONS = ("cell", "site", "bond", "angle", "poly")
SaveOption = Literal[
    "omit_hidden",
    "cartesian",
    "pcell",
    "reduced",
    "nitech",
    "as_displayed",
]
ListSection = Literal["cell", "site", "bond", "angle", "poly"]

INSTRUCTIONS = """\
Drive the local VESTA crystal-structure program. Each tool starts one process
and waits for it to exit. There is no session and no network API.

Call shape:
  VESTA-core -nogui -i <input> -<command> [arguments]

A bare filename is not opened. Read a structure with -i. The server inserts
-nogui, runs VESTA-core directly, and sets LC_ALL=C.UTF-8 so decimal points
stay dots. Pass filesystem paths; do not build a shell command.

-o / -save write the loaded structure. Extra save words are format=, phase=<int>,
and omit_hidden, cartesian, pcell, reduced, nitech, as_displayed.
-rotate_x/y/z take one angle in degrees. -scale multiplies the current scale by one float.
-list selects any of cell, site, bond, angle, poly.
-calcf accepts source=, lambda=, resolution=, anomalous=, and out=.
-powder takes no arguments of its own.
-merge_split_site accepts dmin=<float>.
-remove deletes a filesystem path; use vesta_delete_file.
-add_bond is present in the dispatcher but its handler returns immediately.
-v2site can be run, but its argument layout was not recovered; use vesta_run.
Image export goes through a GL build and can fail when no display is available.
"""

mcp = MCPServer("vesta", instructions=INSTRUCTIONS)


def _guard(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except VestaError as exc:
            raise ToolError(str(exc)) from exc

    return wrapper

PROTECTED_ROOTS = (
    Path("/home/YOUR_USER/.local/opt/VESTA").resolve(),
    Path("/home/YOUR_USER/.local/opt/vesta-mcp").resolve(),
    Path("/home/YOUR_USER/.local/lib/vesta").resolve(),
)


def _save_tokens(
    output: Path,
    file_format: str | None,
    phase: int | None,
    options: list[SaveOption] | None,
) -> list[str]:
    tokens = ["-o", str(output)]
    if file_format is not None:
        if not file_format or any(ch.isspace() or ch == "=" for ch in file_format):
            raise VestaError("format must be a single token without spaces or '='")
        tokens.append(f"format={file_format}")
    if phase is not None:
        tokens.append(f"phase={int(phase)}")
    for option in options or []:
        if option not in SAVE_OPTIONS:
            raise VestaError(f"unknown save option: {option}")
        tokens.append(option)
    return tokens


def _run(
    args: list[str],
    *,
    cwd: Path | None,
    timeout_seconds: float,
    expected_outputs: list[Path] | None = None,
) -> dict:
    return run_vesta(
        args,
        cwd=cwd,
        timeout=timeout_seconds,
        expected_outputs=expected_outputs,
    )


@mcp.tool()
@_guard
def vesta_capabilities() -> dict:
    """Return the local VESTA launcher path and the command contract this server implements."""
    binary = vesta_bin()
    return {
        "executable": str(binary),
        "mode": "one process per call",
        "required_token": "-nogui",
        "read_flag": "-i",
        "locale": "C.UTF-8",
        "commands": {
            "-o / -save": "write the structure; argv is the output path plus format=, phase=, and save options",
            "-list": list(LIST_SECTIONS),
            "-rotate_x / -rotate_y / -rotate_z": "one angle in degrees",
            "-scale": "one float multiplied into the current scale; omitted value acts as 1",
            "-calcf": ["source=", "lambda=", "resolution=", "anomalous=", "out="],
            "-powder": "no arguments",
            "-merge_split_site": ["dmin="],
            "-remove": "delete the following filesystem path",
            "-v2site": "available through vesta_run; argument layout was not recovered",
            "-add_bond": "dispatcher entry exists; the handler returns without doing anything",
        },
        "save_options": list(SAVE_OPTIONS),
    }


@mcp.tool()
@_guard
def vesta_run(
    args: Annotated[
        list[str],
        Field(
        description="Arguments after VESTA-core. -nogui is added when missing. Read a structure with -i <path>, not a bare filename."
    ),
    ],
    cwd: Annotated[
        str | None,
        Field(description="Working directory. Save resolves relative paths from here."),
    ] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Run VESTA with an explicit argument list. Use this for commands without a dedicated tool."""
    return _run(args, cwd=working_directory(cwd), timeout_seconds=timeout_seconds)


@mcp.tool()
@_guard
def vesta_export(
    input_path: Annotated[str, Field(description="Structure file to read, for example a CIF.")],
    output_path: Annotated[str, Field(description="File to write. The extension selects the output type.")],
    file_format: Annotated[
        str | None,
        Field(description="Optional format= value, such as rietan. Omit to let the extension decide."),
    ] = None,
    phase: Annotated[int | None, Field(description="Optional phase= integer.")] = None,
    options: Annotated[
        list[SaveOption] | None,
        Field(description="Save flags: omit_hidden, cartesian, pcell, reduced, nitech, as_displayed."),
    ] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Read one structure with -i and write it with -o. CIF and XYZ stay headless. PNG and other raster files are drawn on the GPU into a hidden window."""
    source = existing_file(input_path)
    target = output_file(output_path)
    args = ["-i", str(source), *_save_tokens(target, file_format, phase, options)]
    return _run(
        args,
        cwd=target.parent,
        timeout_seconds=timeout_seconds,
        expected_outputs=[target],
    )


@mcp.tool()
@_guard
def vesta_list(
    input_path: Annotated[str, Field(description="Structure file to read.")],
    sections: Annotated[
        list[ListSection] | None,
        Field(description="Subset of cell, site, bond, angle, poly. Omit for all five."),
    ] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Print geometry. VESTA matches the words cell, site, bond, angle, and poly."""
    source = existing_file(input_path)
    chosen = list(sections) if sections else list(LIST_SECTIONS)
    unknown = [item for item in chosen if item not in LIST_SECTIONS]
    if unknown:
        raise VestaError(f"unknown list section: {unknown[0]}")
    args = ["-i", str(source), "-list", *chosen]
    return _run(args, cwd=source.parent, timeout_seconds=timeout_seconds)


@mcp.tool()
@_guard
def vesta_transform(
    input_path: Annotated[str, Field(description="Structure file to read.")],
    output_path: Annotated[
        str | None,
        Field(description="Optional file written with -o after the transforms."),
    ] = None,
    rotate_x: Annotated[float | None, Field(description="Degrees around X.")] = None,
    rotate_y: Annotated[float | None, Field(description="Degrees around Y.")] = None,
    rotate_z: Annotated[float | None, Field(description="Degrees around Z.")] = None,
    scale: Annotated[
        float | None,
        Field(description="Factor multiplied into the current scale."),
    ] = None,
    file_format: str | None = None,
    phase: int | None = None,
    options: list[SaveOption] | None = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Rotate in X then Y then Z, optionally scale, then optionally save."""
    if all(value is None for value in (rotate_x, rotate_y, rotate_z, scale, output_path)):
        raise VestaError("provide a rotation, a scale, or an output_path")
    source = existing_file(input_path)
    args = ["-i", str(source)]
    if rotate_x is not None:
        args.extend(["-rotate_x", format_number(rotate_x)])
    if rotate_y is not None:
        args.extend(["-rotate_y", format_number(rotate_y)])
    if rotate_z is not None:
        args.extend(["-rotate_z", format_number(rotate_z)])
    if scale is not None:
        args.extend(["-scale", format_number(scale)])
    expected: list[Path] = []
    cwd = source.parent
    if output_path is not None:
        target = output_file(output_path)
        args.extend(_save_tokens(target, file_format, phase, options))
        expected.append(target)
        cwd = target.parent
    return _run(args, cwd=cwd, timeout_seconds=timeout_seconds, expected_outputs=expected)


@mcp.tool()
@_guard
def vesta_calcf(
    input_path: Annotated[str, Field(description="Structure file to read.")],
    output_path: Annotated[
        str | None,
        Field(description="Optional structure-factor output passed as out=."),
    ] = None,
    source: Annotated[int | None, Field(description="source= integer.")] = None,
    lambda_angstrom: Annotated[float | None, Field(description="lambda= wavelength.")] = None,
    resolution: Annotated[float | None, Field(description="resolution= value.")] = None,
    anomalous: Annotated[int | None, Field(description="anomalous= integer.")] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Calculate structure factors. Recognized words are source=, lambda=, resolution=, anomalous=, and out=."""
    structure = existing_file(input_path)
    args = ["-i", str(structure), "-calcf"]
    if source is not None:
        args.append(f"source={int(source)}")
    if lambda_angstrom is not None:
        args.append(f"lambda={format_number(lambda_angstrom)}")
    if resolution is not None:
        args.append(f"resolution={format_number(resolution)}")
    if anomalous is not None:
        args.append(f"anomalous={int(anomalous)}")
    expected: list[Path] = []
    if output_path is not None:
        target = output_file(output_path)
        args.append(f"out={target}")
        expected.append(target)
    return _run(
        args,
        cwd=structure.parent,
        timeout_seconds=timeout_seconds,
        expected_outputs=expected,
    )


@mcp.tool()
@_guard
def vesta_powder(
    input_path: Annotated[str, Field(description="Structure file to read.")],
    output_path: Annotated[
        str | None,
        Field(description="Optional structure file written with -o after the powder simulation."),
    ] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Run -powder. The command itself takes no arguments; powder text comes back on stdout."""
    structure = existing_file(input_path)
    args = ["-i", str(structure), "-powder"]
    expected: list[Path] = []
    cwd = structure.parent
    if output_path is not None:
        target = output_file(output_path)
        args.extend(_save_tokens(target, None, None, None))
        expected.append(target)
        cwd = target.parent
    return _run(args, cwd=cwd, timeout_seconds=timeout_seconds, expected_outputs=expected)


@mcp.tool()
@_guard
def vesta_merge_split_site(
    input_path: Annotated[str, Field(description="Structure file to read.")],
    output_path: Annotated[str | None, Field(description="Optional file written with -o.")] = None,
    dmin: Annotated[float | None, Field(description="Optional dmin= distance.")] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Run -merge_split_site. The only recognized keyword recovered from the handler is dmin=."""
    structure = existing_file(input_path)
    args = ["-i", str(structure), "-merge_split_site"]
    if dmin is not None:
        args.append(f"dmin={format_number(dmin)}")
    expected: list[Path] = []
    cwd = structure.parent
    if output_path is not None:
        target = output_file(output_path)
        args.extend(["-o", str(target)])
        expected.append(target)
        cwd = target.parent
    return _run(args, cwd=cwd, timeout_seconds=timeout_seconds, expected_outputs=expected)


@mcp.tool()
@_guard
def vesta_v2site(
    input_path: Annotated[str, Field(description="Structure or volumetric file to read.")],
    output_path: Annotated[str | None, Field(description="Optional file written with -o.")] = None,
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Run -v2site on the loaded file. No keyword arguments were recovered for this command."""
    structure = existing_file(input_path)
    args = ["-i", str(structure), "-v2site"]
    expected: list[Path] = []
    cwd = structure.parent
    if output_path is not None:
        target = output_file(output_path)
        args.extend(["-o", str(target)])
        expected.append(target)
        cwd = target.parent
    return _run(args, cwd=cwd, timeout_seconds=timeout_seconds, expected_outputs=expected)


def _protected(path: Path) -> bool:
    for root in PROTECTED_ROOTS:
        if path == root or root in path.parents:
            return True
    launcher = vesta_bin().resolve()
    return path == launcher


@mcp.tool()
@_guard
def vesta_delete_file(
    path: Annotated[str, Field(description="Regular file to delete with VESTA -remove.")],
    confirm: Annotated[
        bool,
        Field(description="Must be true. VESTA -remove calls libc remove on this path."),
    ],
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = DEFAULT_TIMEOUT,
) -> dict:
    """Delete one regular file through VESTA's -remove command. Refuses the VESTA install itself."""
    if confirm is not True:
        raise VestaError("confirm must be true")
    target = existing_file(path)
    if _protected(target):
        raise VestaError(f"refusing to delete a VESTA program file: {target}")
    return _run(
        ["-remove", str(target)],
        cwd=target.parent,
        timeout_seconds=timeout_seconds,
    )


@mcp.resource("vesta://commands")
def command_reference() -> str:
    """Command contract implemented by this server."""
    return json.dumps(vesta_capabilities(), indent=2, ensure_ascii=False)


@mcp.tool()
@_guard
def vesta_elf_slice(input_path: str, output_path: str,
                    distance_angstrom: float, fractional_c: float, scale: float = 8.0) -> dict:
    """Open Utilities -> 2D Data Display, create an (001) slice, export native PNG."""
    from vesta_mcp import elf_slice
    return elf_slice.export_slice(input_path, output_path, distance_angstrom, fractional_c, scale)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
