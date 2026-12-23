from pathlib import Path

import pytest
from fabricgym.runs import RunEntry, RunState

from fabricgym_studio import compare_cache as cc

pytestmark = pytest.mark.unit


def _entry(run_id: str, mtime: int = 1, state: RunState = "finished") -> RunEntry:
    return RunEntry(
        run_id=run_id,
        path=Path("/x") / run_id,
        state=state,
        manifest={},
        manifest_path=None,
        reason=None,
        queryable=True,
        manifest_mtime_ns=mtime,
    )


def test_cache_lives_under_dot_fabricgym_studio(tmp_path):
    assert cc.cache_root(tmp_path) == tmp_path / ".fabricgym-studio" / "compare"


def test_key_depends_on_run_order():
    a, b = _entry("a"), _entry("b")
    assert cc.make_key([a, b], ["r1"]).digest() != cc.make_key([b, a], ["r1"]).digest()


@pytest.mark.parametrize(
    "other",
    [
        lambda: cc.make_key([_entry("a", mtime=2), _entry("b")], ["r1"]),
        lambda: cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"]),
    ],
)
def test_key_changes_with_fingerprint_and_report_set(other):
    base = cc.make_key([_entry("a"), _entry("b")], ["r1"])
    assert base.digest() != other().digest()


def test_key_changes_with_version(monkeypatch):
    base = cc.make_key([_entry("a"), _entry("b")], ["r1"])
    monkeypatch.setattr(cc, "__version__", "9.9.9")
    assert cc.make_key([_entry("a"), _entry("b")], ["r1"]).digest() != base.digest()


def test_hidden_findings_change_the_key_and_shown_keeps_the_old_digest():
    e = [_entry("a"), _entry("b")]
    shown = cc.make_key(e, ["r1"])
    hidden = cc.make_key(e, ["r1"], show_findings=False)
    assert hidden.digest() != shown.digest()
    assert "show_findings" not in shown.to_json()
    assert cc.RenderKey.from_json(hidden.to_json()) == hidden


def test_report_ids_are_order_insensitive():
    e = [_entry("a"), _entry("b")]
    assert cc.make_key(e, ["r2", "r1"]) == cc.make_key(e, ["r1", "r2"])


def test_key_round_trips_through_json():
    key = cc.make_key([_entry("a"), _entry("b")], ["r1"])
    assert cc.RenderKey.from_json(key.to_json()) == key


def _staged(tmp_path: Path, name: str = "stage") -> Path:
    staging = tmp_path / name
    staging.mkdir()
    (staging / "r1.html").write_text("<html></html>")
    cc.write_index(
        staging,
        [
            cc.ReportOutcome("r1", "R1", "rendered", "r1.html", "pass", (), None),
            cc.ReportOutcome("r2", "R2", "refused", None, None, ("no sweep",), None),
        ],
    )
    return staging


