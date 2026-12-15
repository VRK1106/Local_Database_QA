# Bundled model (optional, for a fully offline first start)

Put a GGUF file here with a `Modelfile` next to it, for example:

```
FROM ./qwen2.5-3b-instruct-q4_k_m.gguf
```

`ollama-init` then creates the model from this folder instead of pulling it. The model name
it creates is `DEFAULT_OLLAMA_MODEL` (default `qwen2.5:3b-instruct`). GGUF files are not
committed (see .gitignore).
