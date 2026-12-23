"""The component gallery at /design (docs/designs/design-language.md#components)."""

from __future__ import annotations

from fabricgym_studio.lab_routes import NO_CHECK
from tests.a11y import Node, field_label, parse, table_rows

SECTIONS = (
    "Buttons",
    "States",
    "Command Buttons",
    "Status Badges",
    "Tags and Chips",
    "Icon Note",
    "Banners",
    "Toasts",
    "Page Progress",
    "Failure Banner",
    "Empty State",
    "Skeletons",
    "Task Panel",
    "Query Wait",
    "Cleanup Wait",
    "Well",
    "Inline Status",
    "Page Header",
    "Section Header",
    "Tabs",
    "Segmented Control",
    "Fields",
    "Form Grid",
    "File Node",
    "Pipeline",
    "Create",
    "Labs List",
    "Key and Value List",
    "Card Header",
    "Folded Card",
    "Table",
    "Table Row States",
    "Table with a Note",
    "Dense Table",
    "Loading Table",
    "Failed Table",
    "Empty Table",
    "Pager",
    "Dialog",
)


def test_gallery_renders_every_section(make_client):
    response = make_client().get("/design")
    assert response.status_code == 200
    headings = [h.text for h in parse(response.text).find_all(tag="h2")]
    missing = [s for s in SECTIONS if s not in headings]
    assert not missing, (missing, headings)


def test_gallery_has_no_top_bar_link(make_client):
    page = parse(make_client().get("/").text)
    assert not [a for a in page.find_all(role="link") if a.attrs["href"] == "/design"]


def test_gallery_shows_every_badge(make_client):
    from fabricgym_studio.ui import BADGES

    page = parse(make_client().get("/design").text)
    texts = {n.text for n in page.iter()}
    missing = [b.label for b in BADGES.values() if b is not None and b.label not in texts]
    assert not missing, missing
    assert "paused" in texts  # an unknown state, drawn with its own text


def test_gallery_shows_every_effect(make_client):
    from fabricgym_studio.lab.effects import EFFECTS

    page = parse(make_client().get("/design").text)
    names = {b.name for b in page.find_all(role="button")}
    for _icon, phrase in EFFECTS.values():
        assert any(n.endswith(f": {phrase}") for n in names), phrase


def _section(page, title):
    heading = page.find(tag="h2", text=title)
    assert heading.parent is not None
    return heading.parent


def test_gallery_form_grid_rows_are_forms(make_client):
    grid = _section(parse(make_client().get("/design").text), "Form Grid")
    forms = grid.find_all(tag="form")
    assert len(forms) == 3
    labels = [n.text for f in forms for n in f.iter() if "form-label" in _classes(n)]
    assert labels == ["Pipeline", "Site", "Fabric Spec Name"]  # three label lengths
    assert len(grid.find_all(role="alert")) == 1


def test_gallery_form_fields_each_have_one_name(make_client):
    # A field takes its name from one source: a <label for>, the label around it, or (with
    # neither) an aria-label, which would override a label.
    grid = _section(parse(make_client().get("/design").text), "Form Grid")
    fields = [n for n in grid.iter() if n.tag in ("select", "input")]
    assert fields
    for field in fields:
        tied = [
            n
            for n in grid.iter()
            if n.tag == "label" and n.attrs.get("for") == field.attrs.get("id")
        ]
        around = [a for a in _ancestors(field) if a.tag == "label"]
        sources = (
            len(tied if field.attrs.get("id") else []) + len(around) + ("aria-label" in field.attrs)
        )
        assert sources == 1, field


def test_gallery_form_grid_pipeline_row_names_its_selects_as_the_lab_page_does(make_client):
    # The Create card's naming (_create.html pipeline_fields): "Spec" and "Site" shown, each
    # read as "Pipeline Spec" / "Pipeline Site", the prefix visually hidden.
    grid = _section(parse(make_client().get("/design").text), "Form Grid")
    selects = [n for n in grid.iter() if n.tag == "select"]
    assert [field_label(s) for s in selects] == ["Pipeline Spec", "Pipeline Site"]
    for select in selects:
        (label,) = [a for a in _ancestors(select) if a.tag == "label"]
        assert [n.text for n in label.iter() if "visually-hidden" in _classes(n)] == ["Pipeline"]
        assert select.description  # the row's help describes both


