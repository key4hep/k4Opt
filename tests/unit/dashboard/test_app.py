"""The dashboard, run as Streamlit runs it (``AppTest``) on real publications: what it shows of a
study, and what it says when there is nothing to show, from a directory and over HTTP."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("plotly")

from streamlit.testing.v1 import AppTest

from k4opt.optimization import StudyResults, load_results
from k4opt.publication import CATALOG_NAME, Catalog, CatalogEntry, Snapshot, publish
from k4opt.visualization import task_graph
from tests.support.published import local_study
from tests.support.serve import served
from tests.support.software import LABEL
from tests.support.studies import mixed_study
from tests.unit.dashboard.conftest import DASHBOARD
from tests.unit.publication.test_read import closed_port


def app(monkeypatch: pytest.MonkeyPatch, location: object | None) -> AppTest:
    if location is not None:
        monkeypatch.setenv("K4OPT_DASHBOARD_DATA", str(location))
    return AppTest.from_file(str(DASHBOARD / "app.py"), default_timeout=60)


def texts(at: AppTest) -> str:
    shown = [*at.info, *at.warning, *at.error, *at.caption, *at.markdown, *at.title]
    return "\n".join(str(element.value) for element in shown)


def study_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, results: StudyResults, **params: str
) -> AppTest:
    """The Study page of ``results``, published in ``tmp_path / "pub"``, with the URL's
    ``params`` besides the study's id."""
    at = app(monkeypatch, tmp_path / "pub")
    at.switch_page("study.py")
    for key, value in {"study": results.id, **params}.items():
        at.query_params[key] = value
    return at.run()


def published(tmp_path: Path, name: str = "s", trials: int = 8) -> StudyResults:
    results = load_results(mixed_study(tmp_path / name, trials))
    publish(results, tmp_path / "pub")
    return results


def test_without_a_publication_it_starts_and_says_how_to_name_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at = app(monkeypatch, None).run()
    assert not at.exception
    assert "No publication is configured. Set `K4OPT_DASHBOARD_DATA`" in texts(at)
    source = "\n".join(m.value for m in at.sidebar.markdown)
    assert "not configured" in source and "set K4OPT_DASHBOARD_DATA" in source
    assert at.sidebar.button[0].disabled
    at.switch_page("study.py").run()
    assert not at.exception and "No publication is configured" in texts(at)


@pytest.mark.parametrize(
    ("content", "level", "message"),
    [
        (None, "info", "Nothing is published here yet"),
        ('{"format": "k4opt.catalog/1", "studies": []}', "info", "names no study yet"),
        ("{", "error", "The publication does not hold up"),
    ],
)
def test_an_empty_or_broken_publication_is_said_to_be_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str | None, level: str, message: str
) -> None:
    if content is not None:
        (tmp_path / CATALOG_NAME).write_text(content)
    at = app(monkeypatch, tmp_path).run()
    assert not at.exception
    assert message in "\n".join(str(e.value) for e in getattr(at, level))


def test_a_publication_that_does_not_answer_is_a_warning_not_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at = app(monkeypatch, closed_port()).run()
    assert not at.exception
    assert "cannot be read just now" in at.warning[0].value


