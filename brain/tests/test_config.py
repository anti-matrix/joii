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


def test_milestone4_settings(tmp_path, monkeypatch):
    for key in ("CAMERA_FACING", "CAMERA_PORT", "SENSOR_PORT", "VISION_FPS", "MIC_DEVICE"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    s = hub_settings(env_file=env_file)
    assert (s.camera_facing, s.camera_port, s.sensor_port, s.vision_fps, s.mic_device) == \
        ("front", 4747, 8080, 20.0, None)
    env_file.write_text("CAMERA_FACING=back\nCAMERA_PORT=4748\nSENSOR_PORT=8081\nVISION_FPS=10\nMIC_DEVICE=off\n",
                        encoding="utf-8")
    s = hub_settings(env_file=env_file)
    assert (s.camera_facing, s.camera_port, s.sensor_port, s.vision_fps, s.mic_device) == \
        ("back", 4748, 8081, 10.0, "off")
    monkeypatch.setenv("SENSOR_PORT", "8082")
    assert hub_settings(env_file=env_file).sensor_port == 8082  # environment beats .env
    s = hub_settings(env_file=env_file, camera_port="4749", sensor_port=8083, camera_facing="front", mic="2")
    assert (s.camera_port, s.sensor_port, s.camera_facing, s.mic_device) == (4749, 8083, "front", "2")  # CLI wins
    for kwargs, key in (({"camera_port": "x"}, "CAMERA_PORT"), ({"sensor_port": 70000}, "SENSOR_PORT"),
                        ({"vision_fps": 0}, "VISION_FPS"), ({"camera_facing": "up"}, "CAMERA_FACING")):
        with pytest.raises(ValueError, match=key):
            hub_settings(env_file=env_file, **kwargs)
