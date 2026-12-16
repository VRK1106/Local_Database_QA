"""The app never reaches the internet at runtime: Hugging Face offline flags are on by default."""
import os
import subprocess
import sys
from pathlib import Path

import src

ROOT = Path(__file__).resolve().parent.parent


def _env_after_import(extra_env: dict) -> str:
    env = {k: v for k, v in os.environ.items() if k not in src.OFFLINE_ENV_DEFAULTS}
    env.update(extra_env)
    code = ("import src, huggingface_hub.constants as c, os; "
            "print(os.environ['HF_HUB_OFFLINE'], os.environ['TRANSFORMERS_OFFLINE'], c.HF_HUB_OFFLINE)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def test_offline_flags_set_in_this_process():
    for name, value in src.OFFLINE_ENV_DEFAULTS.items():
        assert os.environ.get(name) == value, name
    assert src.offline_mode() is True


def test_flags_set_before_huggingface_hub_reads_them():
    # A fresh interpreter with no flags in its environment: importing src first must leave
    # huggingface_hub in offline mode.
    assert _env_after_import({}) == "1 1 True"


def test_explicit_environment_value_wins():
    assert _env_after_import({"HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "0"}) == "0 0 False"


def test_docker_backend_runs_offline():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for flag in ("HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1"):
        assert flag in compose
        assert flag in dockerfile
