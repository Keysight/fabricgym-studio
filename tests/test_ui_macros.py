"""The primitive component macros in templates/_ui.html, read by role, accessible name
and text (docs/designs/design-language.md#components)."""

from __future__ import annotations

import json

import pytest

from tests.a11y import Node, field_label, parse


@pytest.fixture
def raw(make_client):
    """Render a template snippet with ``_ui.html`` imported as ``ui``; the HTML string."""
    env = make_client().app.state.templates.env

    def raw(call: str, **context) -> str:
        return env.from_string('{% import "_ui.html" as ui %}' + call).render(**context)

    return raw


@pytest.fixture
def render(raw):
    """As ``raw``, parsed."""

    def render(call: str, **context) -> Node:
        return parse(raw(call, **context))

    return render


def test_button_has_its_name_and_variant(render):
    doc = render('{{ ui.button("Add Lab", variant="primary") }}')
    (button,) = doc.find_all(role="button")
    assert button.name == "Add Lab"
    assert button.attrs["type"] == "button"


def test_icon_only_button_keeps_its_label_as_name(render):
    doc = render('{{ ui.button("Copy", variant="quiet", icon="copy", icon_only=true) }}')
    button = doc.find(role="button")
    assert button.name == "Copy"
    assert button.text == ""
    assert button.find_all(tag="use")[0].attrs["href"].endswith("#copy")


def test_disabled_button_with_tip_is_reachable_by_keyboard(render):
    doc = render('{{ ui.button("Deploy", disabled=true, tip="A command is running") }}')
    button = doc.find(role="button")
    assert "disabled" in button.attrs
    host = button.parent
    assert host is not None
    assert host.attrs["tabindex"] == "0"
    tip = host.by_id(host.attrs["aria-describedby"])
    assert tip is not None
    assert tip.attrs["role"] == "tooltip"
    assert tip.raw_text == "A command is running"
    # The host is named by its control alone; the tip, aria-hidden inside it so it stays out
    # of that name, is its description, read once.
    assert host.name == "Deploy"
    assert host.description == "A command is running"


def test_enabled_button_tip_is_its_description_not_its_name(render):
    doc = render('{{ ui.button("Save", tip="Writes the file") }}')
    button = doc.find(role="button")
    assert button.name == "Save"
    assert button.description == "Writes the file"
    assert "data-tip" not in button.attrs
    tip = doc.find(role="tooltip")
    assert tip.text == "Writes the file"
    assert tip not in list(button.iter())


def test_disabled_icon_only_button_without_a_reason_takes_no_focus(render):
    doc = render(
        '{{ ui.button("Previous page", variant="quiet", icon="chevron-left", icon_only=true,'
        " disabled=true) }}"
    )
    button = doc.find(role="button")
    assert "disabled" in button.attrs and button.name == "Previous page"
    assert not [n for n in doc.iter() if "tabindex" in n.attrs]
    assert not doc.find_all(role="tooltip")


def test_disabled_icon_only_reason_inside_its_label_is_still_described(render):
    # A caller's tip is a reason, even when its words happen to sit inside the label.
    doc = render(
        '{{ ui.button("Rebuild stale files", icon="refresh-cw", icon_only=true,'
        ' disabled=true, tip="stale files") }}'
    )
    button = doc.find(role="button")
    assert button.name == "Rebuild stale files"
    host = button.parent
    assert host is not None
    assert host.attrs["tabindex"] == "0"
    assert host.description == "stale files"
    assert host.by_id(host.attrs["aria-describedby"]).raw_text == "stale files"


def test_tip_ids_are_unique(render):
    doc = render(
        '{{ ui.button("A", disabled=true, tip="x") }}{{ ui.button("B", disabled=true, tip="y") }}'
    )
    ids = [n.attrs["id"] for n in doc.iter() if n.attrs.get("role") == "tooltip"]
    assert len(ids) == 2 and len(set(ids)) == 2


def test_busy_button_is_marked_busy(render):
    doc = render('{{ ui.button("Save", busy=true) }}')
    button = doc.find(role="button")
    assert button.attrs["aria-busy"] == "true"
    assert button.name == "Save"


def test_button_attrs_and_hx_vals(render):
    doc = render(
        '{{ ui.button("Run", attrs={"hx-post": "/x", "data-q": "a\\"b"}, hx_vals=v) }}',
        v={"path": 'it\'s "here"'},
    )
    button = doc.find(role="button")
    assert button.attrs["hx-post"] == "/x"
    assert button.attrs["data-q"] == 'a"b'
    assert json.loads(button.attrs["hx-vals"]) == {"path": 'it\'s "here"'}


def test_link_button_is_a_link(render):
    doc = render('{{ ui.link_button("Download", "/f?x=1", icon="download") }}')
    link = doc.find(role="link")
    assert link.name == "Download"
    assert link.attrs["href"] == "/f?x=1"


@pytest.fixture
def effects():
    from fabricgym_studio.lab.effects import EFFECTS

    return EFFECTS


def test_command_button_carries_effect_by_three_cues(render, effects):
    for effect, (icon, phrase) in effects.items():
        doc = render(f'{{{{ ui.command_button("deploy", "Deploy", "{effect}") }}}}')
        button = doc.find(role="button")
        assert button.name == f"Deploy: {phrase}"
        assert button.find_all(tag="use")[0].attrs["href"].endswith(f"#{icon}")
        assert button.attrs["data-action"] == "deploy"
        assert phrase not in button.text  # quiet: the phrase is in the name, not written
        solid = render(
            f'{{{{ ui.command_button("deploy", "Deploy", "{effect}", strength="solid") }}}}'
        ).find(role="button")
        assert phrase in solid.text
        assert solid.name == f"Deploy: {phrase}"


def test_command_button_tip_is_the_phrase_or_the_reason(render):
    doc = render('{{ ui.command_button("build", "Build", "changes-lab") }}')
    button = doc.find(role="button")
    # The phrase is already in the name, so its tip is drawn but not read twice.
    assert button.name == "Build: changes the lab"
    assert button.description == ""
    assert not doc.find_all(role="tooltip")
    # The drawn tip is aria-hidden on purpose, so its words are read from the markup.
    (drawn,) = [n for n in doc.iter() if n.raw_text == "changes the lab" and n is not button]
    assert drawn.attrs["aria-hidden"] == "true"
    assert drawn not in list(button.iter())
    doc = render(
        '{{ ui.command_button("build", "Build", "changes-lab", disabled=true,'
        ' tip="A command is running") }}'
    )
    button = doc.find(role="button")
    assert button.parent is not None
    # The reason replaces nothing: the phrase stays in the tip (#command-buttons), after the
    # command it belongs to, so it is never read as the reason's (F2 P7).
    assert button.parent.description == "Build: changes the lab. A command is running."
    assert button.name == "Build: changes the lab"