def test_gallery_fields_card_has_the_inline_field_in_its_states(make_client):
    """M4: the select whose label sits in its box, at rest, hovered, focused, disabled and
    invalid; the forced states on the box, which carries the field's look."""
    fields = _section(parse(make_client().get("/design").text), "Fields")
    (row,) = [
        n
        for n in fields.iter()
        if "design-row" in _classes(n)
        and any(
            "design-label" in _classes(c) and c.text == "Select with its label"
            for c in n.children
            if isinstance(c, Node)
        )
    ]
    by_state = {}
    for spec in (n for n in row.iter() if "design-state" in _classes(n)):
        (caption,) = [n for n in spec.iter() if "design-state-label" in _classes(n)]
        (box,) = [n for n in spec.iter() if n.tag == "label"]
        (select,) = box.find_all(tag="select")
        assert "inline-field" in _classes(box) and field_label(select) == "Spec"
        by_state[caption.text] = (box, select)
    assert list(by_state) == ["Rest", "Hover", "Focus", "Disabled", "Invalid"]
    assert "is-hover" in _classes(by_state["Hover"][0])
    assert "is-focus" in _classes(by_state["Focus"][0])
    assert "disabled" in by_state["Disabled"][1].attrs
    assert by_state["Invalid"][1].attrs.get("aria-invalid") == "true"


def test_gallery_file_node_shows_each_kind_a_draft_and_a_missing_file(make_client):
    """S17 (R-F2-7): written (file-text), generated (file), a draft's mark, and missing."""
    card = _section(parse(make_client().get("/design").text), "File Node")
    shown = _captioned(card)
    assert list(shown) == ["Written", "Generated", "Unsaved draft", "Missing"]
    glyphs = {
        c: [u.attrs["href"].rpartition("#")[2] for u in s.iter() if u.tag == "use"]
        for c, s in shown.items()
    }
    assert glyphs == {
        "Written": ["file-text"],
        "Generated": ["file"],
        "Unsaved draft": ["file-text"],
        "Missing": [],
    }
    assert shown["Unsaved draft"].find(role="img", name="has an unsaved draft")
    assert [n.text for n in shown["Missing"].iter() if {"node", "missing"} <= _classes(n)] == [
        "not deployed"
    ]


def test_gallery_icon_note_opens_from_the_keyboard(make_client):
    page = parse(make_client().get("/design").text)
    note = _section(page, "Icon Note").find(role="img", name="Plugins missing")
    assert note.attrs["tabindex"] == "0"
    assert note.description == "Plugins not available in Studio: fabricgym-kaidcb"


def test_gallery_table_and_dialog(make_client):
    page = parse(make_client().get("/design").text)
    table = _section(page, "Table")
    assert table.find_all(role="table")
    assert [n for n in table.iter() if n.tag == "td" and "num" in n.attrs.get("class", "")]
    # Row actions: quiet buttons in the right-aligned last column.
    first = table.find_all(role="table")[0]
    rows = [n for n in first.iter() if n.tag == "tr" and n.find_all(tag="td")]
    assert all(
        [c for c in r.children if hasattr(c, "tag")][-1].find(role="link", name="Raw") for r in rows
    )
    dialogs = _section(page, "Dialog").find_all(role="dialog")
    assert dialogs
    assert all("open" in d.attrs and d.name for d in dialogs)


STATES = ("Rest", "Hover", "Pressed", "Focus", "Disabled", "Busy")


def test_gallery_shows_button_states(make_client):
    # M9: every button variant at rest, hovered, pressed, focused, disabled and busy, each
    # specimen captioned with its state.
    states = _section(parse(make_client().get("/design").text), "States")
    for state in STATES:
        assert states.find_all(text=state), state
    buttons = states.find_all(role="button")
    assert [b for b in buttons if "disabled" in b.attrs]
    assert [b for b in buttons if b.attrs.get("aria-busy") == "true"]


def test_gallery_fields_card_has_every_state(make_client):
    # M4: input, select, textarea and checkbox at rest and in each state, at both sizes.
    fields = _section(parse(make_client().get("/design").text), "Fields")
    controls = [n for n in fields.iter() if n.tag in ("input", "select", "textarea")]
    assert {n.tag for n in controls} == {"input", "select", "textarea"}
    assert fields.find_all(role="checkbox")
    assert [n for n in controls if "disabled" in n.attrs]
    assert [n for n in controls if "readonly" in n.attrs]
    assert [n for n in controls if n.attrs.get("aria-invalid") == "true"]
    # Every field is named: by aria-label, or by the label it sits in.
    for n in controls:
        in_label = any(a.tag == "label" for a in _ancestors(n))
        assert in_label or n.attrs.get("aria-label"), n


