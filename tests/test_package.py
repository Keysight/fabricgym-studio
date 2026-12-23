import importlib

import fabricgym
import pytest

import fabricgym_studio


@pytest.fixture(autouse=True)
def _restore_module():
    yield
    # monkeypatch has undone the patched version by now (it is torn down first),
    # so reload once more to leave the module importable for later tests.
    importlib.reload(fabricgym_studio)


def test_version():
    assert fabricgym_studio.__version__ == "1.0.0"


def test_refuses_an_old_fabricgym(monkeypatch):
    monkeypatch.setattr(fabricgym, "__version__", "0.20.0")
    with pytest.raises(ImportError, match="fabricgym 1.0 or newer"):
        importlib.reload(fabricgym_studio)


def test_accepts_a_dev_build(monkeypatch):
    monkeypatch.setattr(fabricgym, "__version__", "1.0.0.dev0")
    importlib.reload(fabricgym_studio)