def test_command_button_hx_vals_round_trip(render):
    vals = {"action": "deploy", "path": "a \"b\" 'c'"}
    doc = render('{{ ui.command_button("deploy", "Deploy", "changes-lab", hx_vals=v) }}', v=vals)
    assert json.loads(doc.find(role="button").attrs["hx-vals"]) == vals


def test_command_button_attention_is_marked(render):
    plain = render('{{ ui.command_button("build", "Build", "changes-lab") }}').find(role="button")
    marked = render(
        '{{ ui.command_button("build", "Build", "changes-lab", attention=true) }}'
    ).find(role="button")
    assert len(marked.find_all(tag="span")) == len(plain.find_all(tag="span")) + 1


def test_effect_legend_lists_effects_in_order(render, effects):
    doc = render('{{ ui.effect_legend(["tears-down", "local"]) }}')
    assert doc.text == f"{effects['local'][1]} {effects['tears-down'][1]}"
    hrefs = [u.attrs["href"].rsplit("#", 1)[1] for u in doc.find_all(tag="use")]
    assert hrefs == [effects["local"][0], effects["tears-down"][0]]


def test_status_badge_words(render):
    assert render('{{ ui.status_badge("run", "live") }}').text == "Live"
    assert render('{{ ui.status_badge("pipeline", "stale") }}').text == "Out of date"
    assert render('{{ ui.status_badge("pipeline", "current") }}').find_all() == []
    (target,) = render('{{ ui.status_badge("pipeline", "current", id="x") }}').find_all()
    assert target.attrs["id"] == "x"
    assert target.text == ""


def test_status_badge_label_overrides_the_word(render, raw):
    doc = render('{{ ui.status_badge("pipeline", "stale", label="3 out of date") }}')
    assert doc.text == "3 out of date"
    # Tone and motion stay the mapping's: only the words differ from the plain badge.
    for kind, state, word in (("pipeline", "stale", "Out of date"), ("task", "running", "Running")):
        labelled = raw(f'{{{{ ui.status_badge("{kind}", "{state}", label="New words") }}}}')
        plain = raw(f'{{{{ ui.status_badge("{kind}", "{state}") }}}}')
        assert labelled.replace("New words", word) == plain


def test_unknown_state_is_neutral_with_its_text(render):
    from fabricgym_studio.ui import Badge, badge_for

    assert badge_for("run", "paused") == Badge("neutral", "paused")
    assert badge_for("run", None) is None
    assert badge_for("run", "") is None
    assert render('{{ ui.status_badge("run", "paused") }}').text == "paused"


def test_reason_is_visible_text(render):
    doc = render('{{ ui.status_badge("task", "failed", reason="exit 2") }}')
    badge = doc.find(text="Failed")
    assert badge.parent is not None
    assert "exit 2" in badge.parent.text
    assert not any("exit 2" in n.attrs.get("title", "") for n in doc.iter())


def test_swap_attributes_ride_with_the_id(render):
    """An out-of-band swap needs hx-swap-oob on the element that has the id, with or
    without a reason (the reason wraps the badge)."""
    for call in (
        'ui.status_badge("pipeline", "stale", id="s1", attrs={"hx-swap-oob": "true"})',
        'ui.status_badge("pipeline", "error", reason="boom", id="s1", attrs={"hx-swap-oob": "true"})',
        'ui.status_badge("pipeline", "current", id="s1", attrs={"hx-swap-oob": "true"})',
    ):
        doc = render("{{ " + call + " }}")
        target = doc.by_id("s1")
        assert target is not None and target.parent is doc, call
        assert target.attrs.get("hx-swap-oob") == "true", call


def test_banner_roles(render):
    danger = render('{{ ui.banner("danger", title="Could not save") }}')
    assert danger.find(role="alert").text == "Could not save"
    warning = render(
        '{% set acts %}{{ ui.button("Reload") }}{% endset %}'
        '{% call ui.banner("warning", title="Out of date", actions=acts) %}Rebuild it.{% endcall %}'
    )
    status = warning.find(role="status")
    assert "Out of date" in status.text and "Rebuild it." in status.text
    assert status.find(role="button").name == "Reload"
    assert status.find_all(tag="use")[0].attrs["href"].endswith("#circle-alert")


def test_tag_and_chip(render):
    assert render('{{ ui.tag("read-only") }}').text == "read-only"
    tipped = render('{{ ui.tag("shipped", tip="Comes with core") }}')
    (host,) = [n for n in tipped.iter() if "aria-describedby" in n.attrs]
    assert host.attrs["tabindex"] == "0"
    assert host.name == "shipped" and host.description == "Comes with core"
    chip = render('{{ ui.chip("run-1", "/runs/run-1", meta="2 min") }}').find(role="link")
    assert chip.attrs["href"] == "/runs/run-1"
    assert chip.text == "run-1 2 min"


def test_card_empty_state_well(render):
    card = render('{% call ui.card(title="Files") %}<p>body</p>{% endcall %}')
    assert card.find(role="heading").text == "Files"
    empty = render('{{ ui.empty_state("No runs yet.") }}')
    assert empty.text == "No runs yet."
    assert empty.find(tag="use").attrs["href"].endswith("#inbox")
    well = render('{% call ui.well(attrs={"id": "out", "class": "output"}) %}a < b{% endcall %}')
    pre = well.find(tag="pre")
    assert pre.attrs["id"] == "out" and "output" in pre.attrs["class"].split()
    assert pre.text == "a < b"


def test_card_actions_share_the_title_row(render):
    """``actions`` is a pre-rendered right group on the card's header row, beside the
    title; the caller's content follows the row."""
    doc = render(
        '{% call ui.card(title="GPU utilization", actions=ui.link_button("Show SQL", "/sql",'
        ' variant="quiet", size="sm"), attrs={"id": "c"}) %}<p>body</p>{% endcall %}'
    )
    (card,) = doc.find_all(tag="section")
    head, rest = [c for c in card.children if isinstance(c, Node)]
    assert head.attrs["class"] == "card-header"
    title, actions = [c for c in head.children if isinstance(c, Node)]
    assert title.tag == "h2" and title.text == "GPU utilization"
    assert "card-title" in title.attrs["class"].split()
    assert actions.attrs["class"] == "card-actions"
    assert actions.find(role="link").name == "Show SQL"
    assert rest.text == "body"