def _ancestors(node):
    while node.parent is not None:
        node = node.parent
        yield node


def test_effect_icons_appear_only_on_commands(make_client):
    # DL 3.6: the four effect icons mean their effect and nothing else. Each is drawn only
    # inside something carrying that effect: a command button, a legend item, a band.
    from fabricgym_studio.lab.effects import EFFECTS

    icons = {glyph: effect for effect, (glyph, _phrase) in EFFECTS.items()}
    page = parse(make_client().get("/design").text)
    for use in page.find_all(tag="use"):
        glyph = use.attrs["href"].rpartition("#")[2]
        if glyph in icons:
            carriers = [a.attrs.get("data-effect") for a in _ancestors(use)]
            assert icons[glyph] in carriers, (glyph, carriers)


def _top_level_specimens(page, title):
    """The section headed ``title`` whose specimens are cards themselves (DL §3.4: a card
    never sits inside a card), and those cards."""
    heading = page.find(tag="h2", text=title)
    section = next(a for a in _ancestors(heading) if a.tag == "section")
    cards = [n for n in section.iter() if "card" in _classes(n)]
    assert cards and not [a for a in _ancestors(section) if "card" in _classes(a)], title
    assert "card" not in _classes(section)
    return section


def test_gallery_shows_a_card_with_actions(make_client):
    """card(actions=): the title and its quiet controls on the card's header row."""
    section = _top_level_specimens(parse(make_client().get("/design").text), "Card Header")
    logs, gpu = [n for n in section.iter() if n.attrs.get("class") == "card-header"]
    assert logs.find(role="heading").text == "Logs"
    assert logs.find(role="link", name="Show SQL")
    assert field_label(next(n for n in logs.iter() if n.tag == "select")) == "Severity"
    assert gpu.find(role="heading").text == "GPU utilization"
    assert gpu.find(role="link", name="Show SQL")


def test_gallery_shows_a_switch_in_each_state(make_client):
    """ui.switch at rest, checked, focused and disabled (RD2), beside the checkbox."""
    fields = _section(parse(make_client().get("/design").text), "Fields")
    switches = fields.find_all(role="switch")
    assert switches and {field_label(s) for s in switches} == {"Show findings"}
    states = [
        ("checked" in s.attrs, "disabled" in s.attrs, "is-focus" in s.attrs["class"].split())
        for s in switches
    ]
    assert (False, False, False) in states  # at rest
    assert (True, False, False) in states  # checked
    assert any(focus and not off for _, off, focus in states)  # focused
    assert any(off for _, off, _ in states)  # disabled


def test_gallery_shows_a_folded_card_with_its_header_row(make_client):
    """card(el="details", title=, actions=): a report's card and the muted card of the
    reports that don't apply, each header row its summary."""
    section = _top_level_specimens(parse(make_client().get("/design").text), "Folded Card")
    report, refused = section.find_all(tag="details")
    head = report.find(tag="summary")
    assert "card-header" in head.attrs["class"].split()
    assert head.find(role="link", name="Open Full Page").attrs["target"] == "_blank"
    assert head.find_all(text="Pass")
    assert "muted" in refused.attrs["class"].split()
    assert refused.find(tag="summary").text == "3 reports don't apply to this run"


def test_gallery_page_header_has_a_copy_specimen(make_client):
    section = _section(parse(make_client().get("/design").text), "Page Header")
    copy = section.find(role="button", name="Copy Run Id")
    (host,) = [a for a in _ancestors(copy) if "data-copy-host" in a.attrs]
    assert next(n for n in host.iter() if "data-copy-source" in n.attrs).tag == "h1"


def test_gallery_title_is_a_page_header(make_client):
    page = parse(make_client().get("/design").text)
    title = page.find(tag="h1", text="Components")
    assert any(a.tag == "header" for a in _ancestors(title))


def test_gallery_durations_read_as_words(make_client):
    # DL 7: "42 s", "3 min 05 s", "1 h 12 min", never a clock reading.
    import re

    table = _section(parse(make_client().get("/design").text), "Table")
    cells = [n.text for n in table.iter() if n.tag == "td"]
    assert not [c for c in cells if re.fullmatch(r"\d+(:\d\d)+", c)], cells
    assert "3 min 05 s" in cells


