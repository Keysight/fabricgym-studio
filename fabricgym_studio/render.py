"""Turning panel outcomes into HTML fragments. Plotly lives behind this seam
, so an ECharts renderer can
replace it without touching any panel."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

import plotly.graph_objects as go
from fabricgym.reporting import (
    DARK_QUALITATIVE_PALETTE,
    FABRICGYM_DARK_TEMPLATE,
    FABRICGYM_TEMPLATE,
    QUALITATIVE_PALETTE,
    ChartRenderError,
    Panel,
    PanelOutcome,
    RunProbe,
    TableSpec,
    compare_frame,
    render_chart,
)

from fabricgym_studio.theme import Theme

WEBGL_THRESHOLD = 5000

# The chart renderer pins grouped series to QUALITATIVE_PALETTE slots; in the
# dark theme each slot becomes the same slot of the dark palette, so a
# series keeps its identity while its hue is stepped for the dark surface.
_DARK_SLOT = {
    light.lower(): dark
    for light, dark in zip(QUALITATIVE_PALETTE, DARK_QUALITATIVE_PALETTE, strict=True)
}


def convert_figure(fig: go.Figure) -> go.Figure:
    """Swap scatter traces with more than ``WEBGL_THRESHOLD`` points to Scattergl."""
    traces = []
    for trace in fig.data:
        if trace.type == "scatter" and trace.x is not None and len(trace.x) > WEBGL_THRESHOLD:
            spec = trace.to_plotly_json()
            spec.pop("type", None)
            traces.append(go.Scattergl(**spec))
        else:
            traces.append(trace)
    return go.Figure(data=traces, layout=fig.layout)


def _darken_series(fig: go.Figure) -> None:
    for trace in fig.data:
        for part in ("line", "marker"):
            color = getattr(getattr(trace, part, None), "color", None)
            if isinstance(color, str) and color.lower() in _DARK_SLOT:
                getattr(trace, part).color = _DARK_SLOT[color.lower()]


def figure_html(fig: go.Figure, theme: Theme) -> str:
    """The figure as an HTML fragment in the page's theme (static/app.css)."""
    themed = convert_figure(fig)
    if theme == "dark":
        themed.update_layout(template=FABRICGYM_DARK_TEMPLATE)
        _darken_series(themed)
    else:
        themed.update_layout(template=FABRICGYM_TEMPLATE)
    html: str = themed.to_html(
        full_html=False, include_plotlyjs=False, config={"displaylogo": False}
    )
    return html


def draws_chart(panel: Panel) -> bool:
    """Whether ``panel`` draws a chart (its card reserves the chart's height and loads as a
    skeleton chart) rather than a table (a skeleton of rows, no reserve)."""
    return panel.chart is not None and not isinstance(panel.chart, TableSpec)


def show_sql_href(panel_id: str, run_ids: Sequence[str], **params: str) -> str:
    """A panel card's Show SQL: the SQL page binds ``panel_id`` over ``run_ids``, and any
    ``params`` (a metric), as the card's query (``routes.sql_page``). The runs are the
    ones the card draws, in its order."""
    query = {"panel": panel_id, **params, "runs": ",".join(run_ids)}
    return "/sql?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())


def panel_html(
    outcome: PanelOutcome, mode: str, probes: Sequence[RunProbe], theme: Theme
) -> dict[str, Any]:
    """Template context for one panel card: a figure, a table, "No data", or an error.

    Zero rows -- including the column-less frame ``run_panel`` returns for a
    run the panel is not eligible for -- is "No data", never an error: only a
    failed query or a frame the chart cannot draw is an error card."""
    panel = outcome.panel
    context: dict[str, Any] = {
        "panel": panel,
        "missing": outcome.missing,
        "figure": None,
        "table": None,
        "error": outcome.error,
        "empty": False,
    }
    if outcome.error is not None:
        return context
    frame = outcome.frame
    if frame is None or frame.empty:
        context["empty"] = True
        return context
    spec = panel.chart
    if spec is None:
        context["error"] = f"panel {panel.id!r} has no chart spec"
        return context
    if isinstance(spec, TableSpec):
        lacking = [c.col for c in spec.columns if c.col not in frame.columns]
        if lacking:
            context["error"] = f"table columns missing: {lacking}; available: {list(frame.columns)}"
            return context
        context["table"] = {
            "columns": spec.columns,
            "rows": frame[[c.col for c in spec.columns]].astype(str).values.tolist(),
        }
        return context
    try:
        if mode == "compare":
            frame, spec = compare_frame(panel, frame, probes)
        context["figure"] = figure_html(render_chart(spec, frame), theme)
    except (ChartRenderError, KeyError, ValueError) as exc:
        context["error"] = str(exc)
    return context
