"""
Router FastAPI para el sistema RAG / Base de Conocimiento.

Endpoints:
    POST /knowledge/query   — Consulta la base de conocimiento
    GET  /knowledge/health  — Health check del pipeline RAG
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from data.pipelines.rag import retrieve, generate_answer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class QueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000,
                          description="Pregunta del usuario")
    k: int = Field(default=5, ge=1, le=20,
                   description="Número de chunks a recuperar")
    min_score: float = Field(default=0.2, ge=0.0, le=1.0,
                             description="Umbral de similitud mínima")


class ChunkResult(BaseModel):
    text: str
    source: str
    score: float


class QueryResponse(BaseModel):
    question: str
    answer: str
    sources: list[ChunkResult] = []


class HealthResponse(BaseModel):
    status: str
    collection: str = "trackflow_knowledge"
    collections_accessible: bool = True


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.post("/query", response_model=QueryResponse)
async def handle_query(req: QueryRequest):
    """
    Endpoint principal de consulta RAG.

    Recibe una pregunta y devuelve una respuesta generada
    a partir de los documentos indexados en la base de conocimiento.
    """
    logger.info("POST /knowledge/query: question='%s'", req.question[:80])

    try:
        # Recuperar chunks relevantes
        chunks = retrieve(req.question, k=req.k, min_score=req.min_score)

        if not chunks:
            raise HTTPException(
                status_code=404,
                detail="No se encontró información relevante en la base de conocimiento.",
            )

        # Generar respuesta usando los chunks ya recuperados
        answer = generate_answer(req.question, chunks)

        return QueryResponse(
            question=req.question,
            answer=answer,
            sources=[ChunkResult(**c) for c in chunks],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error en /knowledge/query")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health", response_model=HealthResponse)
async def knowledge_health():
    """Verifica que el pipeline RAG esté operativo."""
    try:
        from qdrant_client import QdrantClient
        import os
        client = QdrantClient(url=os.getenv(
            "QDRANT_URL", "http://localhost:6333"))
        collections = [c.name for c in client.get_collections().collections]
        if "trackflow_knowledge" not in collections:
            return HealthResponse(status="warning", collections_accessible=True)
        return HealthResponse(status="ok")
    except Exception as e:
        logger.warning("Knowledge health check failed: %s", e)
        return HealthResponse(status="unavailable", collections_accessible=False)