def test_gallery_form_grid_has_one_legend(make_client):
    # S11: quiet command buttons (their phrase not written out) and one legend line.
    grid = _section(parse(make_client().get("/design").text), "Form Grid")
    assert grid.text.count("changes the lab") == 1, grid.text


def test_gallery_tables_loading_failed_and_sortable(make_client):
    page = parse(make_client().get("/design").text)
    table = _section(page, "Table").find(role="table")
    assert [n for n in table.iter() if n.tag == "th" and n.attrs.get("aria-sort")]
    loading = _section(page, "Loading Table")
    assert [n for n in loading.iter() if n.attrs.get("aria-busy") == "true"]
    failed = _section(page, "Failed Table")
    assert failed.find(role="alert").text
    assert "Runs you start will appear here." in _section(page, "Empty Table").text
    noted = _section(page, "Table with a Note")
    (note,) = [c for c in noted.children if getattr(c, "tag", None) == "p"]
    assert note.text == "Part of this experiment, but no slot of it reads them."
    assert noted.find(role="table")


def test_gallery_badges_are_grouped_by_kind(make_client):
    badges = _section(parse(make_client().get("/design").text), "Status Badges")
    for kind in ("Lab", "Run", "Pipeline", "Task", "Verdict"):
        assert badges.find_all(text=kind), kind


def _classes(node):
    return set(node.attrs.get("class", "").split())


def test_gallery_forced_states_match_a_real_pointer(make_client):
    # A real press is hover and active at once, and pressed looks layer over hover, so a
    # forced Pressed carries is-hover too. Each captioned specimen carries its state's class.
    page = parse(make_client().get("/design").text)
    pressed = [n for n in page.iter() if "is-pressed" in _classes(n)]
    assert pressed
    assert all("is-hover" in _classes(n) for n in pressed), pressed
    want = {"Hover": "is-hover", "Pressed": "is-pressed", "Focus": "is-focus"}
    captions = [n for n in page.iter() if "design-state-label" in _classes(n) and n.text in want]
    assert captions
    for caption in captions:
        specimen = caption.parent
        assert specimen is not None
        assert [n for n in specimen.iter() if want[caption.text] in _classes(n)], caption.text
        if caption.text == "Pressed":
            assert [n for n in specimen.iter() if {"is-hover", "is-pressed"} <= _classes(n)]


def test_gallery_states_cover_the_breadcrumb_and_a_reason_host(make_client):
    # A breadcrumb link and a disabled button's reason host (the element that takes the
    # focus there) have state rules too, so the States card draws them forced.
    states = _section(parse(make_client().get("/design").text), "States")
    (crumbs,) = states.find_all(role="navigation", name="Breadcrumb states")
    links = crumbs.find_all(role="link")
    assert [a.text for a in links] == ["Rest", "Hover", "Focus"]
    assert ["is-hover" in _classes(a) for a in links] == [False, True, False]
    assert ["is-focus" in _classes(a) for a in links] == [False, False, True]
    assert [n for n in crumbs.iter() if n.attrs.get("aria-current") == "page"]
    hosts = [n for n in states.iter() if {"tip-host", "is-focus"} <= _classes(n)]
    assert hosts and all(n.attrs.get("tabindex") == "0" for n in hosts), hosts
    for host in hosts:
        (button,) = host.find_all(role="button")
        assert "disabled" in button.attrs and "is-focus" not in _classes(button)


# The waits (ui-refinement.md#other-waits): each drawn as its page draws it.


def _captioned(card):
    """Each specimen in ``card`` by its caption: caption -> the specimen's node."""
    return {
        n.text: n.parent
        for n in card.iter()
        if "design-state-label" in _classes(n) and n.parent is not None
    }


def test_gallery_task_panel_covers_every_state_and_both_bars(make_client):
    card = _section(parse(make_client().get("/design").text), "Task Panel")
    shown = _captioned(card)
    for caption in ("Queued", "Indeterminate", "Determinate", "Finished", "Failed", "Unfinished"):
        assert caption in shown, (caption, list(shown))
    assert [c for c in shown if c.startswith("Live, ")] == ["Live, steps", "Live, no steps"]

    def bar(caption):
        (b,) = [n for n in shown[caption].iter() if n.attrs.get("role") == "progressbar"]
        return b

    assert "aria-valuenow" not in bar("Indeterminate").attrs
    assert bar("Determinate").attrs["aria-valuenow"] == "2"
    assert bar("Determinate").attrs["aria-valuemax"] == "8"