def test_card_without_actions_keeps_its_bare_title(render):
    (card,) = render('{% call ui.card(title="Files") %}x{% endcall %}').find_all(tag="section")
    assert card.children[0].tag == "h2"
    assert not [n for n in card.iter() if "card-header" in n.attrs.get("class", "")]


def test_a_details_card_draws_its_summary_as_the_header_row(render):
    """With el="details", ``title`` and ``actions`` make the summary the card's header row,
    so the row stays in view while the card is folded."""
    doc = render(
        '{% call ui.card(el="details", title="Link Utilisation", actions=ui.link_button("Open",'
        ' "/r", variant="quiet", size="sm"), attrs={"class": "report"}) %}<p>body</p>{% endcall %}'
    )
    (card,) = doc.find_all(tag="details")
    assert card.attrs["class"].split() == ["card", "report"]
    summary, rest = [c for c in card.children if isinstance(c, Node)]
    assert summary.tag == "summary" and summary.attrs["class"] == "card-header"
    assert summary.text == "Link Utilisation Open"  # the title, then the actions
    assert summary.name == "Link Utilisation"  # named by the title alone, not its actions
    (chevron,) = [n for n in summary.children if isinstance(n, Node) and n.tag == "svg"]
    assert chevron.hidden  # the disclosure icon is not read
    (title,) = [n for n in summary.iter() if "card-title" in n.attrs.get("class", "").split()]
    assert title.text == "Link Utilisation" and title.role is None  # no heading in a summary
    (actions,) = [
        n
        for n in summary.children
        if isinstance(n, Node) and n.attrs.get("class") == "card-actions"
    ]
    assert actions.find(role="link").name == "Open"
    assert rest.text == "body"
    bare = render('{% call ui.card(el="details", title="Folded") %}x{% endcall %}').find(
        tag="summary"
    )
    assert bare.text == "Folded" and not [
        n for n in bare.iter() if n.attrs.get("class") == "card-actions"
    ]


def test_a_details_cards_title_id_names_its_summary(render):
    doc = render(
        '{% call ui.card(el="details", title="A", title_id="report-x-a") %}x{% endcall %}'
        '{% call ui.card(el="details", title="B") %}x{% endcall %}'
        '{% call ui.card(el="details", title="C") %}x{% endcall %}'
    )
    summaries = doc.find_all(tag="summary")
    assert [s.name for s in summaries] == ["A", "B", "C"]
    ids = [s.attrs["aria-labelledby"] for s in summaries]
    assert ids[0] == "report-x-a" and len(set(ids)) == 3  # made ids are unique
    assert all(doc.by_id(i).tag == "span" for i in ids)


def test_a_details_card_without_a_title_leaves_the_summary_to_the_caller(render):
    doc = render('{% call ui.card(el="details") %}<summary>Own</summary>x{% endcall %}')
    (summary,) = doc.find_all(tag="summary")
    assert summary.text == "Own" and "class" not in summary.attrs


def test_switch_is_a_native_checkbox_read_as_a_switch(render):
    doc = render(
        '{{ ui.switch("Show findings", name="findings", checked=true,'
        ' attrs={"data-findings-toggle": "", "id": "f"}) }}'
    )
    (box,) = doc.find_all(role="switch")
    assert box.tag == "input" and box.attrs["type"] == "checkbox"
    assert field_label(box) == "Show findings"
    assert box.attrs["name"] == "findings" and "checked" in box.attrs
    assert "data-findings-toggle" in box.attrs and box.attrs["id"] == "f"
    assert "switch" in box.attrs["class"].split()
    plain = render('{{ ui.switch("Wrap") }}').find(role="switch")
    assert "checked" not in plain.attrs and "name" not in plain.attrs
    off = render('{{ ui.switch("Wrap", attrs={"disabled": "", "class": "is-focus"}) }}').find(
        role="switch"
    )
    assert "disabled" in off.attrs and off.attrs["class"].split() == ["switch", "is-focus"]


def test_sort_header_is_a_button_in_a_th_that_carries_aria_sort(render):
    """I2: a sortable header sorts from the keyboard. The th keeps data-col and aria-sort
    (static/app.js); the button inside is named by the label, its arrows decorative; the
    sub line (a column's type) is under it, outside its name."""
    doc = render(
        '<table><thead><tr>{{ ui.sort_header("size", 1, sub="int64") }}'
        '{{ ui.sort_header("Run", 0, attrs={"aria-sort": "descending", "class": "num"}) }}'
        "</tr></thead></table>"
    )
    size, run = doc.find_all(tag="th")
    assert size.attrs["data-col"] == "1" and "aria-sort" not in size.attrs
    (button,) = size.find_all(role="button")
    assert button.name == "size" and button.attrs["type"] == "button"
    assert "sort-btn" in button.attrs["class"].split() and "aria-sort" not in button.attrs
    icons = [n for n in button.iter() if n.tag == "svg"]
    assert len(icons) == 2 and all(i.attrs["aria-hidden"] == "true" for i in icons)
    assert "int64" in size.text and "int64" not in button.text
    assert run.attrs["aria-sort"] == "descending" and run.attrs["data-col"] == "0"
    assert "num" in run.attrs["class"].split()
    assert run.find(role="button").name == "Run"


def test_skeleton_is_busy_and_hidden(render):
    for shape in ("text", "badge", "chart", "rows"):
        doc = render(f'{{{{ ui.skeleton("{shape}", lines=3) }}}}')
        (outer,) = doc.children
        assert isinstance(outer, Node)
        assert outer.attrs["aria-busy"] == "true"
        blocks = list(outer.iter())
        assert blocks and all(b.attrs.get("aria-hidden") == "true" for b in blocks)


def test_inline_skeleton_is_phrasing_content(render):
    # A badge skeleton sits inside a <span> or a heading, where a <div> is invalid.
    doc = render('<h2>Pipelines <span>{{ ui.skeleton("badge") }}</span></h2>')
    skeleton = next(n for n in doc.iter() if n.attrs.get("aria-busy") == "true")
    assert {n.tag for n in [skeleton, *skeleton.iter()]} == {"span"}


