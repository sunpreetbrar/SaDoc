from __future__ import annotations

import pytest

from sarvam_doctor.config import CONFIG_FILENAME, ConfigError, load_config


def test_missing_default_config_is_empty(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    config = load_config()

    assert config.paths == []
    assert config.exclude == []
    assert config.pipecat_version is None


def test_valid_config_is_parsed(tmp_path):
    path = tmp_path / CONFIG_FILENAME
    path.write_text(
        """
[scan]
paths = ["app", "src"]
exclude = ["generated"]

[project]
name = "voice-bot"
pipecat_version = "1.14.0"
""",
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.paths == ["app", "src"]
    assert config.exclude == ["generated"]
    assert config.project_name == "voice-bot"
    assert config.pipecat_version == "1.14.0"
    assert config.base_dir == tmp_path


def test_unknown_keys_are_ignored(tmp_path):
    path = tmp_path / CONFIG_FILENAME
    path.write_text(
        '[scan]\npaths = ["app"]\nfuture_option = true\n',
        encoding="utf-8",
    )

    assert load_config(path).paths == ["app"]


@pytest.mark.parametrize(
    "body",
    [
        '[scan]\npaths = "app"\n',
        "[scan]\nexclude = [1]\n",
        '[project]\nname = 3\n',
        '[project]\npipecat_version = 2\n',
        "[scan]\npaths = [",
    ],
)
def test_invalid_config_raises(tmp_path, body):
    path = tmp_path / CONFIG_FILENAME
    path.write_text(body, encoding="utf-8")

    with pytest.raises(ConfigError):
        load_config(path)


def test_missing_explicit_config_raises(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.toml")
