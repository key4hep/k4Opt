"""Draw a study's trials, as k4opt.visualization.trials_figure draws them, into the light and dark
PNG images of a documentation page.

    pip install plotly playwright && playwright install chromium
    python scripts/docs_figure.py runs/cell-size-scan docs/assets/figures/cell-size-scan \
        "Angular residual [mrad]" "Fired cells per photon"

writes cell-size-scan-light.png and cell-size-scan-dark.png. Each point is labeled with its
parameter values; the axes are titled by the optional titles, or each objective's title and unit
(never the metric's internal label). Figures in the documentation come from real runs: say in the
page which.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from k4opt.optimization import load_results
from k4opt.visualization import trials_figure


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 4):
        print(__doc__, file=sys.stderr)
        return 2
    study, stem = load_results(argv[0]), Path(argv[1])
    measured = next(t.assessment.objectives for t in study.trials if t.assessment)
    titles = argv[2:] or [
        (o.title or o.metric) + (f" [{m.unit}]" if m.unit not in (None, "1") else "")
        for o, m in zip(study.study.objectives[:2], measured, strict=False)
    ]
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as scratch:
        browser = playwright.chromium.launch()
        for dark in (False, True):
            figure = trials_figure(study, dark=dark)
            figure.update_layout(
                template="plotly_dark" if dark else "plotly_white",
                title=None,
                showlegend=False,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                width=760,
                height=440,
                margin={"l": 70, "r": 30, "t": 20, "b": 60},
            )
            figure.update_xaxes(title_text=titles[0])
            figure.update_yaxes(title_text=titles[1])
            for trial in study.trials:
                if trial.assessment is None or not trial.assessment.objectives:
                    continue
                x, y = (objective.value for objective in trial.assessment.objectives[:2])
                label = ", ".join(
                    f"{trial.candidate[p.name]:g} {p.unit or ''}".strip()
                    for p in study.problem.parameters
                    if p.name in trial.candidate
                )
                figure.add_annotation(
                    x=x,
                    y=y,
                    text=label,
                    showarrow=False,
                    xshift=12,
                    yshift=12,
                    xanchor="left",
                    font={"size": 13, "color": "#e6edf3" if dark else "#1f2328"},
                )
            html = Path(scratch) / "figure.html"
            figure.write_html(html, config={"displayModeBar": False})
            page = browser.new_page(viewport={"width": 780, "height": 460}, device_scale_factor=2)
            page.goto(html.as_uri())
            page.wait_for_timeout(500)
            page.locator(".plotly-graph-div").screenshot(
                path=f"{stem}-{'dark' if dark else 'light'}.png", omit_background=True
            )
            page.close()
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