def test_inline_status(render):
    doc = render('{{ ui.inline_status("success", "Saved") }}')
    assert doc.text == "Saved"
    assert doc.find(tag="use").attrs["href"].endswith("#circle-check")
    spinning = render('{{ ui.inline_status("info", "Saving", spin=true) }}')
    assert spinning.find(tag="use").attrs["href"].endswith("#loader-circle")


def test_icon_markup(render):
    (svg,) = render('{{ ui.icon("eye") }}').find_all(tag="svg")
    assert svg.attrs["aria-hidden"] == "true"
    assert "/static/vendor/lucide/sprite.svg?v=" in svg.find(tag="use").attrs["href"]
    labelled = render('{{ ui.icon("lock", label="Read-only") }}').find(role="img")
    assert labelled.name == "Read-only"
    assert "aria-hidden" not in labelled.attrs


def test_tone_icons_are_the_status_icons():
    from fabricgym_studio.ui import TONE_ICONS

    assert TONE_ICONS == {
        "success": "circle-check",
        "warning": "circle-alert",
        "danger": "circle-x",
        "info": "info",
    }


# Structure ---------------------------------------------------------------------


def test_page_header_breadcrumb_and_title(render):
    doc = render(
        '{% set acts %}{{ ui.button("Rebuild", variant="primary") }}{% endset %}'
        '{% call ui.page_header("lab1", crumbs=[("Labs", "/labs"), ("lab1", none)],'
        ' badge=ui.status_badge("pipeline", "stale"), meta="~/labs/lab1", actions=acts) %}'
        '{{ ui.tabs([("a", "Overview", "/a")], "a", "Lab") }}{% endcall %}'
    )
    crumbs = doc.find(role="navigation", name="Breadcrumb")
    assert [a.text for a in crumbs.find_all(role="link")] == ["Labs"]
    assert crumbs.find(role="link").attrs["href"] == "/labs"
    assert "lab1" in crumbs.text and crumbs.text.endswith("lab1")
    (h1,) = doc.find_all(tag="h1")
    assert h1.text == "lab1"
    assert "Out of date" in doc.text and "~/labs/lab1" in doc.text
    assert doc.find(role="button").name == "Rebuild"
    assert doc.find(role="navigation", name="Lab").find(role="link").text == "Overview"


def test_page_header_copy_sits_beside_the_title(render):
    """RD4: ``copy`` puts ui.copyable's Copy beside the title, which is what it copies
    (data-copy-source): the id is drawn once, and the heading's name stays the id."""
    doc = render('{{ ui.page_header("20261110-0930-demo", mono=true, copy="Copy Run Id") }}')
    (h1,) = doc.find_all(tag="h1")
    assert h1.name == "20261110-0930-demo" and "is-mono" in h1.attrs["class"].split()
    assert "data-copy-source" in h1.attrs
    copy = doc.find(role="button", name="Copy Run Id")
    assert "data-copy" in copy.attrs and h1 not in _ancestors(copy, doc)
    (host,) = [a for a in _ancestors(copy, doc) if "data-copy-host" in a.attrs]
    assert host in _ancestors(h1, doc)
    notes = [n for n in host.iter() if "data-copied" in n.attrs or "data-copy-failed" in n.attrs]
    assert len(notes) == 2 and all("hidden" in n.attrs for n in notes)
    assert doc.text == "20261110-0930-demo"  # the notes hide until a copy
    plain = render('{{ ui.page_header("Labs", copy=true) }}')
    assert plain.find(role="button", name="Copy")


def test_page_header_without_copy_has_no_copy(render):
    doc = render('{{ ui.page_header("Labs") }}')
    assert not doc.find_all(role="button")
    assert not [n for n in doc.iter() if "data-copy-host" in n.attrs]


def test_page_header_without_crumbs_has_no_breadcrumb(render):
    doc = render('{{ ui.page_header("Labs") }}')
    assert doc.find(role="heading").text == "Labs"
    assert not doc.find_all(role="navigation")


def test_section_header_count_and_action(render):
    doc = render(
        '{{ ui.section_header("Runs", count=3, action=ui.button("Add"), id="runs") }}'
        '{{ ui.section_header("Files", count=0, level=3) }}'
    )
    runs = doc.find(tag="h2")
    assert runs.text == "Runs (3)" and runs.attrs["id"] == "runs"
    assert doc.find(tag="h3").text == "Files (0)"
    assert doc.find(role="button").name == "Add"


def test_tabs_mark_current_page(render):
    doc = render(
        '{{ ui.tabs([("o", "Overview", "/o"), ("f", "Files", "/f"), ("r", "Reports", "/r")],'
        ' "f", "Run") }}'
    )
    nav = doc.find(role="navigation", name="Run")
    links = nav.find_all(role="link")
    assert [a.text for a in links] == ["Overview", "Files", "Reports"]
    current = [a for a in links if a.attrs.get("aria-current") == "page"]
    assert [a.text for a in current] == ["Files"]


def test_segmented_buttons_pressed_state(render):
    doc = render(
        '{{ ui.segmented(items, "dark", "Theme", attrs={"id": "theme-toggle"}) }}',
        items=[
            {
                "value": "light",
                "label": "Light",
                "icon": "sun",
                "attrs": {"data-theme-choice": "light"},
            },
            {"value": "dark", "label": "Dark", "icon": "moon", "icon_only": True},
        ],
    )
    group = doc.find(role="group", name="Theme")
    assert group.attrs["id"] == "theme-toggle"
    buttons = group.find_all(role="button")
    assert [b.name for b in buttons] == ["Light", "Dark"]
    assert [b.attrs["aria-pressed"] for b in buttons] == ["false", "true"]
    assert [b.attrs["data-value"] for b in buttons] == ["light", "dark"]
    assert buttons[0].attrs["data-theme-choice"] == "light"
    assert buttons[1].text == ""  # icon only: the label is the name


def test_segmented_links_mark_current(render):
    doc = render(
        '{{ ui.segmented(items, "text", "View") }}',
        items=[
            {"value": "tree", "label": "Tree", "href": "?view=tree"},
            {"value": "text", "label": "Text", "href": "?view=text"},
        ],
    )
    links = doc.find(role="group", name="View").find_all(role="link")
    assert [(a.text, a.attrs.get("aria-current")) for a in links] == [
        ("Tree", None),
        ("Text", "page"),
    ]
    assert not doc.find_all(role="button")


