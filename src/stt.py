"""
Offline speech-to-text with faster-whisper (CTranslate2, CPU int8).

Audio never leaves the machine. The model is downloaded once (baked into the Docker image)
and then loaded from the local Hugging Face cache, so voice works with no internet.
"""
import io
import os
import threading

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base.en")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")

# Domain words help Whisper spell names it would otherwise guess (CGPA, LPA, company names).
INITIAL_PROMPT = os.environ.get(
    "WHISPER_PROMPT",
    "Placement questions about students, CGPA, backlogs, LPA, CTC, eligibility, placement drive, "
    "offer letter, Apex Global Technologies, Nimbus Analytics, Vertex Fintech, Zenith Cloud Labs.",
)

_model = None
_model_lock = threading.Lock()
_infer_lock = threading.Lock()  # one transcription at a time keeps CPU/RAM predictable


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from faster_whisper import WhisperModel
                _model = WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE_TYPE)
    return _model


def transcribe(audio_bytes: bytes) -> str:
    """Transcribe an audio clip (webm/ogg/wav/mp3...). Returns plain text, '' for silence."""
    if not audio_bytes:
        return ""
    with _infer_lock:
        segments, _info = get_model().transcribe(
            io.BytesIO(audio_bytes),
            language="en",
            beam_size=5,
            vad_filter=True,
            initial_prompt=INITIAL_PROMPT,
            condition_on_previous_text=False,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()
