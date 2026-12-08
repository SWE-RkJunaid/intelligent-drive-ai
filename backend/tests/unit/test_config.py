import pytest
import yaml
from pydantic import ValidationError

from app.core.config import REPO_ROOT, load_settings


def test_defaults_come_from_files():
    settings = load_settings(env={})
    assert settings.profile == "mac-sim"
    assert settings.simulation is True
    assert settings.server.host == "127.0.0.1"
    assert settings.server.port == 8010
    assert settings.vision.conf == 0.314
    assert settings.vision.imgsz == 512
    assert settings.storage.data_dir == REPO_ROOT / "data"


def test_environment_overrides_files():
    settings = load_settings(env={"IDAI_PORT": "9100", "IDAI_LOG_LEVEL": "DEBUG"})
    assert settings.server.port == 9100
    assert settings.logging.level == "DEBUG"


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="Unknown profile"):
        load_settings(env={"IDAI_PROFILE": "../default"})


def test_network_binding_requires_token():
    with pytest.raises(ValidationError, match="api_token is required"):
        load_settings(env={"IDAI_HOST": "0.0.0.0"})


def test_short_token_is_rejected():
    with pytest.raises(ValidationError, match="at least"):
        load_settings(env={"IDAI_API_TOKEN": "short"})


def test_token_is_not_printed():
    settings = load_settings(env={"IDAI_HOST": "0.0.0.0", "IDAI_API_TOKEN": "t" * 24})
    assert "t" * 24 not in repr(settings)


def test_misspelt_key_is_rejected(tmp_path):
    data = yaml.safe_load((REPO_ROOT / "config" / "default.yaml").read_text())
    data["server"]["prot"] = 1
    (tmp_path / "profiles").mkdir()
    (tmp_path / "default.yaml").write_text(yaml.safe_dump(data))
    (tmp_path / "profiles" / "mac-sim.yaml").write_text("simulation: true\n")
    with pytest.raises(ValidationError, match="prot"):
        load_settings(env={}, config_dir=tmp_path)


@pytest.mark.parametrize(
    "env",
    [
        {"IDAI_API_TOKEN": "secret-short"},
        {"IDAI_API_TOKEN": "secret-token-long-enough", "IDAI_PORT": "0"},
    ],
)
def test_validation_errors_do_not_echo_the_token(env):
    with pytest.raises(ValidationError) as failure:
        load_settings(env=env)
    assert "secret-" not in str(failure.value)