def test_form_row_error_replaces_help(render):
    field = '<input id="site" name="site">'
    ok = render(
        '{% call ui.form_row("Site", for_id="site", help="Letters and dashes.") %}'
        + field
        + "{% endcall %}"
    )
    assert ok.find(tag="label").attrs["for"] == "site"
    assert "Letters and dashes." in ok.text
    assert not ok.find_all(role="alert")
    bad = render(
        '{% call ui.form_row("Site", for_id="site", help="Letters and dashes.",'
        ' error="Already exists.", action=ui.button("Create"), el="form",'
        ' attrs={"hx-post": "/x"}) %}' + field + "{% endcall %}"
    )
    form = bad.find(tag="form")
    assert form.attrs["hx-post"] == "/x"
    alert = form.find(role="alert")
    assert alert.text == "Already exists."
    assert alert.find(tag="use").attrs["href"].endswith("#circle-x")
    assert "Letters and dashes." not in bad.text
    assert form.find(role="button").name == "Create"


def test_form_grid_holds_rows(render):
    doc = render(
        '{% call ui.form_grid(attrs={"id": "create"}) %}'
        '{% call ui.form_row("Site", for_id="s", el="form") %}<input id="s">{% endcall %}'
        '{% call ui.form_row("Fabric Spec", for_id="f", el="form") %}<input id="f">{% endcall %}'
        "{% endcall %}"
    )
    grid = doc.by_id("create")
    assert grid is not None
    assert [f.find(tag="label").text for f in grid.find_all(tag="form")] == ["Site", "Fabric Spec"]


def test_kv_list_pairs(render):
    doc = render(
        '{{ ui.kv_list([("Root", "~/labs/lab1"), ("State", ui.status_badge("run", "live"))]) }}'
    )
    dl = doc.find(tag="dl")
    assert [n.text for n in dl.find_all(tag="dt")] == ["Root", "State"]
    assert [n.text for n in dl.find_all(tag="dd")] == ["~/labs/lab1", "Live"]


def test_pager_keeps_both_controls(render):
    first = render('{{ ui.pager(1, 9, next_attrs={"hx-get": "/runs?page=2"}) }}')
    prev = first.find(role="button", name="Previous page")
    nxt = first.find(role="button", name="Next page")
    assert "disabled" in prev.attrs
    assert "disabled" not in nxt.attrs and nxt.attrs["hx-get"] == "/runs?page=2"
    assert "Page 1 of 9" in first.text
    last = render('{{ ui.pager(9, 9, prev_attrs={"hx-get": "/runs?page=8"}) }}')
    assert "disabled" in last.find(role="button", name="Next page").attrs
    assert "disabled" not in last.find(role="button", name="Previous page").attrs


def test_pager_posts_each_sides_values_as_json(render):
    doc = render(
        '{{ ui.pager(2, 3, prev_attrs={"hx-post": "/r"}, next_attrs={"hx-post": "/r"},'
        ' prev_vals={"page": 0}, next_vals={"page": 2, "q": "it\'s \\"x\\""}) }}'
    )
    prev = doc.find(role="button", name="Previous page")
    nxt = doc.find(role="button", name="Next page")
    assert json.loads(prev.attrs["hx-vals"]) == {"page": 0}
    assert json.loads(nxt.attrs["hx-vals"]) == {"page": 2, "q": 'it\'s "x"'}
    # A disabled side posts nothing, so it carries no values either.
    last = render('{{ ui.pager(3, 3, prev_attrs={"hx-post": "/r"}, next_vals={"page": 3}) }}')
    assert "hx-vals" not in last.find(role="button", name="Next page").attrs


def test_table_wraps_and_keeps_attrs(render):
    doc = render(
        '{% call ui.table(attrs={"class": "sortable", "id": "t"}, dense=true) %}'
        '<thead><tr><th>Name</th><th class="num">Bytes</th></tr></thead>'
        '<tbody><tr><td>a</td><td class="num">12</td></tr></tbody>{% endcall %}'
    )
    table = doc.find(role="table")
    assert table.attrs["id"] == "t"
    assert "sortable" in table.attrs["class"].split()  # app.js selects table.sortable
    assert table.parent is not None and table.parent.tag == "div"
    assert [th.text for th in table.find_all(tag="th")] == ["Name", "Bytes"]


def test_dialog_has_title_and_footer(render):
    doc = render(
        '{% set foot %}{{ ui.button("Cancel", attrs={"data-close-dialog": ""}) }}'
        '{{ ui.button("Deploy", variant="primary", attrs={"data-action": "deploy"}) }}{% endset %}'
        '{% call ui.dialog("Deploy lab1", icon="file-pen", width="lg", band="changes-lab",'
        ' footer=foot, attrs={"id": "d"}) %}<p>Body text.</p>{% endcall %}'
    )
    dialog = doc.find(role="dialog")
    assert dialog.name == "Deploy lab1"
    assert dialog.attrs["id"] == "d"
    assert dialog.find(role="heading").text == "Deploy lab1"
    assert "Body text." in dialog.text
    names = [b.name for b in dialog.find_all(role="button")]
    assert names == ["Cancel", "Deploy"]
    # lab.js closes the dialog from its send button: dialog .dialog-actions [data-action].
    send = dialog.find(role="button", name="Deploy")
    assert any(
        "dialog-actions" in (n.attrs.get("class") or "").split() for n in _ancestors(send, dialog)
    )


def _ancestors(node: Node, stop: Node) -> list[Node]:
    out = []
    while node.parent is not None and node.parent is not stop:
        node = node.parent
        out.append(node)
    return out


# Macro API: every macro takes attrs; live roles; modifiers -----------------------


def test_caller_describedby_joins_the_tip_and_is_written_once(raw):
    html = raw('{{ ui.button("Save", tip="Writes the file", attrs={"aria-describedby": "hint"}) }}')
    assert html.count("aria-describedby") == 1
    button = parse(html).find(role="button")
    ids = button.attrs["aria-describedby"].split()
    assert "hint" in ids and len(ids) == 2
    assert parse(html).by_id(next(i for i in ids if i != "hint")).text == "Writes the file"
    # Without a tip, the caller's own id is the description, once.
    plain = raw('{{ ui.button("Go", attrs={"aria-describedby": "hint"}) }}')
    assert plain.count("aria-describedby") == 1
    assert parse(plain).find(role="button").attrs["aria-describedby"] == "hint"


