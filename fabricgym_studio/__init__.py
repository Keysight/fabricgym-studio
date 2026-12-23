"""FabricGym Studio: results dashboard and lab editor for FabricGym."""

import fabricgym
from packaging.version import Version

__version__ = "1.0.0"

REQUIRED_FABRICGYM = (1, 0)

if Version(fabricgym.__version__).release[:2] < REQUIRED_FABRICGYM:
    raise ImportError(
        "fabricgym-studio needs fabricgym 1.0 or newer; "
        f"this environment has fabricgym {fabricgym.__version__}"
    )
