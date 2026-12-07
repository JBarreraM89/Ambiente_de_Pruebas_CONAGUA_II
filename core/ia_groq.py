# -*- coding: utf-8 -*-
"""
Cliente unificado para modelos de lenguaje en Groq vía SDK `openai`.
Centraliza timeouts, filtrado de modelos no conversacionales y ranking de fallback.
"""

import logging
from typing import Optional

from openai import OpenAI

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_TIMEOUT = 30.0
FALLBACK_MODELO_ANALISTA = "openai/gpt-oss-120b"
FALLBACK_MODELO_RAPIDO = "llama-3.3-70b-versatile"

_PREFIJOS_EXCLUIDOS = ("whisper", "guard", "vision", "embed", "safeguard", "orpheus")


def crear_cliente_groq(api_key: str, timeout: float = DEFAULT_GROQ_TIMEOUT) -> OpenAI:
    """Construye un cliente OpenAI apuntando a Groq con timeout explícito."""
    return OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, timeout=timeout)


def _ranking_modelo(model_id: str, preferencia: str = "analista") -> int:
    m = model_id.lower()
    if preferencia == "rapido":
        if "llama-3.3" in m and "70b" in m:
            return 0
        if "llama-3.1" in m and "8b" in m:
            return 1
        if "llama-3" in m:
            return 2
        if "8b" in m:
            return 3
        if "70b" in m:
            return 4
        return 5

    if "120b" in m:
        return 0
    if "70b" in m:
        return 1
    if "llama-3.3" in m:
        return 2
    if "qwen" in m and "27b" in m:
        return 3
    if "27b" in m:
        return 4
    if "20b" in m:
        return 5
    if "llama-3.1" in m and "8b" in m:
        return 6
    if "8b" in m:
        return 7
    return 8


def obtener_modelo_activo_groq(
    api_key: str,
    preferencia: str = "analista",
    cliente: Optional[OpenAI] = None,
) -> str:
    """Descubre y valida el mejor modelo Groq disponible sin usar IDs legados deprecados."""
    fallback = FALLBACK_MODELO_RAPIDO if preferencia == "rapido" else FALLBACK_MODELO_ANALISTA
    if not api_key and cliente is None:
        return fallback
    cli = cliente or crear_cliente_groq(api_key, timeout=DEFAULT_GROQ_TIMEOUT)
    try:
        lista_cruda = cli.models.list().data
        candidatos = [
            m.id
            for m in lista_cruda
            if not any(excl in m.id.lower() for excl in _PREFIJOS_EXCLUIDOS)
            and not (preferencia == "rapido" and any(ex in m.id.lower() for ex in ("qwen", "deepseek", "r1", "reasoning", "allam")))
        ]
        candidatos.sort(key=lambda mid: _ranking_modelo(mid, preferencia=preferencia))
        for modelo_test in candidatos:
            try:
                cli.chat.completions.create(
                    model=modelo_test,
                    messages=[{"role": "user", "content": "1"}],
                    max_tokens=2,
                )
                return modelo_test
            except Exception:
                continue
    except Exception:
        logger.warning("No se pudo listar modelos Groq; usando fallback %s", fallback, exc_info=True)
    return fallback