def test_caller_aria_label_wins_once(raw):
    html = raw(
        '{{ ui.button("Copy", icon="copy", icon_only=true, attrs={"aria-label": "Copy the run id"}) }}'
    )
    assert html.count("aria-label") == 1
    assert parse(html).find(role="button").name == "Copy the run id"
    computed = raw('{{ ui.button("Copy", icon="copy", icon_only=true) }}')
    assert parse(computed).find(role="button").name == "Copy"


@pytest.mark.parametrize(
    "call",
    [
        'ui.inline_status("info", "Saving", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.skeleton("text", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.empty_state("None", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.tag("t", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.tag("t", tip="why", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.chip("c", "/c", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
        'ui.section_header("S", attrs={"id": "m", "class": "x", "hx-get": "/u"})',
    ],
)
def test_every_macro_takes_attrs(raw, call):
    html = raw("{{ " + call + " }}")
    target = parse(html).by_id("m")
    assert target is not None, call
    assert target.attrs["hx-get"] == "/u"
    classes = target.attrs["class"].split()
    assert "x" in classes and len(classes) >= 2, call  # merged with the component's own
    assert html.count(' id="m"') == 1, call


def test_card_class_comes_through_attrs(render):
    card = render(
        '{% call ui.card(el="details", attrs={"class": "report"}) %}<summary>s</summary>{% endcall %}'
    )
    (details,) = card.find_all(tag="details")
    assert {"card", "report"} <= set(details.attrs["class"].split())


def test_card_has_no_extra_class(raw):
    with pytest.raises(TypeError):
        raw('{% call ui.card(extra_class="report") %}x{% endcall %}')


def test_banner_live_off_is_silent(render):
    for tone in ("danger", "warning"):
        quiet = render(f'{{{{ ui.banner("{tone}", title="Failed", live="off") }}}}')
        (div,) = [
            n
            for n in quiet.iter()
            if n.tag == "div" and "banner-body" not in n.attrs.get("class", "")
        ]
        assert "role" not in div.attrs and "aria-live" not in div.attrs
        assert div.text == "Failed"
    assert (
        render('{{ ui.banner("danger", title="F", live="auto") }}').find(role="alert").text == "F"
    )
    assert render('{{ ui.banner("info", title="I") }}').find(role="status").text == "I"


def test_inline_status_live_off_is_silent(render):
    assert (
        render('{{ ui.inline_status("neutral", "Rendering") }}').find(role="status").text
        == "Rendering"
    )
    quiet = render('{{ ui.inline_status("neutral", "Rendering", spin=true, live="off") }}')
    assert not quiet.find_all(role="status")
    assert all("aria-live" not in n.attrs for n in quiet.iter())
    assert quiet.text == "Rendering"


def test_button_wrap_and_table_multiline_modifiers(render):
    wrapped = render('{{ ui.button("A long reason", size="sm", wrap=true) }}').find(role="button")
    assert "btn-wrap" in wrapped.attrs["class"].split()
    plain = render('{{ ui.button("Go") }}').find(role="button")
    assert "btn-wrap" not in plain.attrs["class"].split()
    table = render("{% call ui.table(multiline=true) %}<tbody></tbody>{% endcall %}")
    assert "table-multiline" in table.find(role="table").attrs["class"].split()
    bare = render("{% call ui.table() %}<tbody></tbody>{% endcall %}").find(role="table")
    assert "table-multiline" not in bare.attrs["class"].split()


def test_table_nowrap_and_well_modifiers(render):
    table = render("{% call ui.table(nowrap=true) %}<tbody></tbody>{% endcall %}").find(
        role="table"
    )
    assert "table-nowrap" in table.attrs["class"].split()
    plain = render("{% call ui.table() %}<tbody></tbody>{% endcall %}").find(role="table")
    assert "table-nowrap" not in plain.attrs["class"].split()
    well = render("{% call ui.well(wrap=true, capped=true) %}x{% endcall %}")
    outer = next(n for n in well.iter() if n.tag == "div")
    assert {"well", "well-wrap", "well-capped"} <= set(outer.attrs["class"].split())
    bare = next(n for n in render("{% call ui.well() %}x{% endcall %}").iter() if n.tag == "div")
    assert bare.attrs["class"].split() == ["well"]


# tests/a11y.py reads what the user is shown -------------------------------------


def test_text_leaves_out_hidden_subtrees():
    doc = parse(
        '<div id="d">Shown <span aria-hidden="true">tip</span>'
        '<p hidden>Conflict</p><p hidden="">Draft</p></div>'
        '<section hidden><p id="inner">Gone</p></section>'
    )
    div = doc.by_id("d")
    assert div is not None and div.text == "Shown"
    assert div.raw_text == "Shown tipConflictDraft"
    # Inside a hidden ancestor, nothing is shown, so find(text=...) cannot match it.
    inner = doc.by_id("inner")
    assert inner is not None and inner.text == "" and inner.raw_text == "Gone"
    assert doc.find_all(text="Gone") == []


def test_name_leaves_out_hidden_subtrees():
    doc = parse('<button>Save <span hidden>draft</span><span aria-hidden="true">*</span></button>')
    assert doc.find(role="button").name == "Save"


def test_referenced_targets_count_even_when_hidden():
    # accname: content referenced by id names or describes even when it is hidden.
    doc = parse(
        '<button aria-describedby="why">Deploy</button><span id="why" hidden>Build is running</span>'
        '<button aria-labelledby="lbl"></button><span id="lbl" hidden>Close <b>panel</b></span>'
    )
    described, labelled = doc.find_all(tag="button")
    assert described.description == "Build is running"
    assert labelled.name == "Close panel"


def test_truncated_text_keeps_its_whole_text_and_a_tip(render):
    """S12: the text is whole in the page (and so in what assistive technology reads),
    cut only by CSS; the host takes focus, so the tip showing it opens from the keys too,
    and the tip is drawn but not read a second time."""
    long = "20261110-0930-throughput-sweep-leaf-spine"
    doc = render("{{ ui.truncated(t) }}", t=long)
    (host,) = [n for n in doc.iter() if "tip-host" in n.attrs.get("class", "").split()]
    assert host.attrs["tabindex"] == "0"
    (text,) = [n for n in host.iter() if n.attrs.get("class") == "truncate"]
    (tip,) = [n for n in host.iter() if n.attrs.get("class") == "tip"]
    # The drawn tip is aria-hidden on purpose, so its words are read from the markup.
    assert text.text == long and tip.raw_text == long
    assert tip.attrs["aria-hidden"] == "true" and not doc.find_all(role="tooltip")


