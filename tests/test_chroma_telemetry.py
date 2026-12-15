"""ChromaDB must never send anonymized telemetry (offline guarantee)."""
from src.vectorstore import CHROMA_SETTINGS, get_client


def test_chroma_settings_disable_telemetry():
    assert CHROMA_SETTINGS.anonymized_telemetry is False


def test_live_client_has_telemetry_off():
    assert get_client().get_settings().anonymized_telemetry is False
