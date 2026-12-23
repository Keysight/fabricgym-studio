"""What each command does to the lab, in words: the one place the phrases are spelled.

Every button and dialog that runs a command shows its effect's icon and phrase next to
the colour (``command_button`` in ``templates/_ui.html``), so the meaning survives without
colour. The icon is a Lucide name from the sprite (``static/vendor/lucide/sprite.svg``).
Templates get this mapping as ``effects``.
"""

from __future__ import annotations

EFFECTS: dict[str, tuple[str, str]] = {
    "local": ("file-pen", "writes a local file"),
    "reads-lab": ("eye", "reads the lab"),
    "changes-lab": ("triangle-alert", "changes the lab"),
    "tears-down": ("trash-2", "tears down the lab"),
}
"""Effect (as in the description) -> (Lucide icon name, phrase)."""

WRITES_NOTHING = "writes nothing"
"""The phrase of a command that runs at the ``local`` level but writes nothing: a rebuild's
Preview. It keeps that level's colour and icon;
templates get it as ``writes_nothing``, for ``command_button``'s ``phrase``."""
