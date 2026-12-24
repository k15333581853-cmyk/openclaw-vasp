"""matplotlib MCP server.

Exposes matplotlib 3.x plotting to MCP clients as a small, agent-friendly tool
set: structured data goes in, a PNG comes back inline plus a file on disk plus
the exact matplotlib code used, so results stay reproducible and editable.

Transports:
    stdio               -> opencode, Claude Code, Cursor, ...
    streamable-http     -> ChatGPT custom connector (needs a reachable URL)

Run:
    python server.py                       # stdio (default)
    python server.py --http --port 8848    # streamable-http for ChatGPT
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import textwrap
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from fastmcp import FastMCP
from fastmcp.utilities.types import Image

SERVER_NAME = "matplotlib"
HERE = Path(__file__).resolve().parent
OUT_DIR = Path(os.environ.get("MPL_MCP_OUTPUT_DIR", Path.home() / ".local/state/vasp-research-agent/matplotlib/output"))

MAX_POINTS = 200_000
MAX_PANELS = 12
MAX_FIGURE_INCH = 40.0

CHART_TYPES = (
    "line",
    "scatter",
    "bar",
    "barh",
    "area",
    "step",
    "stem",
    "hist",
    "pie",
    "hexbin",
    "imshow",
)

mcp = FastMCP(SERVER_NAME)


# --------------------------------------------------------------------------
# input helpers
# --------------------------------------------------------------------------


def _as_series(value: Any) -> list[dict[str, Any]]:
    """Normalise loose series input into a list of dicts."""
    if value is None:
        raise ValueError("series must not be empty")
    if not isinstance(value, list):
        raise ValueError("series must be a list of {label, x/y/values} objects")
    if not value:
        raise ValueError("series must contain at least one entry")
    out = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"series[{i}] must be an object, got {type(item).__name__}")
        out.append(item)
    return out


def _vector(series: dict[str, Any], keys: tuple[str, ...], index: int) -> np.ndarray:
    for key in keys:
        if series.get(key) is not None:
            arr = np.asarray(series[key], dtype=float).ravel()
            if arr.size == 0:
                raise ValueError(f"series[{index}].{key} is empty")
            if arr.size > MAX_POINTS:
                raise ValueError(f"series[{index}].{key} has {arr.size} points, limit is {MAX_POINTS}")
            return arr
    raise ValueError(f"series[{index}] needs one of {', '.join(keys)}")


def _label(series: dict[str, Any], index: int) -> str:
    raw = series.get("label")
    return str(raw) if raw not in (None, "") else f"series {index + 1}"


def _numeric(series: dict[str, Any], index: int) -> np.ndarray:
    for key in ("values", "y", "x", "data"):
        if series.get(key) is not None:
            arr = np.asarray(series[key], dtype=float).ravel()
            if arr.size == 0:
                raise ValueError(f"series[{index}].{key} is empty")
            if arr.size > MAX_POINTS:
                raise ValueError(f"series[{index}].{key} has {arr.size} points, limit is {MAX_POINTS}")
            return arr
    raise ValueError(f"series[{index}] needs values")


def _matrix(series: list[dict[str, Any]]) -> np.ndarray:
    if len(series) != 1:
        raise ValueError("imshow takes exactly one series containing a 2-D 'values' array")
    rows = series[0].get("values") or series[0].get("data")
    if rows is None:
        raise ValueError("imshow series needs a 2-D 'values' array")
    arr = np.asarray(rows, dtype=float)
    if arr.ndim != 2:
        raise ValueError(f"imshow needs a 2-D array, got {arr.ndim}-D")
    if arr.size > MAX_POINTS:
        raise ValueError(f"matrix has {arr.size} cells, limit is {MAX_POINTS}")
    return arr


def _style(style: str | None) -> str:
    if not style:
        return "default"
    available = set(plt.style.available)
    if style not in available:
        raise ValueError(f"unknown style {style!r}; see list_capabilities for valid names")
    return style


def _figsize(figsize: list[float] | tuple[float, float] | None) -> tuple[float, float]:
    if not figsize:
        return (8.0, 5.0)
    if len(figsize) != 2:
        raise ValueError("figsize must be [width, height] in inches")
    w, h = float(figsize[0]), float(figsize[1])
    if not (1.0 <= w <= MAX_FIGURE_INCH and 1.0 <= h <= MAX_FIGURE_INCH):
        raise ValueError(f"figsize must be within 1..{MAX_FIGURE_INCH} inches per side")
    return (w, h)


def _dpi(dpi: int | None) -> int:
    value = int(dpi or 120)
    if not (36 <= value <= 400):
        raise ValueError("dpi must be within 36..400")
    return value


def _save(fig: plt.Figure, name: str | None) -> tuple[Path, str]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", (name or "chart")).strip("-") or "chart"
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = OUT_DIR / f"{stem}-{stamp}.png"
    fig.savefig(path, dpi=fig.dpi, bbox_inches="tight", facecolor=fig.get_facecolor())
    return path, path.name


def _reply(fig: plt.Figure, name: str | None, code: str) -> list[Any]:
    try:
        path, filename = _save(fig, name)
        data = path.read_bytes()
        summary = (
            f"Saved {filename} ({len(data) / 1024:.1f} KiB)\n"
            f"Path: {path}\n"
            f"Size: {fig.get_size_inches()[0]:.1f}x{fig.get_size_inches()[1]:.1f} in @ {fig.dpi} dpi\n"
        )
    finally:
        plt.close(fig)
    return [
        summary,
        Image(data=data, format="png"),
        "Reproducible matplotlib code:\n```python\n" + textwrap.dedent(code).strip() + "\n```",
    ]


# --------------------------------------------------------------------------
# tools
# --------------------------------------------------------------------------


@mcp.tool
def list_capabilities() -> dict[str, Any]:
    """List everything this plotting server supports.

    Call this first when unsure which chart type, style, or colormap name is
    valid, or to discover the output directory and input limits.
    """
    return {
        "server": SERVER_NAME,
        "matplotlib_version": matplotlib.__version__,
        "numpy_version": np.__version__,
        "backend": matplotlib.get_backend(),
        "output_dir": str(OUT_DIR),
        "chart_types": list(CHART_TYPES),
        "series_schemas": {
            "line|scatter|area|step|stem|hexbin": "series: [{label, x: [...], y: [...]}]",
            "bar|barh": "series: [{label, y: [...]}]  (optional x: [...] as categories)",
            "hist": "series: [{label, values: [...]}]  or bins: int",
            "pie": "series: [{label: 'a', values: [..], labels: ['a','b','c']}] or one entry per slice: [{label, values: 3}]  (max 12 slices)",
            "imshow": "series: [{values: [[...], ...]}] 2-D numeric matrix",
        },
        "common_options": [
            "title",
            "xlabel",
            "ylabel",
            "style",
            "colormap",
            "figsize",
            "dpi",
            "grid",
            "log_x",
            "log_y",
            "legend",
            "output_name",
        ],
        "limits": {
            "max_points_per_series": MAX_POINTS,
            "max_panels": MAX_PANELS,
            "max_figure_inches_per_side": MAX_FIGURE_INCH,
            "dpi_range": [36, 400],
        },
        "styles": sorted(plt.style.available),
        "colormaps": sorted(plt.colormaps()),
    }


@mcp.tool
def plot(
    chart_type: str,
    series: list[dict[str, Any]],
    title: str | None = None,
    xlabel: str | None = None,
    ylabel: str | None = None,
    style: str | None = None,
    colormap: str | None = None,
    figsize: list[float] | None = None,
    dpi: int | None = None,
    grid: bool = False,
    log_x: bool = False,
    log_y: bool = False,
    legend: bool | None = None,
    bins: int | None = None,
    output_name: str | None = None,
) -> list[Any]:
    """Render one chart from structured data and return the PNG inline.

    Args:
        chart_type: one of line, scatter, bar, barh, area, step, stem, hist, pie,
            hexbin, imshow.
        series: list of data objects. See list_capabilities().series_schemas.
        title: figure title.
        xlabel: x axis label.
        ylabel: y axis label.
        style: matplotlib style sheet name, e.g. "ggplot", "seaborn-v0_8".
        colormap: colormap name, e.g. "viridis", "coolwarm".
        figsize: [width, height] in inches.
        dpi: output resolution, 36..400.
        grid: draw a grid.
        log_x: use a log x scale (positive data only).
        log_y: use a log y scale (positive data only).
        legend: show a legend; defaults to auto (on when labelled series exist).
        bins: histogram bin count.
        output_name: base filename for the saved PNG.
    """
    if chart_type not in CHART_TYPES:
        raise ValueError(f"chart_type must be one of {', '.join(CHART_TYPES)}; got {chart_type!r}")

    rows = _as_series(series)
    style_name = _style(style)
    size = _figsize(figsize)
    res = _dpi(dpi)
    cmap = colormap or "viridis"
    if colormap and colormap not in plt.colormaps():
        raise ValueError(f"unknown colormap {colormap!r}; see list_capabilities")

    with plt.style.context(style_name):
        fig, ax = plt.subplots(figsize=size, dpi=res)
        code: list[str] = [
            "import matplotlib.pyplot as plt",
            f"plt.style.use({style_name!r})",
            f"fig, ax = plt.subplots(figsize={size}, dpi={res})",
        ]

        if chart_type == "imshow":
            arr = _matrix(rows)
            im = ax.imshow(arr, cmap=cmap, aspect="auto", origin="upper")
            fig.colorbar(im, ax=ax)
            if rows[0].get("xlabels"):
                ax.set_xticks(range(len(rows[0]["xlabels"])), rows[0]["xlabels"])
            if rows[0].get("ylabels"):
                ax.set_yticks(range(len(rows[0]["ylabels"])), rows[0]["ylabels"])
            code.append(f"im = ax.imshow(values, cmap={cmap!r}, aspect='auto')")
            code.append("fig.colorbar(im, ax=ax)")

        elif chart_type == "pie":
            single = rows[0].get("values")
            if len(rows) == 1 and isinstance(single, (list, tuple)) and len(single) > 1:
                values = _numeric(rows[0], 0)
                raw_labels = rows[0].get("labels")
                labels = [str(item) for item in raw_labels] if raw_labels and len(raw_labels) == values.size else None
                ax.pie(values, labels=labels, autopct="%1.1f%%")
                code.append(f"ax.pie(values, labels={labels!r}, autopct='%1.1f%%')")
            else:
                values = np.array([float(_numeric(row, i)[0]) for i, row in enumerate(rows)])
                labels = [str(row.get("label") or f"slice {i + 1}") for i, row in enumerate(rows)]
                ax.pie(values, labels=labels, autopct="%1.1f%%")
                code.append(f"ax.pie(values, labels={labels!r}, autopct='%1.1f%%')")
            if values.size > 12:
                raise ValueError("pie supports at most 12 slices")

        elif chart_type == "hist":
            n_bins = int(bins or 30)
            if not (1 <= n_bins <= 500):
                raise ValueError("bins must be within 1..500")
            for i, row in enumerate(rows):
                values = _numeric(row, i)
                ax.hist(values, bins=n_bins, alpha=0.75 if len(rows) > 1 else 1.0, label=_label(row, i))
            code.append(f"ax.hist(values, bins={n_bins})")

        else:
            plotted = False
            for i, row in enumerate(rows):
                label = _label(row, i)
                if chart_type in ("bar", "barh"):
                    values = _vector(row, ("y", "values"), i)
                    x = np.asarray(row["x"], dtype=object) if row.get("x") is not None else None
                    fn = ax.barh if chart_type == "barh" else ax.bar
                    fn(x if x is not None else np.arange(len(values)), values, label=label)
                    code.append(f"ax.{chart_type}(x, values, label={label!r})")
                    plotted = True
                elif chart_type == "hexbin":
                    x = _vector(row, ("x",), i)
                    y = _vector(row, ("y",), i)
                    if x.size != y.size:
                        raise ValueError(f"series[{i}] x and y must have the same length")
                    hb = ax.hexbin(x, y, gridsize=int(row.get("gridsize", 30)), cmap=cmap, mincnt=1)
                    cb = fig.colorbar(hb, ax=ax)
                    cb.set_label("count")
                    code.append(f"ax.hexbin(x, y, gridsize={row.get('gridsize', 30)}, cmap={cmap!r})")
                else:
                    y = _vector(row, ("y", "values"), i)
                    x = _vector(row, ("x",), i) if row.get("x") is not None else np.arange(y.size)
                    if x.size != y.size:
                        raise ValueError(f"series[{i}] x and y must have the same length ({x.size} vs {y.size})")
                    if chart_type == "scatter":
                        ax.scatter(x, y, label=label, s=row.get("size", 24))
                        code.append(f"ax.scatter(x, y, label={label!r})")
                    elif chart_type == "step":
                        ax.step(x, y, where=row.get("where", "mid"), label=label)
                        code.append(f"ax.step(x, y, where={row.get('where', 'mid')!r}, label={label!r})")
                    elif chart_type == "area":
                        ax.plot(x, y, label=label)
                        ax.fill_between(x, y, alpha=0.35)
                        code.append(f"ax.fill_between(x, y, alpha=0.35, label={label!r})")
                    elif chart_type == "stem":
                        ax.stem(x, y)
                        code.append("ax.stem(x, y)")
                    else:
                        ax.plot(x, y, label=label)
                        code.append(f"ax.plot(x, y, label={label!r})")
                    plotted = True

            if not plotted and chart_type != "hexbin":
                raise ValueError(f"nothing plotted for chart_type={chart_type!r}")

        if title:
            ax.set_title(title)
        if xlabel:
            ax.set_xlabel(xlabel)
        if ylabel:
            ax.set_ylabel(ylabel)
        if grid:
            ax.grid(True, alpha=0.3)
        if log_x:
            ax.set_xscale("log")
        if log_y:
            ax.set_yscale("log")
        show_legend = legend if legend is not None else len(rows) > 1
        if show_legend and chart_type not in ("pie", "imshow"):
            handles, _ = ax.get_legend_handles_labels()
            if handles:
                ax.legend(loc="best", fontsize="small")
        fig.tight_layout()

        code += [
            f"ax.set_title({title!r})" if title else "",
            f"ax.set_xlabel({xlabel!r})" if xlabel else "",
            f"ax.set_ylabel({ylabel!r})" if ylabel else "",
            "ax.grid(True, alpha=0.3)" if grid else "",
            'fig.tight_layout()',
        ]
        return _reply(fig, output_name, "\n".join(line for line in code if line))


@mcp.tool
def plot_expression(
    expressions: list[str],
    x_min: float = 0.0,
    x_max: float = 10.0,
    num_points: int = 400,
    title: str | None = None,
    xlabel: str | None = None,
    ylabel: str | None = None,
    style: str | None = None,
    figsize: list[float] | None = None,
    dpi: int | None = None,
    grid: bool = True,
    output_name: str | None = None,
) -> list[Any]:
    """Plot one or more mathematical expressions over an x range.

    Expressions are evaluated with numpy only, in a namespace without builtins,
    e.g. "sin(x)*exp(-x)", "x**2 - 4*x + 3".

    Args:
        expressions: 1..8 expression strings using x as the variable.
        x_min: left end of the range.
        x_max: right end of the range.
        num_points: sample count, 10..100000.
        title: figure title.
        xlabel: x axis label.
        ylabel: y axis label.
        style: matplotlib style sheet name.
        figsize: [width, height] in inches.
        dpi: output resolution.
        grid: draw a grid (default true).
        output_name: base filename for the saved PNG.
    """
    if not expressions:
        raise ValueError("expressions must contain at least one expression")
    if len(expressions) > 8:
        raise ValueError("at most 8 expressions per figure")
    if not (2 <= num_points <= 100_000):
        raise ValueError("num_points must be within 2..100000")
    if x_max <= x_min:
        raise ValueError("x_max must be greater than x_min")

    style_name = _style(style)
    size = _figsize(figsize)
    res = _dpi(dpi)
    names = {name: getattr(np, name) for name in dir(np) if not name.startswith("_")}

    with plt.style.context(style_name):
        fig, ax = plt.subplots(figsize=size, dpi=res)
        x = np.linspace(x_min, x_max, num_points)
        lines = ["import numpy as np", "import matplotlib.pyplot as plt", f"plt.style.use({style_name!r})",
                 "fig, ax = plt.subplots(figsize=%r, dpi=%d)" % (size, res),
                 f"x = np.linspace({x_min}, {x_max}, {num_points})"]
        for expr in expressions:
            try:
                y = eval(expr, {"__builtins__": {}}, {**names, "x": x, "pi": np.pi, "e": np.e})  # noqa: S307
            except Exception as exc:  # surface the user's own error message
                raise ValueError(f"could not evaluate {expr!r}: {exc}") from exc
            y = np.asarray(y, dtype=float)
            if y.shape != x.shape:
                raise ValueError(f"{expr!r} did not return one value per x sample")
            with np.errstate(all="ignore"):
                ax.plot(x, y, label=expr)
            lines.append(f"ax.plot(x, {expr}, label={expr!r})")
        if title:
            ax.set_title(title)
        if xlabel:
            ax.set_xlabel(xlabel)
        if ylabel:
            ax.set_ylabel(ylabel)
        if grid:
            ax.grid(True, alpha=0.3)
        if len(expressions) > 1:
            ax.legend(loc="best", fontsize="small")
        fig.tight_layout()
        return _reply(fig, output_name or "expression", "\n".join(lines))


@mcp.tool
def plot_matrix(
    matrix: list[list[float]],
    xlabels: list[str] | None = None,
    ylabels: list[str] | None = None,
    title: str | None = None,
    colormap: str | None = None,
    figsize: list[float] | None = None,
    dpi: int | None = None,
    output_name: str | None = None,
) -> list[Any]:
    """Render a 2-D numeric array as a labelled heatmap.

    Args:
        matrix: rows of numbers, e.g. a correlation table.
        xlabels: column labels.
        ylabels: row labels.
        title: figure title.
        colormap: colormap name, e.g. "coolwarm", "viridis", "magma".
        figsize: [width, height] in inches.
        dpi: output resolution.
        output_name: base filename for the saved PNG.
    """
    arr = np.asarray(matrix, dtype=float)
    if arr.ndim != 2:
        raise ValueError(f"matrix must be 2-D, got {arr.ndim}-D")
    if arr.size == 0:
        raise ValueError("matrix is empty")
    if arr.size > MAX_POINTS:
        raise ValueError(f"matrix has {arr.size} cells, limit is {MAX_POINTS}")

    return plot(
        chart_type="imshow",
        series=[{"values": arr.tolist(), "xlabels": xlabels, "ylabels": ylabels}],
        title=title,
        colormap=colormap,
        figsize=figsize,
        dpi=dpi,
        grid=False,
        output_name=output_name or "heatmap",
    )


@mcp.tool
def plot_subplots(
    panels: list[dict[str, Any]],
    ncols: int | None = None,
    title: str | None = None,
    figsize: list[float] | None = None,
    dpi: int | None = None,
    style: str | None = None,
    output_name: str | None = None,
) -> list[Any]:
    """Render several charts side by side in one figure.

    Each panel is an object: {chart_type, series, title, xlabel, ylabel,
    colormap, grid, log_x, log_y, bins}. Supported chart types are the same as
    the plot tool.

    Args:
        panels: 1..12 panel objects.
        ncols: column count; rows are derived.
        title: figure-level suptitle.
        figsize: overall [width, height] in inches.
        dpi: output resolution.
        style: matplotlib style sheet name.
        output_name: base filename for the saved PNG.
    """
    if not panels:
        raise ValueError("panels must contain at least one panel")
    if len(panels) > MAX_PANELS:
        raise ValueError(f"at most {MAX_PANELS} panels per figure, got {len(panels)}")

    import math

    cols = int(ncols or min(3, len(panels)))
    if not (1 <= cols <= len(panels)):
        raise ValueError(f"ncols must be within 1..{len(panels)}")
    rows = math.ceil(len(panels) / cols)

    style_name = _style(style)
    size = _figsize(figsize)
    res = _dpi(dpi)

    with plt.style.context(style_name):
        fig, axes = plt.subplots(rows, cols, figsize=size, dpi=res, squeeze=False)
        lines = [
            "import matplotlib.pyplot as plt",
            f"plt.style.use({style_name!r})",
            f"fig, axes = plt.subplots({rows}, {cols}, figsize={size}, dpi={res}, squeeze=False)",
        ]
        flat = [ax for row in axes for ax in row]
        for ax, panel in zip(flat, panels):
            if not isinstance(panel, dict):
                raise ValueError("each panel must be an object")
            chart_type = panel.get("chart_type", "line")
            if chart_type not in CHART_TYPES:
                raise ValueError(f"panel chart_type {chart_type!r} not in {', '.join(CHART_TYPES)}")
            rows_data = _as_series(panel.get("series"))
            cmap = panel.get("colormap", "viridis")
            for i, row in enumerate(rows_data):
                label = _label(row, i)
                if chart_type in ("bar", "barh"):
                    values = _vector(row, ("y", "values"), i)
                    x = np.asarray(row["x"], dtype=object) if row.get("x") is not None else None
                    (ax.barh if chart_type == "barh" else ax.bar)(
                        x if x is not None else np.arange(len(values)), values, label=label
                    )
                elif chart_type == "hist":
                    ax.hist(_numeric(row, i), bins=int(panel.get("bins", 30)), alpha=0.75, label=label)
                elif chart_type == "pie":
                    ax.pie(_numeric(row, i), autopct="%1.1f%%")
                elif chart_type == "imshow":
                    im = ax.imshow(_matrix(rows_data), cmap=cmap, aspect="auto")
                    ax.figure.colorbar(im, ax=ax)
                else:
                    y = _vector(row, ("y", "values"), i)
                    x = _vector(row, ("x",), i) if row.get("x") is not None else np.arange(y.size)
                    if x.size != y.size:
                        raise ValueError(f"panel series[{i}] x and y length mismatch")
                    if chart_type == "scatter":
                        ax.scatter(x, y, label=label, s=row.get("size", 24))
                    elif chart_type == "hexbin":
                        ax.hexbin(x, y, gridsize=30, cmap=cmap, mincnt=1)
                    elif chart_type == "stem":
                        ax.stem(x, y)
                    else:
                        ax.plot(x, y, label=label)
                        if chart_type == "area":
                            ax.fill_between(x, y, alpha=0.35)
            if panel.get("title"):
                ax.set_title(panel["title"])
            if panel.get("xlabel"):
                ax.set_xlabel(panel["xlabel"])
            if panel.get("ylabel"):
                ax.set_ylabel(panel["ylabel"])
            if panel.get("grid", True):
                ax.grid(True, alpha=0.3)
            if panel.get("log_x"):
                ax.set_xscale("log")
            if panel.get("log_y"):
                ax.set_yscale("log")
            if chart_type not in ("pie", "imshow") and panel.get("legend", len(rows_data) > 1):
                handles, _ = ax.get_legend_handles_labels()
                if handles:
                    ax.legend(loc="best", fontsize="small")
            lines.append(f"# panel: {panel.get('title') or chart_type} ({chart_type})")
        for ax in flat[len(panels):]:
            ax.axis("off")
        if title:
            fig.suptitle(title)
        lines.append(f"fig.suptitle({title!r})" if title else "")
        fig.tight_layout()
        return _reply(fig, output_name or "subplots", "\n".join(line for line in lines if line))


# Project VASP tools (registered alongside the generic plotting tools).
def _register_project_tools():
    import importlib.util
    root=Path(os.environ.get('VASP_TOOLS_ROOT',str(HERE.parents[3])))
    extension=root/'linux/mcp/matplotlib/tools.py'
    if extension.is_file():
        spec=importlib.util.spec_from_file_location('school_matplotlib_tools',extension)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.register_tools(mcp)


_register_project_tools()


# --------------------------------------------------------------------------
# entrypoint
# --------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="matplotlib MCP server")
    parser.add_argument("--http", action="store_true", help="serve streamable-http instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8848)
    args = parser.parse_args()

    if args.http:
        mcp.run(transport="http", host=args.host, port=args.port, show_banner=False)
    else:
        mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
