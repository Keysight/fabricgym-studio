"""The docs bundle FabricGym's docs site mounts under this plugin's catalog page."""

from importlib.metadata import entry_points
from importlib.resources import files

BUNDLE = "fabricgym_studio.docs"


def test_the_docs_entry_point_names_the_bundle_package():
    """Plugins installed next to Studio register their own ``docs`` entry
    point in the same group, so pick Studio's by its distribution."""
    (ep,) = [
        ep
        for ep in entry_points(group="fabricgym.docs", name="docs")
        if ep.dist is not None and ep.dist.name == "fabricgym-studio"
    ]
    assert ep.value == BUNDLE
    assert hasattr(ep.load(), "__path__"), "the bundle must be a package"


def test_the_bundle_is_public():
    """Studio is published, so its index page carries no `public: false`: the
    public docs build would leave the whole bundle out."""
    text = files(BUNDLE).joinpath("index.md").read_text()
    assert "public: false" not in text


def test_every_page_has_a_title():
    """A page's first `# ` heading is the title the catalog lists it by."""
    pages = [p for p in files(BUNDLE).iterdir() if p.name.endswith(".md")]
    assert {p.name for p in pages} >= {"index.md", "usage.md"}
    titles = {}
    for page in pages:
        headings = [ln for ln in page.read_text().splitlines() if ln.startswith("# ")]
        assert headings, page.name
        titles[page.name] = headings[0]
    assert titles["index.md"] == "# FabricGym Studio"
    assert titles["usage.md"] == "# Using the Dashboard"


def test_usage_has_the_plugins_anchor_and_never_shows_uv_with():
    """`PLUGINS_DOCS_URL` links to `usage.md#plugins`, and plugins are added
    only through `fabricgym-studio plugins add`, never `uv tool install --with`."""
    text = files(BUNDLE).joinpath("usage.md").read_text()
    assert "## Plugins {#plugins}" in text
    assert "--with" not in text