def test_the_studies_of_a_publication_are_listed_and_one_is_shown_by_its_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = app(monkeypatch, tmp_path / "pub").run()
    assert not at.exception and at.title[0].value == "Studies"
    (listed,) = at.dataframe[0].value.to_dict("records")
    assert (listed["Study"], listed["Problem"], listed["Trials"]) == (results.name, "trade", 8)
    assert listed["Detector"] == PurePosixPath(results.problem.geometry).stem
    assert listed["Key4hep"] == LABEL
    assert listed["Feasible"] == results.outcomes["feasible"]
    picker = {box.label: box for box in at.sidebar.selectbox}
    assert picker["Detector"].value == "*" and picker["Key4hep"].options == [
        "Every release",
        LABEL,
    ]
    picker["Key4hep"].select(LABEL).run()  # narrows the table
    assert not at.exception and len(at.dataframe[0].value) == 1
    picker = {box.label: box for box in at.sidebar.selectbox}
    picker["Study"].select(results.id).run()  # chosen in the sidebar: it opens
    assert not at.exception and at.query_params["study"] == results.id
    assert f"**{results.name}** · problem trade" in texts(at)  # under the tabs, what is shown
    # the Overview: how far it got, what it optimizes, how a candidate is evaluated
    assert [chart.key for chart in at.get("plotly_chart")] == ["tasks-0"]
    metrics = {m.label: m for m in at.metric}
    assert metrics["Trials"].value == "8"
    assert metrics["Pareto front"].value == str(len(results.pareto))
    feasible = [t for t in results.trials if t.outcome == "feasible"]
    best = min(feasible, key=lambda t: t.objectives["test.trade_off/analysis/a"])
    assert metrics["Best a"].value == f"{best.objectives['test.trade_off/analysis/a']:.4g} mm"
    assert metrics["Best a"].proto.delta == f"trial {best.number}"
    # the Results: the trials in the plane of two axes, and the front
    at = study_page(monkeypatch, tmp_path, results, view="Results")
    assert [chart.key for chart in at.get("plotly_chart")] == ["trials-0"]
    (front,) = [frame.value for frame in at.dataframe]
    assert list(front["Trial"]) == list(results.pareto)
    assert at.query_params["x"].startswith("objective:")  # a link reopens the same view
    assert at.query_params["color"] == "outcome"


def test_the_study_page_without_a_study_shows_the_latest_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studies = {s.id: s for s in (published(tmp_path, "one", 2), published(tmp_path, "two", 2))}
    at = app(monkeypatch, tmp_path / "pub")
    at.switch_page("study.py").run()
    assert not at.exception
    import data

    latest = data.newest_first(data.current().catalog)[0]  # the sidebar's first
    assert at.query_params["study"] == latest.id
    assert f"**{studies[latest.id].name}**" in texts(at)


def test_the_latest_published_study_comes_first() -> None:
    import data

    def entry(study: str, published: str) -> CatalogEntry:
        outcomes = dict.fromkeys(
            ("feasible", "infeasible", "invalid", "failed", "rejected", "error"),
            0,
        )
        return CatalogEntry(
            study,
            f"name-{study[0]}",
            None,
            "Ring/compact/Ring.xml",
            "nightly 2026-10-20",
            "then",
            published,
            0,
            outcomes | {"running": 0},
            1,
            1,
            0,
            Snapshot("p", "0" * 64, 1),
        )

    first, second = (f"{c * 8}-0000-4000-8000-{'0' * 12}" for c in "ab")
    catalog = Catalog((entry(first, "2026-11-01"), entry(second, "2026-11-02")))
    assert [e.name for e in data.newest_first(catalog)] == ["name-b", "name-a"]


def test_the_trials_tab_lists_every_trial_and_shows_the_one_a_link_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = study_page(monkeypatch, tmp_path, results, view="Trials")
    assert not at.exception and not at.get("plotly_chart")  # the Results do not run
    (every,) = [frame.value for frame in at.dataframe]
    assert list(every["Outcome"]) == [t.outcome for t in results.trials]
    assert "select one to open all it recorded" in texts(at)
    trial = next(t for t in results.trials if t.outcome == "infeasible")
    for view in ("Trials", "Results"):  # a link opens its sheet over any tab
        at = study_page(monkeypatch, tmp_path, results, view=view, trial=str(trial.number))
        assert not at.exception and ":orange-badge[infeasible]" in texts(at)
        tiles = {m.label: m.value for m in at.metric}
        assert tiles["▼ a"] == f"{trial.objectives['test.trade_off/analysis/a']:.4g} mm"
        assert tiles["radius"] == f"{trial.candidate['radius']:.4g}"
        frames = [frame.value for frame in at.dataframe]
        (limits,) = [f for f in frames if "Margin" in f.columns]
        assert list(limits["Satisfied"]) == [False]
        assert any(trial.record in list(f.iloc[:, 1]) for f in frames)  # its record, by its id
    for missing in ("999", "x"):  # a trial the study lacks names none, and is dropped
        at = study_page(monkeypatch, tmp_path, results, view="Trials", trial=missing)
        assert not at.exception and "trial" not in at.query_params
        assert not any(m.label == "radius" for m in at.metric)


