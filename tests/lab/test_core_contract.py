"""Contract: the installed core's own description satisfies what the studio relies on.

Runs ``fabricgym setup`` for real, so a core release that renames a kind, drops an
installation file or breaks a named schema fails here instead of in a lab page.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fabricgym_studio.lab import pipelines
from fabricgym_studio.lab.description import Description, load_description

pytestmark = pytest.mark.slow

# Kinds the studio's code names by id: the constants in ``pipelines`` (the only place the
# code spells kind ids; ``grep desc.kind( fabricgym_studio`` finds nothing else), plus
# ``credentials``, which pipelines reach through the descriptions' ``references``.
STUDIO_KINDS = {
    pipelines.SPEC,
    pipelines.SITE,
    pipelines.DISCOVERED,
    pipelines.BOUND,
    pipelines.DEPLOYED,
    "credentials",
}
STUDIO_INSTALLATION_FILES = {"labs"}


@pytest.fixture(scope="module")
def description(core_workspace: Path) -> Description:
    return load_description(core_workspace)


def test_the_ids_the_studio_names_are_the_ones_core_documents() -> None:
    assert STUDIO_KINDS == {
        "bound-topology",
        "deployed-topology",
        "site",
        "site-discovered",
        "fabric-spec",
        "credentials",
    }


def test_every_kind_a_description_entry_points_at_exists(description: Description) -> None:
    have = {k.kind for k in description.kinds}
    pointed = {i.kind for k in description.kinds for i in k.inputs}
    pointed |= {r.kind for k in description.kinds for r in k.references}
    assert pointed - have == set()


def test_every_kind_the_studio_names_exists(description: Description) -> None:
    have = {k.kind for k in description.kinds}
    assert STUDIO_KINDS - have == set()


def test_every_installation_file_the_studio_names_exists(description: Description) -> None:
    have = {f.id for f in description.installation_files}
    assert STUDIO_INSTALLATION_FILES - have == set()
    assert description.labs_file().path


def test_every_schema_the_description_names_loads(description: Description) -> None:
    names = {f.schema for f in description.installation_files} | {
        k.schema for k in description.kinds
    }
    names.discard(None)
    assert names
    for name in sorted(n for n in names if n):
        assert isinstance(description.schema(name), dict), name
