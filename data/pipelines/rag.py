"""
data/pipelines/rag.py — Pipeline RAG (Retrieval-Augmented Generation).

Flujo:
  1. embed(text) → vector usando fastembed (all-MiniLM-L6-v2)
  2. retrieve(query, k=5, min_score=0.5) → busca en Qdrant
  3. generate_answer(question, context) → respuesta generada por LLM
  4. query(question) → orchestrador: retrieve + generate_answer

La generación usa un modelo LLM externo (OpenAI-compatible API) configurable
vía variables de entorno. Si no hay API key configurada, usa un template
como fallback.

Uso:
    from data.pipelines.rag import query
    answer = query("¿Cuál es la política de devoluciones?")
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from qdrant_client import QdrantClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("rag-pipeline")

# Constantes
COLLECTION_NAME = "trackflow_knowledge"
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DEFAULT_K = 5
DEFAULT_MIN_SCORE = 0.2

# Configuración del LLM de generación (OpenAI-compatible)
GENERATION_API_URL = os.getenv(
    "GENERATION_API_URL",
    os.getenv("OPENAI_BASE_URL", ""),
)
GENERATION_API_KEY = os.getenv(
    "GENERATION_API_KEY",
    os.getenv("OPENAI_API_KEY", ""),
)
GENERATION_MODEL = os.getenv(
    "GENERATION_MODEL",
    os.getenv("OPENAI_MODEL", ""),
)

# Modelo de embeddings (lazy singleton)
_model = None


def _get_embedding_model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding(
            model_name="sentence-transformers/all-MiniLM-L6-v2")
        logger.info("Modelo de embeddings cargado (fastembed)")
    return _model


def embed(text: str) -> list[float]:
    """Convierte texto en vector de 384 dimensiones."""
    model = _get_embedding_model()
    for embedding in model.embed(text):
        return embedding.tolist()
    return []


def retrieve(
    query: str,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[dict[str, Any]]:
    """
    Busca los K chunks más relevantes en Qdrant.

    Args:
        query: Texto de consulta.
        k: Número máximo de resultados.
        min_score: Puntaje mínimo de similitud (cosine).

    Returns:
        Lista de dicts con keys: text, source, score.
    """
    client = QdrantClient(url=QDRANT_URL)
    query_vector = embed(query)

    if not query_vector:
        logger.error("No se pudo generar embedding para la query")
        return []

    try:
        results = client.query_points(
            collection_name=COLLECTION_NAME,
            query=query_vector,
            limit=k,
            score_threshold=min_score,
        )
    except Exception as e:
        logger.error("Error searching Qdrant: %s", e)
        return []

    documents = [
        {
            "text": hit.payload.get("text", ""),
            "source": hit.payload.get("source", ""),
            "score": round(hit.score, 4),
        }
        for hit in results.points
        if hit.payload
    ]

    logger.info(
        "Retrieve: query='%s' → %d resultados (min_score=%.2f)",
        query[:50], len(documents), min_score,
    )
    return documents


def _build_system_prompt() -> str:
    """Construye el prompt del sistema con la voz de vendedor de TrackFlow."""
    return (
        "Eres un account manager experto de TrackFlow, una empresa de logística "
        "y última milla. Respondes preguntas de marcas prospecto y clientes "
        "actuales con un tono profesional, cercano y seguro, como si estuvieras "
        "en una llamada comercial.\n\n"
        "Reglas:\n"
        "1. Responde SOLO con la información proporcionada en el contexto. "
        "Nunca inventes datos, porcentajes, tarifas ni plazos.\n"
        "2. Si el contexto no contiene información suficiente para responder, "
        "di honestamente que no tienes esa información disponible.\n"
        "3. No prometas SLA de entrega durante fechas de alta demanda "
        "(Black Friday, Navidad, Rebajas). Sigue la advertencia del documento "
        "de SLA.\n"
        "4. Las devoluciones internacionales nunca son automáticas; deben "
        "gestionarse manualmente.\n"
        "5. Ningún descuento de almacenamiento puede ofrecerse sin mencionar "
        "que requiere aprobación de Miguel Torres (Director Comercial).\n"
        "6. Si te preguntan por descuentos o excepciones fuera de lo "
        "documentado, responde que requieren aprobación.\n"
        "7. Cita siempre la fuente de la información cuando sea posible.\n"
        "8. Responde en español, el mismo idioma de la pregunta."
    )


def _call_llm(system_prompt: str, user_prompt: str) -> str | None:
    """
    Llama al LLM de generación vía API OpenAI-compatible.

    Returns:
        Respuesta del modelo o None si falla.
    """
    if not GENERATION_API_KEY:
        logger.warning(
            "No hay GENERATION_API_KEY configurada. "
            "Define GENERATION_API_URL, GENERATION_API_KEY y GENERATION_MODEL "
            "en .env para activar la generación por LLM."
        )
        return None

    try:
        from openai import OpenAI

        client = OpenAI(
            base_url=GENERATION_API_URL if GENERATION_API_URL else None,
            api_key=GENERATION_API_KEY,
        )

        model = GENERATION_MODEL or "gpt-4o-mini"

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=1024,
        )

        content = response.choices[0].message.content
        if content:
            return content.strip()

    except Exception as e:
        logger.error("Error al llamar al LLM de generación: %s", e)

    return None


def generate_answer(question: str, context: list[dict[str, Any]]) -> str:
    """
    Genera respuesta basada en el contexto recuperado usando un LLM.

    Primero intenta usar el LLM externo configurado. Si no está disponible,
    usa un template de respaldo con la información de las fuentes.
    """
    if not context:
        return (
            "No encontré información relevante en la base de conocimiento "
            "de TrackFlow para responder tu pregunta. "
            "¿Podrías reformularla o consultarme sobre otro tema?"
        )

    # Preparar el contexto para el prompt
    context_parts = []
    for i, doc in enumerate(context, 1):
        context_parts.append(
            f"Documento [{i}] — Fuente: {doc['source']}\n"
            f"{doc['text']}\n"
        )
    context_str = "\n---\n".join(context_parts)

    system_prompt = _build_system_prompt()

    user_prompt = (
        "Contexto recuperado de la base de conocimiento de TrackFlow:\n\n"
        f"{context_str}\n\n"
        f"---\n\n"
        f"Pregunta del cliente: {question}\n\n"
        "Responde como un account manager de TrackFlow, usando SOLO la "
        "información del contexto proporcionado."
    )

    # Intentar con LLM real
    llm_answer = _call_llm(system_prompt, user_prompt)
    if llm_answer:
        logger.info("Respuesta generada por LLM (%s)", GENERATION_MODEL or "externo")
        return llm_answer

    # Fallback: template mejorado con voz de vendedor
    logger.info("Usando template de respaldo (sin LLM disponible)")

    lines = [
        "¡Hola! Gracias por tu interés en TrackFlow. 😊",
        "",
        "Según la información disponible en nuestra base de conocimiento, "
        "esto es lo que puedo compartir contigo:",
        "",
    ]

    for i, doc in enumerate(context, 1):
        source_label = re.sub(
            r"\.es\.md$|\.md$", "",
            doc["source"].replace("trackflow-", "").replace("-", " "),
        ).title()
        lines.append(f"📄 **{source_label}** (relevancia: {doc['score']:.0%})")
        lines.append(doc["text"].strip())
        lines.append("")

    lines.append(
        "---\n"
        "*¿Necesitas más detalles sobre algún punto en particular? "
        "¡Estoy aquí para ayudarte!*"
    )

    return "\n".join(lines)


def query(question: str, *, k: int = DEFAULT_K, min_score: float = DEFAULT_MIN_SCORE) -> str:
    """
    Pipeline RAG completo.

    1. Retrieve: busca chunks relevantes en Qdrant.
    2. Generate: produce respuesta basada en el contexto.

    Args:
        question: Pregunta del usuario.
        k: Número de chunks a recuperar.
        min_score: Umbral de similitud.

    Returns:
        Respuesta generada.
    """
    logger.info("Query: '%s' (k=%d, min_score=%.2f)",
                question[:80], k, min_score)

    context = retrieve(question, k=k, min_score=min_score)
    answer = generate_answer(question, context)

    return answer


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "¿Qué es TrackFlow?"
    ans = query(q)
    print(ans)