def test_truncated_link_is_what_takes_focus(render):
    """With ``href`` the text is a link, which takes the focus that opens the tip: the host
    is not focusable too (no control nested in another), and the caller's mark follows the
    text inside the link."""
    long = "bound/" + "x" * 80 + ".yaml"
    doc = render(
        '{% call ui.truncated(t, href="/f", link_attrs={"class": "node generated"}) %}'
        '<span class="mark"></span>{% endcall %}',
        t=long,
    )
    (host,) = [n for n in doc.iter() if "tip-host" in n.attrs.get("class", "").split()]
    assert "tabindex" not in host.attrs
    link = doc.find(role="link", name=long)
    assert link.attrs["href"] == "/f" and {"node", "generated"} <= set(link.attrs["class"].split())
    assert [n for n in link.iter() if n.attrs.get("class") == "mark"]
    (tip,) = [
        n for n in host.children if isinstance(n, type(host)) and n.attrs.get("class") == "tip"
    ]
    assert tip.raw_text == long and tip.attrs["aria-hidden"] == "true"


def _glyphs(node) -> list[str]:
    return [u.attrs["href"].rpartition("#")[2] for u in node.iter() if u.tag == "use"]


@pytest.mark.parametrize(("origin", "glyph"), [("authored", "file-text"), ("generated", "file")])
def test_file_node_leads_with_its_kinds_icon(render, origin, glyph):
    """A file node (design-language.md#data; R-F2-7): the file-kind icon, then the name in a
    link cut where its row ends; the icon is decorative, so the link's name is the file's.
    file-pen is the effect's icon, never a file's."""
    doc = render(f'{{{{ ui.file_node("sites/s1.yaml", "/f", "{origin}") }}}}')
    link = doc.find(role="link", name="sites/s1.yaml")
    assert {"node", origin} <= set(link.attrs["class"].split())
    assert _glyphs(link) == [glyph]
    svg = link.find(tag="svg")
    assert svg.attrs["aria-hidden"] == "true" and "icon-sm" in svg.attrs["class"].split()
    flat = list(link.iter())
    (text,) = [n for n in flat if n.attrs.get("class") == "truncate"]
    assert flat.index(svg) < flat.index(text)  # the icon leads


def test_file_node_keeps_its_callers_mark_and_a_missing_one_is_words(render):
    doc = render(
        '{% call ui.file_node("sites/s1.yaml", "/f", "authored") %}'
        '<span class="mark"></span>{% endcall %}'
        '{{ ui.file_node("no site file", missing=true) }}'
    )
    link = doc.find(role="link", name="sites/s1.yaml")
    assert [n for n in link.iter() if n.attrs.get("class") == "mark"]
    (gap,) = [n for n in doc.iter() if n.tag == "span" and n.text == "no site file"]
    assert gap.attrs["class"].split() == ["node", "missing"]
    assert _glyphs(gap) == [] and not doc.find_all(role="link", name="no site file")


def test_inline_field_is_one_box_holding_its_label_and_select(render):
    """A select with its own label inside its box (M4): the label is the select's one
    name, with an optional visually hidden prefix; the caller is the select."""
    doc = render(
        '{% call ui.inline_field("Spec", prefix="Pipeline") %}'
        '<select name="fabric"><option>clos</option></select>{% endcall %}'
    )
    (box,) = [n for n in doc.iter() if n.tag == "label"]
    assert box.attrs["class"].split() == ["inline-field"]
    (select,) = box.find_all(tag="select")
    assert field_label(select) == "Pipeline Spec"
    (shown,) = [n for n in box.iter() if n.attrs.get("class") == "inline-field-label"]
    hidden = [n.text for n in shown.iter() if n.attrs.get("class") == "visually-hidden"]
    assert hidden == ["Pipeline"]
    assert list(box.iter()).index(shown) < list(box.iter()).index(select)


def test_command_button_takes_the_fields_height_when_asked(render):
    """A quiet command is 28 px on the page; in a form row of 32 px fields it is md (M4)."""
    sm = render('{{ ui.command_button("build", "Build", "local") }}').find(role="button")
    md = render('{{ ui.command_button("build", "Build", "local", size="md") }}').find(role="button")
    assert "btn-sm" in sm.attrs["class"].split()
    assert {"btn-md", "command-quiet"} <= set(md.attrs["class"].split())
    assert "btn-sm" not in md.attrs["class"].split()


def test_a_truncated_chips_title_is_said_in_its_tip_not_a_native_one(render):
    """T1-M1: a truncated chip with a ``title`` shows one tip, the label then the title,
    and no native title beside it (a second, browser-drawn tip). The tip is the link's
    description, so the title is still heard."""
    long = "20261110-0930-throughput-sweep-leaf-spine"
    doc = render('{{ ui.chip(t, "/x", title="Experiment: 3 runs", truncate=true) }}', t=long)
    link = doc.find(role="link")
    assert "title" not in link.attrs
    assert link.name == long
    (tip,) = [n for n in doc.iter() if n.attrs.get("class") == "tip"]
    assert tip.raw_text == f"{long} · Experiment: 3 runs"
    assert link.description == tip.raw_text
    # Without truncate a chip keeps its native title (nothing else shows it).
    plain = render('{{ ui.chip("run-1", "/r", title="Experiment") }}').find(role="link")
    assert plain.attrs["title"] == "Experiment"


def test_a_truncated_chip_keeps_its_name_and_shows_its_label_in_a_tip(render):
    long = "20261110-0930-throughput-sweep-leaf-spine"
    doc = render('{{ ui.chip(t, "/run/x", meta="12 min", truncate=true) }}', t=long)
    link = doc.find(role="link")
    assert link.name == f"{long} 12 min" and link.attrs["href"] == "/run/x"
    (tip,) = [n for n in doc.iter() if n.attrs.get("class") == "tip"]
    assert tip.raw_text == long and tip.attrs["aria-hidden"] == "true"
    plain = render('{{ ui.chip("run-1", "/r") }}')
    assert not [n for n in plain.iter() if "tip" in n.attrs.get("class", "")]


