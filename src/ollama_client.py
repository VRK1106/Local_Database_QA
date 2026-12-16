"""Ollama Local LLM API Client: Model discovery, RAG prompt generation, and streaming with persistent connection pools."""

from __future__ import annotations
import json
import time
from typing import Generator
import httpx

from src.config import OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL
from src.memory_utils import trim_memory

RAG_CONTEXT_CHAR_BUDGET = 10000

# Deterministic generation: greedy decoding, a fixed seed, and a context window sized for
# the prompt budget above (Ollama silently drops the start of a prompt that overflows it).
NOT_FOUND = "I could not find this in AMYPO's records."

GENERATION_OPTIONS = {"temperature": 0.0, "top_p": 0.9, "seed": 42, "num_ctx": 4096}

_models_cache = None
_models_cache_time = 0.0

_health_cache = None
_health_cache_time = 0.0

# Bounded connection pool to prevent socket FD and buffer leaks
_CLIENT_LIMITS = httpx.Limits(max_keepalive_connections=4, max_connections=8, keepalive_expiry=30.0)
_sync_client: httpx.Client | None = None


def get_sync_client() -> httpx.Client:
    """Return shared HTTP client with bounded connection pool."""
    global _sync_client
    if _sync_client is None or _sync_client.is_closed:
        _sync_client = httpx.Client(limits=_CLIENT_LIMITS, timeout=httpx.Timeout(300.0, connect=5.0))
    return _sync_client


def list_ollama_models() -> list[str]:
    """Query local Ollama server and return list of available model names (cached for 30s) with DEFAULT_OLLAMA_MODEL first."""
    global _models_cache, _models_cache_time
    now = time.time()
    if _models_cache is not None and (now - _models_cache_time) < 30.0:
        return _models_cache

    try:
        url = f"{OLLAMA_BASE_URL}/api/tags"
        client = get_sync_client()
        resp = client.get(url, timeout=1.0)
        if resp.status_code == 200:
            data = resp.json()
            models = [m.get("name") for m in data.get("models", []) if is_local_generator(m)]
            if models:
                sorted_models = sorted(models)
                pref_matches = [m for m in sorted_models if DEFAULT_OLLAMA_MODEL in m or "qwen2.5-coder" in m]
                other_models = [m for m in sorted_models if m not in pref_matches]
                _models_cache = pref_matches + other_models
                _models_cache_time = now
                return _models_cache
    except Exception:
        pass

    fallback = [m for m in dict.fromkeys([DEFAULT_OLLAMA_MODEL, "qwen2.5-coder:latest", "llama3:latest",
                                           "mistral:latest", "gemma:7b", "phi3:latest"])
                if is_local_generator({"name": m})]
    _models_cache = fallback
    _models_cache_time = now
    return fallback


def is_local_generator(model: dict) -> bool:
    """True for a model that runs on this machine and generates text. Ollama ':cloud' models
    send the prompt to ollama.com (a third-party API, forbidden by the brief), and embedding
    models cannot answer, so neither may ever be offered or picked as the default."""
    name = str(model.get("name") or "")
    if not name or model.get("remote_host") or model.get("remote_model"):
        return False
    if name.endswith(":cloud") or "-cloud" in name.split(":")[-1]:
        return False
    capabilities = model.get("capabilities")
    if capabilities is not None and "completion" not in capabilities:
        return False
    return "embed" not in name.lower()


def check_ollama_health() -> bool:
    """Return True if Ollama service is reachable on localhost (cached for 15s)."""
    global _health_cache, _health_cache_time
    now = time.time()
    if _health_cache is not None and (now - _health_cache_time) < 15.0:
        return _health_cache

    try:
        url = f"{OLLAMA_BASE_URL}/api/tags"
        client = get_sync_client()
        resp = client.get(url, timeout=1.0)
        _health_cache = (resp.status_code == 200)
    except Exception:
        _health_cache = False

    _health_cache_time = now
    return _health_cache