def test_promote_then_load_hits(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    target = cc.promote(_staged(tmp_path), root, key)
    assert target == root / key.digest()
    outcomes = cc.load(root, key)
    assert [o.status for o in outcomes] == ["rendered", "refused"]
    assert outcomes[1].reasons == ("no sweep",)


def test_load_misses_on_a_different_key(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    cc.promote(_staged(tmp_path), root, key)
    other = cc.make_key([_entry("b"), _entry("a")], ["r1", "r2"])
    assert cc.load(root, other) is None


def test_load_misses_when_a_listed_file_is_gone(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    target = cc.promote(_staged(tmp_path), root, key)
    (target / "r1.html").unlink()
    assert cc.load(root, key) is None


def test_load_misses_without_key_json(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    target = cc.promote(_staged(tmp_path), root, key)
    (target / cc.KEY_FILE).unlink()
    assert cc.load(root, key) is None


def test_promote_onto_an_existing_render_keeps_the_existing_one(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    first = cc.promote(_staged(tmp_path), root, key)
    second_stage = tmp_path / "stage2"
    second_stage.mkdir()
    cc.write_index(second_stage, [])
    assert cc.promote(second_stage, root, key) == first
    assert not second_stage.exists()


def test_promote_heals_a_damaged_render(tmp_path):
    root = tmp_path / "root"
    key = cc.make_key([_entry("a"), _entry("b")], ["r1", "r2"])
    target = cc.promote(_staged(tmp_path), root, key)
    (target / "r1.html").unlink()
    assert cc.load(root, key) is None
    cc.promote(_staged(tmp_path, "stage2"), root, key)
    assert cc.load(root, key) is not None
    assert (root / key.digest() / "r1.html").is_file()


def test_touch_opened_is_best_effort_on_a_missing_directory(tmp_path):
    cc.touch_opened(tmp_path / "gone", now=1000.0)


def test_touch_opened_writes_at_most_hourly(tmp_path):
    cc.touch_opened(tmp_path, now=1000.0)
    assert cc.last_opened(tmp_path) == 1000.0
    cc.touch_opened(tmp_path, now=1000.0 + cc.TOUCH_INTERVAL_S - 1)
    assert cc.last_opened(tmp_path) == 1000.0
    cc.touch_opened(tmp_path, now=1000.0 + cc.TOUCH_INTERVAL_S)
    assert cc.last_opened(tmp_path) == 1000.0 + cc.TOUCH_INTERVAL_S


def test_clear_staging_removes_only_staging(tmp_path):
    root = tmp_path / "root"
    (root / cc.STAGING_DIRNAME / "job1").mkdir(parents=True)
    (root / "abc").mkdir()
    cc.clear_staging(root)
    assert not (root / cc.STAGING_DIRNAME).exists()
    assert (root / "abc").is_dir()


@pytest.mark.parametrize(
    "text,expected",
    [("500MB", 500_000_000), ("2gb", 2_000_000_000), ("10KB", 10_000), ("7B", 7), ("1TB", 10**12)],
)
def test_parse_size(text, expected):
    assert cc.parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "5", "5XB", "-1GB", "1.5.2MB"])
def test_parse_size_rejects(text):
    with pytest.raises(ValueError):
        cc.parse_size(text)


@pytest.mark.parametrize("text,expected", [("12h", 43_200), ("30d", 2_592_000), ("2w", 1_209_600)])
def test_parse_age(text, expected):
    assert cc.parse_age(text) == expected


@pytest.mark.parametrize("text", ["", "30", "3m", "-1d"])
def test_parse_age_rejects(text):
    with pytest.raises(ValueError):
        cc.parse_age(text)


def _r(name, size, opened, runs=("a", "b")):
    return cc.Render(Path("/c") / name, size, opened, runs)


def test_plan_without_options_removes_everything():
    renders = [_r("x", 1, 0), _r("y", 1, 0)]
    assert (
        cc.plan_prune(renders, run_exists=lambda r: True, unused_for=None, max_size=None, now=0)
        == renders
    )


def test_plan_orders_orphans_then_age_then_size():
    orphan = _r("orphan", 10, 900, runs=("gone", "a"))
    unreadable = _r("unreadable", 10, 900, runs=None)
    stale = _r("stale", 10, 0)
    old = _r("old", 10, 500)
    new = _r("new", 10, 950)
    plan = cc.plan_prune(
        [new, old, stale, orphan, unreadable],
        run_exists=lambda r: r != "gone",
        unused_for=600,
        max_size=10,
        now=1000,
    )
    assert [p.path.name for p in plan] == ["orphan", "unreadable", "stale", "old"]


def test_plan_size_only_keeps_the_most_recent_that_fit():
    a, b, c = _r("a", 5, 1), _r("b", 5, 2), _r("c", 5, 3)
    plan = cc.plan_prune([a, b, c], run_exists=lambda r: True, unused_for=None, max_size=10, now=9)
    assert plan == [a]


def test_list_renders_skips_staging(tmp_path):
    (tmp_path / cc.STAGING_DIRNAME / "j").mkdir(parents=True)
    d = tmp_path / "abcd"
    d.mkdir()
    (d / "x.html").write_text("12345")
    (d / cc.KEY_FILE).write_text(
        '{"run_ids": ["a"], "fingerprints": [["a","finished",1]], "version": "1", "report_ids": []}'
    )
    renders = cc.list_renders(tmp_path)
    assert [r.path.name for r in renders] == ["abcd"]
    assert renders[0].run_ids == ("a",) and renders[0].size >= 5


def test_key_changes_with_installed_plugins():
    """A report rendered before a plugin was added is not served after it is."""
    runs = [_entry("a"), _entry("b")]
    without = cc.make_key(runs, ["r1"], {"fabricgym-studio": "0.1.0"})
    added = cc.make_key(runs, ["r1"], {"fabricgym-studio": "0.1.0", "fabricgym-kaidcb": "0.11.0"})
    upgraded = cc.make_key(
        runs, ["r1"], {"fabricgym-studio": "0.1.0", "fabricgym-kaidcb": "0.12.0"}
    )
    assert len({without.digest(), added.digest(), upgraded.digest()}) == 3
    assert cc.RenderKey.from_json(added.to_json()) == added
