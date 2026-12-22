"""
services/agent/graph.py — Grafo LangGraph del agente de soporte TrackFlow.

Flujo:
  1. validate_input: valida que la pregunta no esté vacía
  2. retrieve_knowledge: ejecuta retrieve() del pipeline RAG existente
  3. check_context (arista condicional): decide si hay contexto suficiente
     → generate_response: si hay chunks válidos
     → no_context_response: si no hay contexto
  4. generate_response: ejecuta generate_answer() del pipeline RAG existente

Cada nodo produce un trace estructurado en AgentState.trace.
El grafo se compila explícitamente y expone checkpointing.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Literal, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from data.pipelines.rag import generate_answer, retrieve

logger = logging.getLogger("agent-graph")

# ---------------------------------------------------------------------------
# Estado del grafo (mínimo y explícito)
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    """Estado del agente LangGraph.

    Solo contiene la información mínima necesaria para que cada nodo
    decida el siguiente paso. No arrastra el historial completo de la
    conversación.
    """
    question: str                         # Pregunta original del usuario
    chunks: list[dict[str, Any]]          # Resultados de retrieve()
    answer: str                           # Respuesta final generada
    error: Optional[str]                  # Mensaje de error si ocurre
    trace: list[dict[str, Any]]           # Historial de nodos ejecutados


# ---------------------------------------------------------------------------
# Nodos del grafo
# ---------------------------------------------------------------------------

def _log_trace(state: AgentState, node: str, detail: str = "") -> None:
    """Registra un paso en el trace del estado."""
    entry = {
        "node": node,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "detail": detail,
    }
    state.setdefault("trace", []).append(entry)
    logger.info("[TRACE] %s → %s", node, detail)


def validate_input(state: AgentState) -> AgentState:
    """Valida que la pregunta no esté vacía o sea demasiado corta."""
    question = state.get("question", "").strip()

    if not question:
        state["error"] = "La pregunta está vacía. Por favor, escribe una pregunta válida."
        state["answer"] = ""
        state["chunks"] = []
        _log_trace(state, "validate_input", "ERROR: pregunta vacía")
    elif len(question) < 3:
        state["error"] = f"La pregunta es demasiado corta ({len(question)} caracteres)."
        state["answer"] = ""
        state["chunks"] = []
        _log_trace(state, "validate_input", f"ERROR: muy corta ({len(question)} chars)")
    else:
        state["error"] = None
        _log_trace(state, "validate_input", f"OK: '{question[:60]}...'")

    return state


def retrieve_knowledge(state: AgentState) -> AgentState:
    """Ejecuta retrieve() del pipeline RAG existente.

    Reutiliza el código de data/pipelines/rag.py sin duplicarlo.
    """
    question = state["question"]
    _log_trace(state, "retrieve_knowledge", f"Buscando: '{question[:60]}...'")

    try:
        chunks = retrieve(question, k=5, min_score=0.2)
        state["chunks"] = chunks
        _log_trace(
            state, "retrieve_knowledge",
            f"Obtenidos {len(chunks)} chunks",
        )
    except Exception as e:
        logger.exception("Error en retrieve_knowledge")
        state["chunks"] = []
        state["error"] = f"Error al recuperar información: {str(e)}"
        _log_trace(state, "retrieve_knowledge", f"ERROR: {str(e)}")

    return state


def generate_response(state: AgentState) -> AgentState:
    """Genera respuesta a partir del contexto recuperado.

    Llama a generate_answer(question, context) del pipeline RAG existente,
    que a su vez usa el LLM o fallback template.
    """
    question = state["question"]
    chunks = state["chunks"]
    _log_trace(state, "generate_response", f"Generando respuesta para {len(chunks)} chunks")

    try:
        answer = generate_answer(question, chunks)
        state["answer"] = answer
        _log_trace(state, "generate_response", "Respuesta generada correctamente")
    except Exception as e:
        logger.exception("Error en generate_response")
        state["answer"] = "Lo siento, ocurrió un error al generar la respuesta."
        state["error"] = f"Error al generar respuesta: {str(e)}"
        _log_trace(state, "generate_response", f"ERROR: {str(e)}")

    return state


def no_context_response(state: AgentState) -> AgentState:
    """Responde cuando no se encontró contexto relevante.

    En lugar de forzar la generación sobre contexto vacío, responde
    con honestidad.
    """
    state["answer"] = (
        "No encontré información relevante en la base de conocimiento "
        "de TrackFlow para responder tu pregunta. "
        "¿Podrías reformularla o consultarme sobre otro tema?"
    )
    _log_trace(state, "no_context_response", "Respuesta: sin información disponible")
    return state


def error_response(state: AgentState) -> AgentState:
    """Responde cuando ocurrió un error en el flujo.

    Nunca expone detalles internos del error en la respuesta al usuario.
    """
    _log_trace(state, "error_response", f"Respuesta con error controlado")
    state["answer"] = (
        "Lo siento, no pude procesar tu solicitud. "
        "Por favor, intenta de nuevo con una pregunta diferente."
    )
    return state


# ---------------------------------------------------------------------------
# Aristas condicionales
# ---------------------------------------------------------------------------

def route_after_validate(state: AgentState) -> Literal["retrieve_knowledge", "error_response", END]:
    """Decide la siguiente ruta después de validar la entrada.

    - Si hay error (pregunta vacía/corta) → error_response
    - Si es válida → retrieve_knowledge
    """
    if state.get("error"):
        return "error_response"
    return "retrieve_knowledge"


def route_after_retrieve(state: AgentState) -> Literal["generate_response", "no_context_response", "error_response"]:
    """Decide la siguiente ruta después de recuperar contexto.

    - Si hubo error en retrieve → error_response
    - Si no hay chunks válidos (vacío o todos bajo umbral) → no_context_response
    - Si hay contexto → generate_response
    """
    if state.get("error"):
        return "error_response"
    if not state.get("chunks"):
        return "no_context_response"
    return "generate_response"


def route_after_generate(state: AgentState) -> Literal[END]:
    """Después de generar la respuesta, el flujo termina."""
    return END


def route_after_no_context(state: AgentState) -> Literal[END]:
    """Después de responder sin contexto, el flujo termina."""
    return END


def route_after_error(state: AgentState) -> Literal[END]:
    """Después de responder con error, el flujo termina."""
    return END


# ---------------------------------------------------------------------------
# Construcción y compilación del grafo
# ---------------------------------------------------------------------------

def build_agent_graph() -> StateGraph:
    """Construye el grafo del agente con todos los nodos y aristas.

    El grafo se devuelve sin compilar para que el llamador decida
    cuándo compilarlo (permite inyectar checkpointer personalizado).
    """
    graph = StateGraph(AgentState)

    # Registrar nodos
    graph.add_node("validate_input", validate_input)
    graph.add_node("retrieve_knowledge", retrieve_knowledge)
    graph.add_node("generate_response", generate_response)
    graph.add_node("no_context_response", no_context_response)
    graph.add_node("error_response", error_response)

    # Arista inicial
    graph.add_edge(START, "validate_input")

    # Aristas condicionales
    graph.add_conditional_edges(
        "validate_input",
        route_after_validate,
        {
            "retrieve_knowledge": "retrieve_knowledge",
            "error_response": "error_response",
            END: END,
        },
    )

    graph.add_conditional_edges(
        "retrieve_knowledge",
        route_after_retrieve,
        {
            "generate_response": "generate_response",
            "no_context_response": "no_context_response",
            "error_response": "error_response",
        },
    )

    # Aristas de fin de flujo
    graph.add_conditional_edges("generate_response", route_after_generate, {END: END})
    graph.add_conditional_edges("no_context_response", route_after_no_context, {END: END})
    graph.add_conditional_edges("error_response", route_after_error, {END: END})

    return graph


def compile_agent_graph() -> StateGraph:
    """Construye y compila el grafo del agente con checkpointing.

    La compilación detecta errores estructurales (nodos sin conexión,
    estado mal tipado, etc.) y falla de forma clara.

    Returns:
        Compiled StateGraph listo para invocar.
    """
    graph = build_agent_graph()
    checkpointer = MemorySaver()
    compiled = graph.compile(checkpointer=checkpointer)
    logger.info("Grafo del agente compilado correctamente con checkpointing")
    return compiled


# ---------------------------------------------------------------------------
# Traza de una corrida (para inspección post-ejecución)
# ---------------------------------------------------------------------------

def format_trace(trace: list[dict[str, Any]]) -> str:
    """Formatea un trace como texto legible."""
    lines = ["=== Trace del Agente ==="]
    for i, entry in enumerate(trace, 1):
        ts = entry.get("timestamp", "")[11:19]  # HH:MM:SS
        lines.append(f"  {i}. [{ts}] {entry.get('node', '?')} — {entry.get('detail', '')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Singleton compilado (para import desde el endpoint)
# ---------------------------------------------------------------------------

_compiled_graph: Any = None


def get_compiled_graph():
    """Retorna el grafo compilado (singleton)."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = compile_agent_graph()
    return _compiled_graph


# ---------------------------------------------------------------------------
# Ejecución directa (para tests y CLI)
# ---------------------------------------------------------------------------

def run_agent(question: str) -> dict[str, Any]:
    """Ejecuta el agente completo con una pregunta.

    Args:
        question: Pregunta del usuario.

    Returns:
        Dict con {answer, trace, error}
    """
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": f"run_{int(time.time())}"}}

    initial_state: AgentState = {
        "question": question,
        "chunks": [],
        "answer": "",
        "error": None,
        "trace": [],
    }

    try:
        result = graph.invoke(initial_state, config)
        return {
            "answer": result.get("answer", ""),
            "trace": result.get("trace", []),
            "error": result.get("error"),
        }
    except Exception as e:
        logger.exception("Error al ejecutar el agente")
        return {
            "answer": f"Error al ejecutar el agente: {str(e)}",
            "trace": [],
            "error": str(e),
        }