def test_the_problem_tab_says_what_the_study_optimizes_and_what_it_was_made_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = study_page(monkeypatch, tmp_path, results, view="Overview")
    assert not at.exception
    said = texts(at)
    assert "**radius**" in said and "**b**" in said and ":red-badge[▼ minimize]" in said
    assert ":gray-badge[1/mm]" in said and "test.trade\\_off/analysis/b" in said
    assert "**a**" in said and ":red-badge[≤ 400 mm]" in said  # the constraint, by its bound
    frames = [frame.value for frame in at.dataframe]
    assert any("Key4hep build" in list(f.iloc[:, 0]) for f in frames)  # its provenance


def test_the_trials_are_colored_by_what_a_link_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = study_page(monkeypatch, tmp_path, results, view="Results", color="trial")
    assert not at.exception and at.query_params["color"] == "trial"
    at = study_page(
        monkeypatch, tmp_path, results, view="Results", color="parameter:radius"
    )  # categorical
    assert not at.exception and at.query_params["color"] == "outcome"


def test_the_tasks_of_a_candidate_are_drawn_and_one_sample_has_no_stack_to_expand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = study_page(monkeypatch, tmp_path, results, view="Overview")
    assert not at.exception
    assert [chart.key for chart in at.get("plotly_chart")] == ["tasks-0"]
    assert not at.toggle and not task_graph(results).samples  # nothing to stack or fold
    (full,) = [button for button in at.button if button.label == "Full screen"]
    full.click().run()  # the model across the screen, the wheel zooming it
    assert not at.exception
    assert [chart.key for chart in at.get("plotly_chart")] == ["tasks-0", "tasks-full-chart"]


def test_a_link_to_a_study_the_catalog_lacks_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(tmp_path)
    at = app(monkeypatch, tmp_path / "pub").run()
    at.switch_page("study.py")
    at.query_params["study"] = "00000000-0000-4000-8000-000000000000"
    at.run()
    assert not at.exception
    assert "has no study 00000000-0000-4000-8000-000000000000; choose" in at.warning[0].value
    assert not at.metric  # nothing shown as if it were that study


def test_the_same_studies_are_shown_over_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    with served(tmp_path / "pub") as server:
        at = app(monkeypatch, server.url).run()
        at.switch_page("study.py")
        at.query_params["study"] = results.id
        at.run()
        assert not at.exception and f"**{results.name}**" in texts(at)
        assert server.requests[0] == CATALOG_NAME
        assert server.requests[1].startswith(f"studies/{results.id}/snapshots/")


def test_refresh_reads_a_newly_published_study_and_a_failed_read_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(tmp_path, "one", 2)
    with served(tmp_path / "pub") as server:
        at = app(monkeypatch, server.url).run()
        assert len(at.dataframe[0].value) == 1
        published(tmp_path, "two", 2)
        at.run()
        assert len(at.dataframe[0].value) == 1  # the catalog is kept a while
        at.sidebar.button[0].click().run()
        assert len(at.dataframe[0].value) == 2  # Refresh reads it again
        server.faults[CATALOG_NAME] = "error"
        at.sidebar.button[0].click().run()
        assert "cannot be read just now" in at.warning[0].value
        server.faults.clear()
        at.run()  # no Refresh: the failure was not kept
        assert not at.warning and len(at.dataframe[0].value) == 2


def test_text_from_a_link_or_a_catalog_is_shown_as_it_is_never_as_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(tmp_path)
    at = app(monkeypatch, tmp_path / "pub").run()
    at.switch_page("study.py")
    at.query_params["study"] = "`[sign in](https://example.org)`"
    at.run()
    (warning,) = at.warning
    assert r"\`\[sign in\](https://example.org)\`" in warning.value  # escaped: no link


