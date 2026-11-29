import pytest
from onemanband.settings import Settings, load_settings


def _w(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def _load(tmp_path, pol=None, cfg=None):
    return load_settings(
        {}, "linux", policy=pol or tmp_path / "none.toml", config=cfg or tmp_path / "none2.toml"
    )


def test_defaults_when_no_files(tmp_path):
    s = _load(tmp_path)
    assert s == Settings(frozenset(), "analyze", 10, False, s.sources)
    assert set(s.sources.values()) == {"default"}


def test_user_config_applies(tmp_path):
    cfg = _w(tmp_path, "c.toml", 'deny_surfaces = ["zed"]\nuser_level = "report"\nmax_batches = 7\nrequire_lossless = true\n')
    s = _load(tmp_path, cfg=cfg)
    assert s.deny_surfaces == {"zed"} and s.user_level == "report" and s.max_batches == 7
    assert s.require_lossless and s.sources["deny_surfaces"] == "config"


def test_policy_user_cannot_widen(tmp_path):
    pol = _w(tmp_path, "p.toml", 'deny_surfaces = ["zed"]\nuser_level = "off"\nmax_batches = 3\nrequire_lossless = true\n')
    cfg = _w(tmp_path, "c.toml", 'deny_surfaces = []\nuser_level = "analyze"\nmax_batches = 1000\nrequire_lossless = false\n')
    s = _load(tmp_path, pol, cfg)
    assert s.deny_surfaces == {"zed"}  # an empty user list cannot remove the admin deny
    assert s.user_level == "off" and s.max_batches == 3 and s.require_lossless is True


def test_policy_user_level_upper_bound(tmp_path):
    pol = _w(tmp_path, "p.toml", 'user_level = "report"\n')
    assert _load(tmp_path, pol, _w(tmp_path, "c.toml", 'user_level = "analyze"\n')).user_level == "report"
    assert _load(tmp_path, pol, _w(tmp_path, "c2.toml", 'user_level = "off"\n')).user_level == "off"
    assert _load(tmp_path, pol).user_level == "report"  # policy alone is the bound


def test_user_can_narrow_further(tmp_path):
    pol = _w(tmp_path, "p.toml", 'deny_surfaces = ["zed"]\nmax_batches = 10\n')
    cfg = _w(tmp_path, "c.toml", 'deny_surfaces = ["cline"]\nmax_batches = 5\n')
    s = _load(tmp_path, pol, cfg)
    assert s.deny_surfaces == {"zed", "cline"} and s.max_batches == 5


def test_settings_sources_reported(tmp_path):
    pol = _w(tmp_path, "p.toml", 'deny_surfaces = ["zed"]\nmax_batches = 10\n')
    cfg = _w(tmp_path, "c.toml", 'deny_surfaces = ["cline"]\nrequire_lossless = true\n')
    assert _load(tmp_path, pol, cfg).sources == {
        "deny_surfaces": "policy+config", "user_level": "default",
        "max_batches": "policy", "require_lossless": "config", "skill_run": "default",
    }


@pytest.mark.parametrize(
    "text",
    ["deny_surfaces = 'zed'", "deny_surfaces = [1]", "user_level = 'all'", "user_level = true",
     "max_batches = 0", "max_batches = true", "require_lossless = 'yes'", "not toml ["],
)
def test_invalid_values_fail_closed(tmp_path, text):
    for kind in ("policy", "config"):
        bad = _w(tmp_path, f"{kind}.toml", text)
        kw = {"policy": tmp_path / "none", "config": tmp_path / "none"} | {kind: bad}
        with pytest.raises(ValueError, match=kind):
            load_settings({}, "linux", **kw)


def test_unknown_keys_rejected(tmp_path):
    with pytest.raises(ValueError):
        _load(tmp_path, cfg=_w(tmp_path, "c.toml", "allow_everything = true"))


def test_default_paths_come_from_platform_dirs(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path), "HOME": str(tmp_path)}
    (tmp_path / "onemanband").mkdir()
    (tmp_path / "onemanband" / "config.toml").write_text("require_lossless = true\n")
    assert load_settings(env, "linux").require_lossless is True
