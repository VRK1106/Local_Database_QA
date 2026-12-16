"""Local Database Question-Answering System Source Package."""

import os

# Offline by default: Hugging Face libraries load models from the local cache only and never
# contact the Hub at runtime. These must be set before huggingface_hub / transformers /
# sentence_transformers / faster_whisper are imported, and every module that loads a model is
# inside this package, so the package import is the earliest safe place. A value already in the
# environment wins. Download the models once with `python -m src.fetch_models`.
OFFLINE_ENV_DEFAULTS = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "ANONYMIZED_TELEMETRY": "False",  # ChromaDB
}
for _name, _value in OFFLINE_ENV_DEFAULTS.items():
    os.environ.setdefault(_name, _value)


def offline_mode() -> bool:
    """True unless HF_HUB_OFFLINE was explicitly turned off (only model downloads do that)."""
    return os.environ.get("HF_HUB_OFFLINE", "1").strip().lower() not in ("0", "false", "no", "off", "")