def test_a_catalog_entry_is_checked_against_its_snapshot_on_every_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    results = published(tmp_path)
    at = app(monkeypatch, tmp_path / "pub").run()
    at.switch_page("study.py")
    at.query_params["study"] = results.id
    at.run()
    assert f"**{results.name}**" in texts(at)  # read, and kept by its snapshot
    catalog = json.loads((tmp_path / "pub" / CATALOG_NAME).read_text())
    catalog["studies"][0]["name"] = "renamed"  # the same snapshot, another entry
    (tmp_path / "pub" / CATALOG_NAME).write_text(json.dumps(catalog))
    at.sidebar.button[0].click().run()
    assert "not the study its catalog entry describes: its name" in at.error[0].value


def test_the_analysis_tab_shows_how_the_parameters_act_on_the_chosen_objective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    at = study_page(monkeypatch, tmp_path, results, view="Analysis")
    assert not at.exception
    shown = at.segmented_control(key="analysis")  # one view at a time; one parameter: no rank
    assert shown.options == ["History", "Parallel coordinates", "Slice", "Distribution"]
    assert [chart.key for chart in at.get("plotly_chart")] == ["history-0"]
    assert at.query_params["objective"] == "objective:test.trade_off/analysis/a"
    at = study_page(
        monkeypatch,
        tmp_path,
        results,
        view="Analysis",
        objective="objective:test.trade_off/analysis/b",
        analysis="Slice",
    )
    assert not at.exception and at.query_params["objective"].endswith("/b")
    assert [chart.key for chart in at.get("plotly_chart")] == ["slice-0"]


def click(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    index: int = 0,
    said: Callable[[list[Any]], dict[str, Any]] = lambda held: {"customdata": held},
) -> list[int]:
    """The next figure whose trials open reports a click, once, on the point ``index`` of its
    trace ``name``, as the browser does (``AppTest`` cannot): with the ``customdata`` the figure's
    JSON holds for it, or what ``said`` makes of that. The trial its hover names, once clicked."""
    import streamlit as st

    clicked: list[int] = []

    def plotly_chart(figure: Any, **options: Any) -> Any:
        points = []
        if options.get("on_select") and not clicked:
            traces = json.loads(figure.to_json())["data"]
            curve = next(i for i, trace in enumerate(traces) if trace.get("name") == name)
            trace = traces[curve]
            points = [
                {"curve_number": curve, "point_index": index} | said(trace["customdata"][index])
            ]
            hover = re.match(r"<b>trial (\d+)</b>", trace["hovertext"][index])
            assert hover is not None
            clicked.append(int(hover[1]))
        return SimpleNamespace(selection={"points": points})

    monkeypatch.setattr(st, "plotly_chart", plotly_chart)
    return clicked


FRONT = "on the Pareto front"


@pytest.mark.parametrize(
    ("trace", "index", "params"),
    [
        (FRONT, 1, {"view": "Results"}),
        ("infeasible (a limit violated)", 0, {"view": "Results"}),
        (FRONT, 1, {"view": "Trade-offs", "ref": "0", "rules": "0:worsen:1000:%"}),
        ("reference: trial 0", 0, {"view": "Trade-offs", "ref": "0", "rules": "0:worsen:1000:%"}),
        (FRONT, 1, {"view": "Analysis"}),
        ("feasible", 1, {"view": "Analysis", "analysis": "Slice"}),
    ],
)
def test_a_click_on_a_point_opens_its_trial(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    trace: str,
    index: int,
    params: dict[str, str],
) -> None:
    results = published(tmp_path)
    clicked = click(monkeypatch, trace, index)
    at = study_page(monkeypatch, tmp_path, results, **params)
    assert not at.exception
    assert [at.query_params["trial"]] == [str(number) for number in clicked]


def analyzed(results: StudyResults) -> None:
    """The Analysis tab of ``results``."""
    from views import analysis

    analysis.render(results)


def test_a_click_on_a_rank_opens_its_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.visualization.test_analysis import two_parameters

    results = two_parameters([("feasible", 100.0 + n, 1.0 + n / 4, 3.0 - n) for n in range(3)])
    clicked = click(monkeypatch, "feasible", 2)
    at = AppTest.from_function(analyzed, args=(results,))
    at.query_params["analysis"] = "Rank"
    at.run()
    assert not at.exception
    assert clicked == [2] and at.query_params["trial"] == "2"