def test_gallery_inline_status_shows_the_file_page_sequence(make_client):
    """The file page's status beside Save (static/lab.js): checking and saving spin, then
    Saved with its check. Drawn in that order, with the page's words."""
    card = _section(parse(make_client().get("/design").text), "Inline Status")
    (row,) = [n for n in card.iter() if n.attrs.get("aria-label") == "Checking, saving, saved"]
    shown = _captioned(row)
    assert list(shown) == ["Checking", "Saving", "Saved"]
    words = {c: [n for n in s.iter() if "inline-status" in _classes(n)] for c, s in shown.items()}
    texts = {c: st.text for c, (st,) in words.items()}
    assert texts == {"Checking": "Checking…", "Saving": "Saving…", "Saved": "Saved"}
    spins = {
        c: bool([n for n in st.iter() if "inline-spinner" in _classes(n)])
        for c, (st,) in words.items()
    }
    assert spins == {"Checking": True, "Saving": True, "Saved": False}
    (saved,) = words["Saved"]
    assert "inline-status-success" in _classes(saved)
    assert [u for u in saved.iter() if u.tag == "use" and u.attrs["href"].endswith("#circle-check")]


def test_gallery_query_wait_is_the_sql_pages_skeleton_then_panel(make_client):
    """SQL Run (sql.html): the result is a skeleton table at first, and from 2 s a task panel
    with no record to poll, here naming a table built on first use."""
    card = _section(parse(make_client().get("/design").text), "Query Wait")
    shown = _captioned(card)
    assert list(shown) == ["At first", "From 2 s"]
    skeletons = [n for n in shown["At first"].iter() if "skeleton-rows" in _classes(n)]
    assert skeletons and skeletons[0].attrs["aria-busy"] == "true"
    (panel,) = [n for n in shown["From 2 s"].iter() if n.tag == "section"]
    assert panel.attrs["data-state"] == "running"
    assert "data-progress-url" not in panel.attrs  # nothing to poll
    assert panel.by_id(panel.attrs["aria-labelledby"]).text == "Running Query"
    (step,) = [n for n in panel.iter() if "data-task-step" in n.attrs]
    assert step.text == "Building source.demo_rates"
    (bar,) = [n for n in panel.iter() if n.attrs.get("role") == "progressbar"]
    assert "aria-valuenow" not in bar.attrs


def test_gallery_cleanup_wait_is_the_skeleton_dialog(make_client):
    """Cleanup's confirm while core's plan is fetched (lab.html's #cleanup-skeleton): the
    real dialog's band and title, a skeleton plan, and only Cancel."""
    card = _section(parse(make_client().get("/design").text), "Cleanup Wait")
    (dialog,) = card.find_all(role="dialog")
    assert "open" in dialog.attrs
    assert dialog.name == "Cleanup: this tears down the lab"
    assert dialog.attrs["data-effect"] == "tears-down"
    assert [n for n in dialog.iter() if n.attrs.get("aria-busy") == "true"]
    assert [b.name for b in dialog.find_all(role="button")] == ["Cancel"]


# The Labs pages' components (ui-refinement.md#labs), drawn by their own macros.


def _regions(card):
    """Each named region in ``card`` by its name: a pipeline is a section its heading names."""
    return {n.name: n for n in card.find_all(role="region")}


def _stage(pipeline, name):
    (stage,) = [li for li in pipeline.find_all(role="listitem") if li.name == name]
    return stage


def test_gallery_pipeline_specimens(make_client):
    card = _section(parse(make_client().get("/design").text), "Pipeline")
    shown = _captioned(card)
    assert list(shown) == [
        "Current", "Out of date", "Missing files", "Spec missing", "Not checked", "Read-only"
    ]  # fmt: skip
    pipelines = {c: [n for n in s.iter() if n.role == "region"] for c, s in shown.items()}
    assert all(len(p) == 1 for p in pipelines.values()), pipelines
    for caption, (pipeline,) in pipelines.items():
        stages = [li.name for li in pipeline.find_all(role="listitem")]
        assert stages == ["Inputs", "Bound", "Deployed"], (caption, stages)
    # Inert: the specimens' commands post nowhere (htmx is off inside).
    for button in card.find_all(role="button"):
        assert any("hx-disable" in a.attrs for a in _ancestors(button)), button


