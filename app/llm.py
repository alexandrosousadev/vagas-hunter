"""Cliente unificado de IA com fallback automático em cascata.

Suporta:
- Groq (nuvem grátis, ultrarrápida)
- Cerebras (nuvem grátis, baixíssima latência)
- OpenRouter :free (roteador com modelos gratuitos)
- Google Gemini (nuvem grátis — ótimo para chat e embeddings reais `text-embedding-004`)
- Ollama (local)

Basta definir as chaves no ambiente (Render / Oracle / .env):
- `GROQ_API_KEY`
- `CEREBRAS_API_KEY`
- `OPENROUTER_API_KEY`
- `GEMINI_API_KEY`
Opcional: `LLM_PROVIDER=groq|cerebras|openrouter|gemini|ollama|auto`.
"""
import hashlib
import json
import math
import os
import re

import httpx

from .config import CFG

_O = CFG.get("ollama", {})
_IA = CFG.get("ia", {})

PROVIDER = (os.getenv("LLM_PROVIDER") or _IA.get("provedor") or "auto").lower()

# Ollama
OLLAMA_URL = os.getenv("OLLAMA_URL") or _O.get("url", "http://localhost:11434")
OLLAMA_CHAT = _O.get("modelo_chat", "qwen2.5:7b")
OLLAMA_EMBED = _O.get("modelo_embed", "nomic-embed-text")

# Gemini (Google AI Studio - plano gratuito)
GEMINI_KEY = os.getenv("GEMINI_API_KEY") or _IA.get("gemini_api_key", "")
GEMINI_CHAT = os.getenv("GEMINI_MODEL") or _IA.get("gemini_modelo_chat", "gemini-2.5-flash")
GEMINI_EMBED = os.getenv("GEMINI_EMBED_MODEL") or _IA.get("gemini_modelo_embed", "text-embedding-004")

# Groq (plano gratuito)
GROQ_KEY = os.getenv("GROQ_API_KEY") or _IA.get("groq_api_key", "")
GROQ_CHAT = os.getenv("GROQ_MODEL") or _IA.get("groq_modelo_chat", "llama-3.3-70b-versatile")

# Cerebras (plano gratuito)
CEREBRAS_KEY = os.getenv("CEREBRAS_API_KEY") or _IA.get("cerebras_api_key", "")
CEREBRAS_CHAT = os.getenv("CEREBRAS_MODEL") or _IA.get("cerebras_modelo_chat", "llama-3.3-70b")

# OpenRouter (modelos :free)
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY") or _IA.get("openrouter_api_key", "")
OPENROUTER_CHAT = os.getenv("OPENROUTER_MODEL") or _IA.get("openrouter_modelo_chat", "openrouter/free")


def _clean_json(txt: str) -> dict:
    txt = (txt or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S)
    # Tenta isolar o primeiro objeto JSON caso o modelo adicione texto extra
    if not txt.startswith("{"):
        m = re.search(r"\{.*\}", txt, flags=re.S)
        if m:
            txt = m.group(0)
    return json.loads(txt)


def _openai_compat_chat(url: str, api_key: str, model: str, system: str, user: str, timeout: float = 60, extra_headers: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {api_key}"}
    if extra_headers:
        headers.update(extra_headers)
    r = httpx.post(
        url,
        headers=headers,
        timeout=timeout,
        json={
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
    )
    r.raise_for_status()
    return _clean_json(r.json()["choices"][0]["message"]["content"])


def _gemini_chat(system: str, user: str, timeout: float = 60) -> dict:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_CHAT}:generateContent"
    r = httpx.post(
        url,
        params={"key": GEMINI_KEY},
        timeout=timeout,
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        },
    )
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return _clean_json(text)


def _ollama_chat(system: str, user: str, timeout: float = 300) -> dict:
    r = httpx.post(
        f"{OLLAMA_URL}/api/chat",
        timeout=timeout,
        json={
            "model": OLLAMA_CHAT,
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.1, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        },
    )
    r.raise_for_status()
    return _clean_json(r.json()["message"]["content"])