def test_a_click_opens_a_trial_of_the_study_shown_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support.studies import nested_study

    results = load_results(nested_study(tmp_path / "s", monkeypatch))
    publish(results, tmp_path / "pub")
    sibling = results.trial(0).inner
    assert sibling is not None
    clicked = click(monkeypatch, "feasible", 1)
    at = study_page(monkeypatch, tmp_path, results, inner="1", view="Results")
    assert not at.exception and len(clicked) == 1
    assert (at.query_params["inner"], at.query_params["trial"]) == ("1", str(clicked[0]))
    for other in (sibling.id, results.id):  # the same number, of a study not shown
        clicked = click(
            monkeypatch, "feasible", 1, lambda held, o=other: {"customdata": [o, held[1]]}
        )
        at = study_page(monkeypatch, tmp_path, results, inner="1", view="Results")
        assert not at.exception and len(clicked) == 1
        assert at.query_params["inner"] == "1" and "trial" not in at.query_params


def test_a_click_that_names_no_trial_opens_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    made = results.id
    nothing: list[dict[str, Any]] = [
        {},
        *(
            {"customdata": data}
            for data in (
                None,
                0,
                made,
                [],
                [made],
                [made, 0, 0],
                [0, made],
                {"study": made, "trial": 0},
                [made, None],
                [made, "0"],
                [made, False],  # Python holds False == 0, True == 1 and 1.0 == 1
                [made, True],
                [made, 1.0],
                [made, -1],
                [made, 999],
            )
        ),
    ]
    for point in nothing:
        clicked = click(monkeypatch, FRONT, 0, lambda held, p=point: p)
        at = study_page(monkeypatch, tmp_path, results, view="Results")
        assert not at.exception and len(clicked) == 1, point
        assert "trial" not in at.query_params, point


def test_a_trade_off_in_the_url_highlights_the_trials_that_meet_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path)
    reference = next(t for t in results.trials if t.outcome == "feasible")
    at = study_page(
        monkeypatch,
        tmp_path,
        results,
        view="Trade-offs",
        ref=str(reference.number),
        rules="0:worsen:1000:%",
    )
    assert not at.exception
    assert [chart.key for chart in at.get("plotly_chart")] == ["trade-0"]
    others = results.outcomes["feasible"] - 1
    assert f"**{others} of {others} feasible trials** meet this" in texts(at)
    table = next(f.value for f in at.dataframe if "Reference" in f.value.columns)
    assert table["Trial"].iloc[0] == reference.number and table["Reference"].iloc[0]
    assert at.query_params["rules"] == "0:worsen:1000:%"
    at = study_page(
        monkeypatch,
        tmp_path,
        results,
        view="Trade-offs",
        ref=str(reference.number),
        rules="1:keep:0:%,x",
    )
    assert not at.exception and at.query_params["rules"] == "1:keep:0:%"  # the rest dropped
    at = study_page(
        monkeypatch, tmp_path, results, view="Trade-offs", ref="999", rules="0:keep:0:%"
    )
    assert not at.exception and "ref" not in at.query_params  # a trial the study lacks: none


def test_a_study_of_a_level_below_opens_by_the_url_and_a_bad_path_is_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support.studies import nested_study

    results = load_results(nested_study(tmp_path / "s", monkeypatch))
    publish(results, tmp_path / "pub")
    at = study_page(monkeypatch, tmp_path, results, inner="1")
    assert not at.exception
    assert "The study of level 1 for trial 1" in texts(at)
    for held in ("²", "1.x", "7", "-1"):  # no such trial, or no number at all
        at = study_page(monkeypatch, tmp_path, results, inner=held)
        assert not at.exception, held
        assert "The study of level 1" not in texts(at)


def opened() -> None:
    """Open the study below trial 1, as its trial sheet's button does."""
    import trial

    trial.open_study([1])


def test_opening_a_study_of_another_level_leaves_no_trade_off_of_the_one_before() -> None:
    at = AppTest.from_function(opened)
    held = {"study": "s", "ref": "2", "rules": "0:worsen:5:%", "noise": "0", "trial": "3"}
    for key, value in held.items():
        at.query_params[key] = value
    at.run()
    assert not at.exception
    # its rules named the objectives of the level above by their place
    assert dict(at.query_params) == {"study": "s", "inner": "1"}