def test_gallery_pipeline_current_has_every_command_and_no_mark(make_client):
    card = _section(parse(make_client().get("/design").text), "Pipeline")
    (pipeline,) = [n for n in _captioned(card)["Current"].iter() if n.role == "region"]
    names = [b.name.split(":")[0] for b in pipeline.find_all(role="button")]
    assert names == ["Discover", "Build", "Deploy", "Cleanup"]
    assert not [n for n in pipeline.iter() if "data-stale" in n.attrs]
    assert not [n for n in pipeline.iter() if "badge" in _classes(n)]  # current is quiet


def test_gallery_pipeline_out_of_date(make_client):
    from fabricgym_studio.lab_routes import STALE_BOUND, STALE_DEPLOYED

    card = _section(parse(make_client().get("/design").text), "Pipeline")
    (pipeline,) = [n for n in _captioned(card)["Out of date"].iter() if n.role == "region"]
    assert [n.text for n in pipeline.iter() if "badge" in _classes(n)] == ["Out of date"]
    bound = _stage(pipeline, "Bound")
    (note,) = [n for n in bound.iter() if "stage-note" in _classes(n)]
    assert "data-stale" in note.attrs and note.text == STALE_BOUND  # the rail's warning dot
    deployed = _stage(pipeline, "Deployed")
    lines = [n for n in deployed.iter() if "stage-line" in _classes(n)]
    assert len(lines) == 3
    cleanups = [b for b in deployed.find_all(role="button") if b.name.startswith("Cleanup")]
    assert len(cleanups) == 3  # one per deployed file
    assert [b.name.split(":")[0] for b in lines[0].find_all(role="button")] == ["Deploy", "Cleanup"]
    assert STALE_DEPLOYED in lines[0].text
    assert sum("by hash" in line.text for line in lines) == 1
    # A long name is cut to its line, its whole text in a tip.
    long = [n for n in pipeline.iter() if "truncate-host" in _classes(n) and len(n.raw_text) > 60]
    assert long


def test_gallery_pipeline_missing_files_and_read_only(make_client):
    card = _section(parse(make_client().get("/design").text), "Pipeline")
    shown = _captioned(card)
    (missing,) = [n for n in shown["Missing files"].iter() if n.role == "region"]
    gaps = [n.text for n in missing.iter() if {"node", "missing"} <= _classes(n)]
    assert gaps == ["no site file", "not discovered yet", "not built yet", "not deployed"]
    assert [b.name.split(":")[0] for b in missing.find_all(role="button")] == ["Build"]
    (read_only,) = [n for n in shown["Read-only"].iter() if n.role == "region"]
    assert read_only.find_all(role="button") == []
    assert read_only.find_all(role="link")  # its files still open


def test_gallery_pipeline_spec_missing_and_not_checked(make_client):
    """A pipeline with no spec file (S18) and one whose lab's check failed (P10), found by
    their badges' words: Spec missing warns and its Build is off with the reason; Not
    checked is neutral and changes no command."""
    from fabricgym_studio.lab_page_routes import NO_SPEC

    card = _section(parse(make_client().get("/design").text), "Pipeline")
    shown = _captioned(card)
    (ghost,) = [n for n in shown["Spec missing"].iter() if n.role == "region"]
    badges = [n for n in ghost.iter() if "badge" in _classes(n)]
    assert [(b.text, "badge-warning" in _classes(b)) for b in badges] == [("Spec missing", True)]
    inputs = _stage(ghost, "Inputs")
    assert "data-warn" in inputs.attrs
    gaps = [n.text for n in inputs.iter() if {"node", "missing"} <= _classes(n)]
    assert gaps == ["no spec file"]
    (build,) = [b for b in ghost.find_all(role="button") if b.name.startswith("Build")]
    assert "disabled" in build.attrs and NO_SPEC in build.parent.description
    (unchecked,) = [n for n in shown["Not checked"].iter() if n.role == "region"]
    badges = [n for n in unchecked.iter() if "badge" in _classes(n)]
    assert [(b.text, "badge-neutral" in _classes(b)) for b in badges] == [("Not checked", True)]
    assert not [b for b in unchecked.find_all(role="button") if "disabled" in b.attrs]


