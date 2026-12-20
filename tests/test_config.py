import json

from mozhi import config


def test_app_dir_uses_override(mozhi_home):
    assert config.app_dir() == mozhi_home
    assert mozhi_home.is_dir()


def test_load_defaults_when_missing():
    assert config.load_settings() == config.DEFAULT_SETTINGS


def test_defaults_are_not_shared():
    settings = config.load_settings()
    settings["languages"]["they_speak"] = "hi"
    assert config.DEFAULT_SETTINGS["languages"]["they_speak"] == "ta"


def test_save_and_load_round_trip():
    settings = config.load_settings()
    settings["dark_mode"] = True
    settings["languages"]["they_speak"] = "hi"
    config.save_settings(settings)
    assert config.load_settings() == settings


def test_missing_keys_filled_from_defaults():
    config.settings_path().write_text(
        json.dumps({"dark_mode": True, "languages": {"they_speak": "hi"}}), encoding="utf-8"
    )
    settings = config.load_settings()
    assert settings["dark_mode"] is True
    assert settings["languages"] == {"you_speak": "en", "they_speak": "hi"}
    assert settings["voices"] == config.DEFAULT_SETTINGS["voices"]


def test_corrupt_file_gives_defaults_and_is_kept_aside():
    config.settings_path().write_text("{not json", encoding="utf-8")
    assert config.load_settings() == config.DEFAULT_SETTINGS
    assert config.settings_path().with_suffix(".json.bad").exists()


def test_settings_hold_no_secret_fields():
    text = json.dumps(config.DEFAULT_SETTINGS).lower()
    assert "key" not in text and "secret" not in text
