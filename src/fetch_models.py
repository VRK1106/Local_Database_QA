"""Download every local model once, so the app can then run with no internet.

    python -m src.fetch_models              # embedder, NLI model, sentence tokenizer
    python -m src.fetch_models --whisper    # also the speech model (WHISPER_MODEL, default base.en)

The app itself runs with HF_HUB_OFFLINE=1 (see src/__init__.py) and only reads the local cache.
The LLM is separate: `ollama pull <model>`.
"""

import argparse
import os

# Turn downloads on for this process only, before any Hugging Face library is imported.
os.environ["HF_HUB_OFFLINE"] = "0"
os.environ["TRANSFORMERS_OFFLINE"] = "0"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--whisper", action="store_true", help="also fetch the speech-to-text model")
    args = parser.parse_args()

    import nltk
    from sentence_transformers import CrossEncoder, SentenceTransformer

    from src.config import EMBEDDING_MODEL_NAME
    from src.trust_layer import VERIFIER_MODEL_NAME

    print(f"embedder: {EMBEDDING_MODEL_NAME}")
    SentenceTransformer(EMBEDDING_MODEL_NAME)
    print(f"NLI model: {VERIFIER_MODEL_NAME}")
    CrossEncoder(VERIFIER_MODEL_NAME)
    print("sentence tokenizer: punkt_tab")
    nltk.download("punkt_tab", quiet=True, raise_on_error=True)
    if args.whisper:
        from faster_whisper import WhisperModel

        from src.stt import WHISPER_COMPUTE_TYPE, WHISPER_MODEL
        print(f"speech model: {WHISPER_MODEL}")
        WhisperModel(WHISPER_MODEL, device="cpu", compute_type=WHISPER_COMPUTE_TYPE)
    print("done: models are cached; the app now runs offline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