def build_rag_prompt(question: str, context_chunks: list[dict]) -> str:
    """Construct a grounded prompt combining retrieved vector context and question."""
    if not context_chunks:
        return (
            f"SYSTEM NOTICE: No relevant passages were found in the selected document(s) for the user's question.\n\n"
            f"QUESTION: {question}\n\n"
            f"INSTRUCTION: Reply exactly: \"{NOT_FOUND}\" Do NOT guess or invent facts.\n\n"
            f"ANSWER:"
        )

    # Ollama's default context is 4096 tokens and it silently drops the *start* of an overlong
    # prompt (the rules and the best-ranked source), so cap retrieved text (~2.5k tokens).
    context_str = ""
    for idx, hit in enumerate(context_chunks, start=1):
        source = hit.get("source", "Document")
        page = hit.get("page", 1)
        text = hit.get("text", "")
        block = f"[Source {idx}: {source}, Page {page}]\n{text}\n\n"
        if context_str and len(context_str) + len(block) > RAG_CONTEXT_CHAR_BUDGET:
            break
        context_str += block[:RAG_CONTEXT_CHAR_BUDGET]

    # The grading scale only helps for transcripts; elsewhere the model tends to echo "Grade: ..." lines.
    grading = ""
    if any(w in context_str.lower() for w in ("grade", "transcript", "sgpa")):
        grading = (
            "GRADING SCALE REFERENCE (for academic transcripts):\n"
            "- 'O' = Outstanding (10 Points, HIGHEST grade, NOT zero or lowest)\n"
            "- 'A+' = Excellent (9 Points)\n"
            "- 'A' = Very Good (8 Points)\n"
            "- 'B+' = Good (7 Points)\n"
            "- 'B' = Average (6 Points)\n"
            "- 'C' / 'P' = Pass (5 Points)\n"
            "- 'F' / 'U' / 'RA' = Reappear / Fail (0 Points, LOWEST grade)\n\n"
        )

    prompt = (
        "You are a strict, authoritative University Placement & Academic QA assistant.\n"
        "CRITICAL GROUNDING RULES:\n"
        "1. Answer strictly using ONLY the explicit facts and numbers provided in the database text below.\n"
        f"2. If the database text does not contain the answer, reply exactly: \"{NOT_FOUND}\"\n"
        "3. DO NOT extrapolate, guess, or apply external industry assumptions.\n"
        "4. If sources differ, a source about the specific company or drive asked about overrides general "
        "policy text.\n\n"
        f"{grading}"
        f"DATABASE TEXT:\n{context_str.strip()}\n\n"
        f"QUESTION: {question}\n\n"
        "INSTRUCTION: The first sentence must answer the question directly. If more facts are needed, "
        "list them below it as short bullet points ('- ' at the start of each line), at most 4, "
        "with the exact figures, dates and rules from the database text. End each sentence or bullet "
        "with the number of the source it comes from in square brackets, e.g. [1] or [2].\n\n"
        "ANSWER:"
    )
    return prompt


def generate_ollama_answer(
    prompt: str,
    model_name: str,
    system_instruction: str | None = None,
    temperature: float = 0.0,
    strict: bool = False
) -> str:
    """Send request to Ollama using connection pool and return complete answer text.

    On failure the error is returned as the answer text, or raised as RuntimeError when strict.
    """
    url = f"{OLLAMA_BASE_URL}/api/generate"
    payload = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
        "options": GENERATION_OPTIONS
    }
    if system_instruction:
        payload["system"] = system_instruction

    try:
        client = get_sync_client()
        resp = client.post(url, json=payload)
        if resp.status_code == 200:
            data = resp.json()
            return data.get("response", "").strip()
        error = f"Ollama API Error (Status {resp.status_code}): {resp.text}"
    except Exception as e:
        error = f"Could not connect to Ollama model '{model_name}': {e}. Note: First-time model loading can take up to 60s. Ensure Ollama is running locally."
    finally:
        trim_memory()
    if strict:
        raise RuntimeError(error)
    return error


def generate_ollama_stream(
    prompt: str,
    model_name: str,
    system_instruction: str | None = None,
    temperature: float = 0.0
) -> Generator[str, None, None]:
    """Stream token chunks from Ollama API as Server-Sent Events (SSE) using pooled client."""
    url = f"{OLLAMA_BASE_URL}/api/generate"
    payload = {
        "model": model_name,
        "prompt": prompt,
        "stream": True,
        "options": GENERATION_OPTIONS
    }
    if system_instruction:
        payload["system"] = system_instruction

    try:
        client = get_sync_client()
        with client.stream("POST", url, json=payload) as resp:
            if resp.status_code != 200:
                yield f"data: {json.dumps({'error': f'Ollama API HTTP {resp.status_code}'})}\n\n"
                return

            for line in resp.iter_lines():
                if line:
                    try:
                        chunk = json.loads(line)
                        text = chunk.get("response", "")
                        done = chunk.get("done", False)
                        yield f"data: {json.dumps({'token': text, 'done': done})}\n\n"
                        if done:
                            break
                    except Exception:
                        continue
    except Exception as e:
        yield f"data: {json.dumps({'error': f'Model {model_name} timed out or failed: {e}'})}\n\n"
    finally:
        trim_memory()


