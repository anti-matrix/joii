import pytest

from joii.config import hub_settings


def test_phone_host_precedence(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("PHONE_HOST=10.0.0.3\nJOII_HUB_PORT=9000\n", encoding="utf-8")
    monkeypatch.delenv("PHONE_HOST", raising=False)
    monkeypatch.delenv("JOII_HUB_PORT", raising=False)
    assert hub_settings(env_file=env_file).phone_host == "10.0.0.3"
    assert hub_settings(env_file=env_file).port == 9000
    monkeypatch.setenv("PHONE_HOST", "10.0.0.2")
    assert hub_settings(env_file=env_file).phone_host == "10.0.0.2"
    assert hub_settings(phone_host="10.0.0.1", env_file=env_file).phone_host == "10.0.0.1"


def test_phone_host_defaults_to_discovery(tmp_path, monkeypatch):
    monkeypatch.delenv("PHONE_HOST", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("PHONE_HOST=\n", encoding="utf-8")
    settings = hub_settings(env_file=env_file)
    assert settings.phone_host is None
    assert settings.port == 8765


def test_camera_rotate_setting(tmp_path, monkeypatch):
    monkeypatch.delenv("CAMERA_ROTATE", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    assert hub_settings(env_file=env_file).camera_rotate is None  # auto by default
    env_file.write_text("CAMERA_ROTATE=180\n", encoding="utf-8")
    assert hub_settings(env_file=env_file).camera_rotate == 180
    monkeypatch.setenv("CAMERA_ROTATE", "auto")
    assert hub_settings(env_file=env_file).camera_rotate is None  # environment beats .env
    assert hub_settings(env_file=env_file, camera_rotate="90").camera_rotate == 90  # CLI beats both
    with pytest.raises(ValueError, match="CAMERA_ROTATE"):
        hub_settings(env_file=env_file, camera_rotate="45")