def test_the_software_tab_says_what_a_study_ran_on_and_what_a_rerun_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = published(tmp_path, trials=2)
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception
    shown = texts(at)
    assert "Not rerun" in shown and "To rerun" in [s.value for s in at.subheader]
    assert "Checked at publication" in shown and "Source the nightly" in shown


def test_the_software_tab_shows_local_work_and_only_as_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.publication import offer, publish

    study = local_study(tmp_path, monkeypatch)
    # text that would format, link or embed anywhere but in a code block
    edited = tmp_path / "src" / "DDMarlinPandora" / "src" / "DDCaloHitCreator.cc"
    assert "1.05" in edited.read_text()
    results = load_results(study)
    publish(results, tmp_path / "pub", release=offer(results).release(code=True))
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception
    assert "rebuild needed" in texts(at)
    (table, *_) = at.dataframe
    rows = {row["Name"]: row for row in table.value.to_dict("records")}
    assert rows["ddmarlinpandora"]["Rebuild"] == "Rebuildable from source"
    assert "Original binary: fingerprint only" in rows["ddmarlinpandora"]["What ran"]
    assert any("1.05 * eCalToEMGeV" in block.value for block in at.code)
    # where the study's files were: never shown (the sidebar says where the publication is)
    assert str(tmp_path / "src") not in texts(at) and str(tmp_path / "helpers") not in texts(at)


def test_a_study_published_from_its_json_form_says_it_has_no_sheet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.publication import publish

    results = load_results(mixed_study(tmp_path / "s", 2))
    publish(StudyResults.from_dict(results.to_dict()), tmp_path / "pub")
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception and "says nothing of the software" in texts(at)


def test_a_published_input_can_be_downloaded_from_the_software_tab(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.publication import offer, publish

    results = load_results(local_study(tmp_path, monkeypatch))
    publish(results, tmp_path / "pub", release=offer(results).release(inputs=["ecal_scale.json"]))
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception
    labels = [button.proto.label for button in at.get("download_button")]
    assert "ecal_scale.json" in labels


def test_two_published_files_of_equal_bytes_each_get_their_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.publication import offer, publish
    from tests.support.published import add_input

    study = local_study(tmp_path, monkeypatch)
    for name in ("one", "two"):
        path = tmp_path / name / "config.json"
        path.parent.mkdir()
        path.write_text('{"scale": 1}\n')
        add_input(study, path)
    results = load_results(study)
    publish(results, tmp_path / "pub", release=offer(results).release(inputs=True))
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception
    labels = [button.proto.label for button in at.get("download_button")]
    assert labels.count("config.json") == 2


def test_a_published_input_of_no_input_requirement_can_still_be_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import json

    from k4opt.publication import offer, publish
    from k4opt.publication.catalog import sheet_path

    results = load_results(local_study(tmp_path, monkeypatch))
    entry = publish(results, tmp_path / "pub", release=offer(results).release(inputs=True))
    assert entry.software is not None
    sheet = json.loads((tmp_path / "pub" / entry.software.path).read_text())
    for requirement in sheet["requirements"]:  # as for a job file that links out of its directory
        if requirement["kind"] == "input":
            requirement["kind"] = "steering"
    text = json.dumps(sheet)
    sha256 = hashlib.sha256(text.encode()).hexdigest()
    path = sheet_path(results.id, sha256)
    (tmp_path / "pub" / path).parent.mkdir(exist_ok=True, parents=True)
    (tmp_path / "pub" / path).write_text(text)
    catalog = json.loads((tmp_path / "pub" / CATALOG_NAME).read_text())
    catalog["studies"][0]["software"] = {"path": path, "sha256": sha256, "bytes": len(text)}
    (tmp_path / "pub" / CATALOG_NAME).write_text(json.dumps(catalog))
    at = study_page(monkeypatch, tmp_path, results, view="Software")
    assert not at.exception
    assert "ecal_scale.json" in [button.proto.label for button in at.get("download_button")]