def test_gallery_create_card_is_the_lab_pages(make_client):
    card = parse(make_client().get("/design").text).find(role="region", name="Create")
    forms = card.find_all(tag="form")
    labels = [n.text for f in forms for n in f.iter() if "form-label" in _classes(n)]
    assert labels == ["Pipeline", "Site", "Fabric Spec"]
    # M4: the selects sit in their label's box, and the commands are the fields' height.
    assert all("inline-field" in _classes(n.parent) for n in forms[0].iter() if n.tag == "select")
    assert all("btn-md" in _classes(b) for f in forms for b in f.find_all(role="button"))
    selects = [n for n in forms[0].iter() if n.tag == "select"]
    assert [field_label(s) for s in selects] == ["Pipeline Spec", "Pipeline Site"]
    from fabricgym_studio.lab.effects import EFFECTS

    local = EFFECTS["local"][1]
    names = [b.name for b in card.find_all(role="button")]
    assert names == [f"Build: {local}", f"Create: {local}", f"Create: {local}"]
    assert card.text.count(local) == 1  # one legend, the buttons quiet
    assert all(any("hx-disable" in a.attrs for a in _ancestors(f)) for f in forms)


def test_gallery_labs_list_has_a_row_per_status(make_client):
    card = _section(parse(make_client().get("/design").text), "Labs List")
    (table,) = card.find_all(role="table")
    rows = table_rows(table)
    status = [r["Status"].text for r in rows]
    assert status[0] == "Up to date"
    assert status[1].startswith("Directory missing ")  # its reason under it
    assert [n for n in rows[1]["Status"].iter() if "is-stacked" in _classes(n)]
    assert status[2].startswith("Deploy running ")
    (elapsed,) = [n for n in rows[2]["Status"].iter() if "data-elapsed" in n.attrs]
    assert elapsed.attrs["data-started-at"] and elapsed.text
    assert status[3:5] == ["3 out of date", "Up to date"]
    assert status[5].startswith("Check failed ")
    # Nothing to check: a dash, and why in a tip that opens on hover and focus.
    rows[6]["Status"].find(text="\N{EN DASH}")
    tip = rows[6]["Status"].find(role="img", name="No out-of-date check")
    assert tip.attrs["tabindex"] == "0" and tip.description == NO_CHECK
    assert [r["Lab"].find_all(role="link")[0].text for r in rows][:2] == ["Workspace", "old-lab"]


def test_gallery_shows_the_stacked_options(make_client):
    page = parse(make_client().get("/design").text)
    shown = _captioned(_section(page, "Status Badges"))
    assert [n for n in shown["Reason, beside"].iter() if "badge-with-reason" in _classes(n)]
    (stacked,) = [n for n in shown["Reason, stacked"].iter() if "badge-with-reason" in _classes(n)]
    assert "is-stacked" in _classes(stacked)
    grids = [n for n in _section(page, "Form Grid").iter() if "form-grid" in _classes(n)]
    assert ["is-stacked" in _classes(g) for g in grids] == [False, True]


def test_gallery_shows_a_wrapped_chip_in_a_narrow_host(make_client):
    """chip(wrap=true)'s specimen: its caption, the long sample whole (no tip, nothing
    cut) on a wrapped chip inside the narrow box, so the gallery shows it on more lines."""
    from fabricgym_studio.design_routes import LONG_SAMPLE

    page = parse(make_client().get("/design").text)
    (caption,) = [n for n in page.iter() if "design-label" in _classes(n) and n.text == "Wrapped"]
    link = caption.parent.find(role="link")
    assert "chip-wrap" in _classes(link)
    assert link.name == f"{LONG_SAMPLE} 12 min"
    assert "design-narrow" in _classes(link.parent)


def test_gallery_shows_a_path_cut_in_its_middle(make_client):
    """The middle cut's specimen (ui.truncated(middle=true)): its caption, the whole path,
    the head the ellipsis cuts and the last segment kept whole, and its unabbreviated
    path as the description."""
    page = parse(make_client().get("/design").text)
    (caption,) = [
        n for n in page.iter() if "design-label" in _classes(n) and n.text == "Cut in the middle"
    ]
    row = caption.parent
    (host,) = [n for n in row.iter() if "truncate-middle" in _classes(n)]
    assert host.text == "~/labs/racks/east/row-4/lab-one"
    head = row.find(text="~/labs/racks/east/row-4")
    tail = row.find(text="/lab-one")
    assert "truncate" in _classes(head) and "truncate" not in _classes(tail)
    assert host.description == "/home/you/labs/racks/east/row-4/lab-one"
