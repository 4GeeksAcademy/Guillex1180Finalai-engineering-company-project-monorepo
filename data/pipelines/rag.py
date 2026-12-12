"""
data/pipelines/rag.py — Pipeline RAG (Retrieval-Augmented Generation).

Flujo:
  1. embed(text) → vector usando fastembed (all-MiniLM-L6-v2)
  2. retrieve(query, k=5, min_score=0.5) → busca en Qdrant
  3. generate_answer(question, context) → respuesta basada en contexto
  4. query(question) → orchestrador: retrieve + generate_answer

Uso:
    from data.pipelines.rag import query
    answer = query("¿Cuál es la política de devoluciones?")
"""

from __future__ import annotations

import logging
import os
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


def generate_answer(question: str, context: list[dict[str, Any]]) -> str:
    """
    Genera respuesta basada en el contexto recuperado.
    Actualmente usa un template; reemplazar con LLM cuando se integre uno.
    """
    if not context:
        return (
            "No encontré información relevante en la base de conocimiento "
            "para responder tu pregunta."
        )

    context_parts = []
    for i, doc in enumerate(context, 1):
        context_parts.append(
            f"[{i}] (fuente: {doc['source']}, relevancia: {doc['score']})\n"
            f"{doc['text']}\n"
        )
    context_str = "\n---\n".join(context_parts)

    answer = (
        f"Basado en la información disponible en la base de conocimiento de TrackFlow:\n\n"
        f"{context_str}\n\n"
        f"Resumen: Se encontraron {len(context)} documentos relevantes "
        f"relacionados con tu consulta sobre: \"{question}\""
    )

    return answer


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