def _provider_order() -> list[str]:
    base = ["groq", "cerebras", "openrouter", "gemini", "ollama"]
    order: list[str] = []
    if PROVIDER in base:
        order.append(PROVIDER)
    for p in base:
        if p not in order:
            order.append(p)
    # Filtra apenas provedores com chave configurada (mantém ollama por último se for explicitamente escolhido)
    configured = []
    for p in order:
        if p == "groq" and GROQ_KEY:
            configured.append(p)
        elif p == "cerebras" and CEREBRAS_KEY:
            configured.append(p)
        elif p == "openrouter" and OPENROUTER_KEY:
            configured.append(p)
        elif p == "gemini" and GEMINI_KEY:
            configured.append(p)
        elif p == "ollama" and PROVIDER == "ollama":
            configured.append(p)
    return configured


def chat_json(system: str, user: str, timeout: float = 300) -> dict:
    """Pede uma resposta em JSON tentando em cascata os provedores configurados (fallback automático)."""
    order = _provider_order()
    if not order:
        order = ["ollama"]

    last_err: Exception | None = None
    for p in order:
        try:
            if p == "groq":
                return _openai_compat_chat(
                    "https://api.groq.com/openai/v1/chat/completions",
                    GROQ_KEY, GROQ_CHAT, system, user, timeout=min(timeout, 60),
                )
            if p == "cerebras":
                return _openai_compat_chat(
                    "https://api.cerebras.ai/v1/chat/completions",
                    CEREBRAS_KEY, CEREBRAS_CHAT, system, user, timeout=min(timeout, 60),
                )
            if p == "openrouter":
                return _openai_compat_chat(
                    "https://openrouter.ai/api/v1/chat/completions",
                    OPENROUTER_KEY, OPENROUTER_CHAT, system, user, timeout=min(timeout, 90),
                    extra_headers={"HTTP-Referer": "https://vagas-hunter.onrender.com", "X-Title": "Vagas Hunter"},
                )
            if p == "gemini":
                return _gemini_chat(system, user, timeout=min(timeout, 60))
            if p == "ollama":
                return _ollama_chat(system, user, timeout=timeout)
        except Exception as e:
            print(f"  ! LLM fallback ({p} falhou): {e}")
            last_err = e
            continue

    raise last_err or RuntimeError("Nenhum provedor de IA disponível")


def _hash_embed(text: str, dim: int = 256) -> list[float]:
    """Fallback leve de embedding local (feature hashing) caso não haja Gemini nem Ollama."""
    vec = [0.0] * dim
    for tok in re.findall(r"[a-z0-9+#.]{2,}", (text or "").lower()):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0 if (h >> 8) & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Gera embeddings usando Gemini (sempre que GEMINI_API_KEY existir), Ollama ou fallback leve."""
    if GEMINI_KEY:
        try:
            task_type = "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT"
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_EMBED}:batchEmbedContents"
            reqs = [
                {
                    "model": f"models/{GEMINI_EMBED}",
                    "content": {"parts": [{"text": (t or " ")[:5000]}]},
                    "taskType": task_type,
                }
                for t in texts
            ]
            r = httpx.post(url, params={"key": GEMINI_KEY}, timeout=60, json={"requests": reqs})
            r.raise_for_status()
            return [item["values"] for item in r.json()["embeddings"]]
        except Exception as e:
            print(f"  ! Embedding Gemini falhou, usando fallback: {e}")

    if PROVIDER == "ollama":
        try:
            prefix = "search_query: " if kind == "query" else "search_document: "
            r = httpx.post(
                f"{OLLAMA_URL}/api/embed",
                timeout=300,
                json={
                    "model": OLLAMA_EMBED,
                    "input": [prefix + t[:6000] for t in texts],
                },
            )
            r.raise_for_status()
            return r.json()["embeddings"]
        except Exception:
            pass

    return [_hash_embed(t) for t in texts]


def available() -> bool:
    if any((GROQ_KEY, CEREBRAS_KEY, OPENROUTER_KEY, GEMINI_KEY)):
        return True
    try:
        return httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False
