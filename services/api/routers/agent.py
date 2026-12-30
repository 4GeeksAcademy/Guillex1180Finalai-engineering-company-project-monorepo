"""
Router FastAPI para el Agente de Soporte con LangGraph.

Endpoints:
    POST /agent/query  — Consulta al agente (invoca el grafo compilado)
    GET  /agent/trace  — Recupera el trace de una corrida anterior
    GET  /agent/health — Health check del agente
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from services.agent.graph import format_trace, get_compiled_graph

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["agent"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class AgentQueryRequest(BaseModel):
    question: str = Field(
        ..., min_length=1, max_length=1000,
        description="Pregunta del usuario para el agente de soporte",
    )


class TraceEntry(BaseModel):
    node: str
    timestamp: str
    detail: str


class TraceResponse(BaseModel):
    trace: list[TraceEntry] = []
    formatted: str = ""


class AgentQueryResponse(BaseModel):
    question: str
    answer: str
    trace: list[TraceEntry] = []
    formatted_trace: str = ""
    routing_decision: str = "rag"
    tool_used: bool = False
    tool_type: str | None = None


class AgentHealthResponse(BaseModel):
    status: str
    graph_compiled: bool = True
    graph_compilation_error: str | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/query", response_model=AgentQueryResponse)
async def agent_query(req: AgentQueryRequest):
    """
    Endpoint principal del agente LangGraph.

    Recibe una pregunta y ejecuta el grafo completo:
      validate → retrieve → generate (o error / no_context).

    No contiene lógica de negocio propia — solo invoca el grafo compilado.
    """
    logger.info("POST /agent/query: question='%s'", req.question[:80])

    try:
        graph = get_compiled_graph()
    except Exception as e:
        logger.exception("Error al compilar el grafo del agente")
        raise HTTPException(
            status_code=500,
            detail=f"Error interno: el grafo del agente no pudo compilarse.",
        )

    config = {"configurable": {"thread_id": f"query_{req.question[:20]}"}}

    initial_state: dict[str, Any] = {
        "question": req.question,
        "chunks": [],
        "answer": "",
        "error": None,
        "trace": [],
        "incident_result": None,
        "inventory_result": None,
        "routing_decision": "rag",
    }

    try:
        result = graph.invoke(initial_state, config)
    except Exception as e:
        logger.exception("Error al ejecutar el grafo del agente")
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al procesar la consulta. Por favor, intenta de nuevo.",
        )

    trace = result.get("trace", [])
    formatted = format_trace(trace)
    routing = result.get("routing_decision", "rag")
    incident_used = result.get("incident_result") is not None
    inventory_used = result.get("inventory_result") is not None

    tool_type = None
    if incident_used or inventory_used:
        types = []
        if incident_used:
            types.append("incidents")
        if inventory_used:
            types.append("inventory")
        tool_type = "+".join(types)

    return AgentQueryResponse(
        question=req.question,
        answer=result.get("answer", ""),
        trace=[TraceEntry(**t) for t in trace],
        formatted_trace=formatted,
        routing_decision=routing,
        tool_used=incident_used or inventory_used,
        tool_type=tool_type,
    )


@router.get("/health", response_model=AgentHealthResponse)
async def agent_health():
    """Verifica que el grafo del agente esté compilado y operativo."""
    try:
        _ = get_compiled_graph()
        return AgentHealthResponse(status="ok")
    except Exception as e:
        return AgentHealthResponse(
            status="unavailable",
            graph_compiled=False,
            graph_compilation_error=str(e),
        )