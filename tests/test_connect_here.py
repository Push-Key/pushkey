"""pushkey_connect helpers for "Add key here": nearest project, target file, names to fill.

Names only: no test puts a secret value anywhere; the helpers never read one.
"""
import sys

import pytest

import pushkey_connect as pc
import pushkey_tiers
from pushkey_projectfs import validate_env_relpath
from pushkey_vault import load_config, save_config


def _setup(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    key, _ = pc.register_project(str(proj))
    return proj, key, load_config(strict=True)


def _vault(key, var, file=".env.local"):
    entry = {
        "value": "dummy", "created": "2026-01-01", "rotated": None, "provider": "Unknown",
        "env": "dev", "projects": [], "notes": "",
        "connections": [{"project": key, "file": file, "var": var, "added": "2026-11-21T10:00:00"}],
    }
    return {"X": entry}


def test_nearest_registered_exact_folder(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    assert pc.nearest_registered(cfg, str(proj)) == (key, "")


def test_nearest_registered_parent(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    assert pc.nearest_registered(cfg, str(proj / "apps" / "web")) == (key, "apps/web")


def test_nearest_registered_none(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    assert pc.nearest_registered(cfg, str(tmp_path / "other")) is None


@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths")
def test_nearest_registered_other_spelling(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    assert pc.nearest_registered(cfg, str(proj).upper().replace("\\", "/")) == (key, "")


def test_default_target_file_plain(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    assert pc.default_target_file(cfg, key, str(proj)) == ".env"


def test_default_target_file_next_config(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / "next.config.js").write_text("")
    result = pc.default_target_file(cfg, key, str(proj))
    assert result == ".env.local"
    assert validate_env_relpath(result) == result


def test_default_target_file_custom_default(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    cfg["projects"][key]["default_file"] = ".env.development"
    save_config(cfg)
    cfg = load_config(strict=True)
    assert pc.default_target_file(cfg, key, str(proj)) == ".env.development"


def test_default_target_file_subfolder_vite(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / "web").mkdir()
    (proj / "web" / "vite.config.ts").write_text("")
    result = pc.default_target_file(cfg, key, str(proj / "web"))
    assert result == "web/.env.local"
    assert validate_env_relpath(result) == result


def test_names_to_fill_template_minus_file_minus_connected(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / ".env.example").write_text("A=\nB=\nC=\n")
    (proj / ".env.local").write_text("A=1\n")
    assert pc.names_to_fill(_vault(key, "C"), key, ".env.local") == ["B"]


def test_names_to_fill_reads_sample_and_dedups(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / ".env.example").write_text("A=\n")
    (proj / ".env.sample").write_text("A=\nD=\n")
    assert pc.names_to_fill({}, key, ".env") == ["A", "D"]


def test_names_to_fill_no_template(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / ".env").write_text("A=1\n")
    (proj / ".env.local").write_text("B=1\n")
    assert pc.names_to_fill({}, key, ".env") == []


def test_names_to_fill_subfolder_template(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (proj / "web").mkdir()
    (proj / "web" / ".env.example").write_text("E=\n")
    assert pc.names_to_fill({}, key, "web/.env") == ["E"]


def test_nearest_registered_sibling_with_same_prefix(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (tmp_path / "proj2").mkdir()
    assert pc.nearest_registered(cfg, str(tmp_path / "proj2")) is None


def test_names_to_fill_keeps_names_connected_in_other_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(pushkey_tiers, "current_tier", lambda: "team")  # two projects
    proj, key, cfg = _setup(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    other_key, _ = pc.register_project(str(other))
    (proj / ".env.example").write_text("A=\nB=\n")
    assert pc.names_to_fill(_vault(other_key, "B"), key, ".env") == ["A", "B"]


def test_default_target_file_skips_unnormalised_default_like_suggest(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    cfg["projects"][key]["default_file"] = "./.env.development"
    save_config(cfg)
    cfg = load_config(strict=True)
    assert pc.default_target_file(cfg, key, str(proj)) == ".env"


def test_names_to_fill_invalid_file_reads_nothing(tmp_path):
    proj, key, cfg = _setup(tmp_path)
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / ".env.example").write_text("Z=\n")
    assert pc.names_to_fill({}, key, "../x/.env") == []