def test_a_wrapped_chip_carries_its_modifier_and_keeps_its_whole_label(render):
    long = "20261110-0930-throughput-sweep-leaf-spine"
    doc = render('{{ ui.chip(t, "/run/x", meta="12 min", wrap=true) }}', t=long)
    link = doc.find(role="link")
    assert {"chip", "chip-wrap"} <= set(link.attrs["class"].split())
    assert link.name == f"{long} 12 min"
    assert not [n for n in doc.iter() if "tip" in n.attrs.get("class", "").split()]
    plain = render('{{ ui.chip("run-1", "/r") }}').find(role="link")
    assert "chip-wrap" not in plain.attrs["class"].split()


def test_truncate_wins_over_wrap_on_a_chip(render):
    """Both set: the chip is cut on one line with its tip, as truncate alone (the macro's
    documented precedence), never a wrapped chip inside a capped host."""
    doc = render('{{ ui.chip("a-long-label", "/r", wrap=true, truncate=true) }}')
    link = doc.find(role="link")
    assert "chip-wrap" not in link.attrs["class"].split()
    assert "truncate-host" in link.parent.attrs["class"].split()


def test_truncated_middle_keeps_the_last_part_and_tips_the_whole(render):
    """P4: a path is cut in its middle, so the part that tells two paths apart (the last
    segment) stays in view; the whole text is still in the page, the host takes focus, and
    a ``tip`` that is not the shown text (the path before ~ stood for home) is the host's
    description."""
    doc = render(
        "{{ ui.truncated(t, middle=true, tip=full) }}",
        t="~/labs/racks/lab1",
        full="/tmp/h/labs/racks/lab1",
    )
    (host,) = [n for n in doc.iter() if "tip-host" in n.attrs.get("class", "").split()]
    assert host.attrs["tabindex"] == "0"
    assert host.text == "~/labs/racks/lab1"
    # Two parts: the head, which the ellipsis cuts, and the last segment, which stays whole.
    head = doc.find(text="~/labs/racks")
    tail = doc.find(text="/lab1")
    assert "truncate" in head.attrs["class"].split()
    assert "truncate" not in tail.attrs.get("class", "").split()
    # Said once: as the description, not again in the host's own text.
    assert host.description == "/tmp/h/labs/racks/lab1"
    assert doc.by_id(host.attrs["aria-describedby"]).attrs["role"] == "tooltip"


def test_truncated_middle_without_a_separator_is_cut_at_its_end(render):
    """A text with no "/" to keep has no last segment: it is cut at its end, and its tip,
    the same words, is drawn but not read again."""
    doc = render("{{ ui.truncated(t, middle=true) }}", t="workspace")
    (host,) = [n for n in doc.iter() if "tip-host" in n.attrs.get("class", "").split()]
    (text,) = [n for n in host.iter() if "truncate" in n.attrs.get("class", "").split()]
    assert text.text == "workspace" and host.text == "workspace"
    assert not doc.find_all(role="tooltip") and "aria-describedby" not in host.attrs


@pytest.mark.parametrize(
    ("kind", "words"),
    [
        ("fabric-spec", "Fabric spec"),
        ("deployed-topology", "Deployed topology"),
        ("good_notes", "Good notes"),
        ("site", "Site"),
        ("other", "Other"),
    ],
)
def test_a_kind_reads_as_words_in_sentence_case(raw, kind, words):
    """P5 (design-language.md#status): a kind is shown as words, not its raw value; as a
    value (a Kind cell, a file's tag) the words are in sentence case."""
    assert raw("{{ k | kind_title }}", k=kind) == words


@pytest.mark.parametrize(
    ("kind", "words"),
    [
        ("fabric-spec", "Fabric Spec"),
        ("deployed-topology", "Deployed Topology"),
        ("good_notes", "Good Notes"),
        ("site", "Site"),
    ],
)
def test_a_kind_as_a_label_reads_in_title_case(raw, kind, words):
    """R-F2-10: where a kind is a label (Create's rows, ui-refinement.md#lab-page), its
    words take Title Case, from the same split as the value's."""
    assert raw("{{ k | kind_title(title=true) }}", k=kind) == words


def test_a_path_under_home_is_shown_from_tilde(raw, tmp_path, monkeypatch):
    """P4: the server's own home directory is shown as ~; a path elsewhere is unchanged."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    assert raw("{{ p | home_short }}", p=home / "labs" / "lab1") == "~/labs/lab1"
    assert raw("{{ p | home_short }}", p=str(home)) == "~"
    assert raw("{{ p | home_short }}", p=tmp_path / "homeless") == str(tmp_path / "homeless")


@pytest.mark.parametrize("root", ["/", "/."])
def test_a_home_that_is_the_filesystem_root_is_not_shortened(raw, monkeypatch, root):
    """With HOME at the filesystem root every path would be under it ("~/tmp/x"): a root
    home is no home to shorten from, so paths are shown as they are."""
    monkeypatch.setenv("HOME", root)
    assert raw("{{ p | home_short }}", p="/tmp/x") == "/tmp/x"
    assert raw("{{ p | home_short }}", p="/") == "/"


def test_toolbar_puts_the_caller_left_and_its_trail_right(render):
    """A toolbar over a table (ui-refinement.md#results): the caller's content is the left
    group, ``trail`` the right-hand group; ``attrs`` go on the bar."""
    doc = render(
        '{% call ui.toolbar(trail=ui.button("Compare Runs", variant="primary"), '
        'attrs={"class": "runs-toolbar", "id": "t"}) %}'
        '{% call ui.inline_field("State") %}<select><option>any</option></select>{% endcall %}'
        "{% endcall %}"
    )
    bar = doc.by_id("t")
    assert bar.attrs["class"].split() == ["toolbar", "runs-toolbar"]
    lead, trail = [c for c in bar.children if isinstance(c, Node)]
    assert lead.attrs["class"] == "toolbar-lead"
    assert field_label(lead.find(tag="select")) == "State"
    assert trail.attrs["class"] == "toolbar-trail"
    assert trail.find(role="button").name == "Compare Runs"


def test_toolbar_without_a_trail_has_only_its_left_group(render):
    doc = render('{% call ui.toolbar(attrs={"id": "t"}) %}<span>left</span>{% endcall %}')
    (lead,) = [c for c in doc.by_id("t").children if isinstance(c, Node)]
    assert lead.attrs["class"] == "toolbar-lead" and lead.text == "left"
