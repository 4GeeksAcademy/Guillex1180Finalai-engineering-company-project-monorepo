"""
services/agent/graph.py — Grafo LangGraph del agente de soporte TrackFlow.

Flujo (HITO 28 — Parte 2, HITO 29 — MCP Client):
  1. validate_input: valida que la pregunta no esté vacía
  2. route_question (arista condicional): decide qué fuente(s) usar
     → tool_incidents: si la pregunta es sobre tickets/incidentes
     → retrieve_knowledge: si es sobre políticas/conocimiento
     → Ambos pueden ejecutarse en paralelo o secuencial según la pregunta
  3. retrieve_knowledge: ejecuta retrieve() del pipeline RAG existente
  4. tool_incidents: consulta el gestor de incidentes vía MCP Client (langchain-mcp-adapters)
  5. tool_inventory: consulta el gestor de inventario en tiempo real
  6. generate_response: sintetiza la respuesta combinando fuentes
  7. error_response / no_context_response: rutas de fallback

Cada tool:
  - Tiene contrato tipado de entrada/salida
  - HITO 29: incident_tools se comunica vía MCP Client (langchain-mcp-adapters)
    en lugar de llamadas directas a TinyDB
  - Es de solo lectura
  - Tiene timeout explícito (5s)
  - Tiene ruta de fallback verificable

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

from services.agent.tools.incidents import (
    IncidentInput,
    IncidentOutput,
    query_incident_by_id,
    search_incidents,
)
from services.agent.tools.inventory import (
    InventoryInput,
    InventoryOutput,
    query_product_stock,
    search_products,
)

logger = logging.getLogger("agent-graph")

# ---------------------------------------------------------------------------
# Palabras clave para enrutamiento semántico
# ---------------------------------------------------------------------------

_INCIDENT_KEYWORDS = {
    "incidente", "incident", "ticket", "caso", "issue",
    "trf-", "trf", "queja", "reclamo", "reclamación",
    "lost parcel", "lost_parcel", "paquete perdido", "paquetes perdidos",
    "delayed delivery", "delayed_delivery", "retraso",
    "wrong address", "wrong_address", "dirección incorrecta",
    "return request", "return_request", "devolución",
    "damage", "daño", "dañado", "satisfacción", "satisfaction",
    "estado del ticket", "estado del incidente",
    "status", "open", "closed", "discarded",
}

_INVENTORY_KEYWORDS = {
    "inventario", "inventory", "stock", "producto", "product",
    "sku", "almacén", "warehouse", "zgz",
    "zapatilla", "auriculares", "sérum", "chino", "cargador",
    "vestido", "crema solar", "sudadera",
    "categoría", "category", "fashion", "electronics", "cosmetics",
    "tenemos stock", "hay stock", "disponible",
    "cantidad", "quantity", "umbral", "threshold",
}

# ---------------------------------------------------------------------------
# Estado del grafo (extendido con resultados de tools)
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    """Estado del agente LangGraph (extendido para HITO 28).

    Ahora incluye resultados de tools externas y metadatos de
    enrutamiento para tracing.
    """
    question: str                         # Pregunta original del usuario
    chunks: list[dict[str, Any]]          # Resultados de retrieve()
    answer: str                           # Respuesta final generada
    error: Optional[str]                  # Mensaje de error si ocurre
    trace: list[dict[str, Any]]           # Historial de nodos ejecutados
    # --- HITO 28: tools externas ---
    incident_result: Optional[dict[str, Any]]   # Resultado de tool_incidents
    inventory_result: Optional[dict[str, Any]]  # Resultado de tool_inventory
    routing_decision: str                       # "rag", "incidents", "inventory", "both"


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
        # Inicializar estado de tools
        state.setdefault("incident_result", None)
        state.setdefault("inventory_result", None)
        # Clasificar la pregunta aquí (en un nodo real) para que persista en el estado
        decision = _classify_question(question)
        state["routing_decision"] = decision
        _log_trace(state, "validate_input", f"OK: '{question[:60]}...' — routing: {decision}")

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


# ---------------------------------------------------------------------------
# Nodos de tools externas (HITO 28)
# ---------------------------------------------------------------------------


def tool_incidents(state: AgentState) -> AgentState:
    """Ejecuta la tool de consulta de incidentes vía MCP Client.

    HITO 29: Ahora se comunica con el MCP Server de TrackFlow
    usando langchain-mcp-adapters (MultiServerMCPClient + SSE),
    en lugar de llamar directamente a TinyDB.

    Analiza la pregunta del usuario y decide si consultar por ID
    específico o buscar con filtros.
    """
    question = state["question"].lower()
    _log_trace(state, "tool_incidents", f"Analizando: '{question[:60]}...'")

    # Detectar si la pregunta pide un incidente específico por ID
    import re
    id_match = re.search(r'(trf[-_]?\d{6,})', question)
    if id_match:
        incident_id = id_match.group(1).upper().replace("_", "-")
        _log_trace(state, "tool_incidents", f"Consultando incidente {incident_id}")
        result = query_incident_by_id(incident_id)
    else:
        # Extraer posibles filtros de la pregunta
        status = None
        category = None
        country = None

        for s in ("open", "closed", "discarded"):
            if s in question:
                status = s.upper()

        from services.incidents_store import list_incidents as _list
        from services.incidents import CATEGORIES, COUNTRIES
        for cat in CATEGORIES:
            if cat.lower().replace("_", " ") in question or cat.lower() in question:
                category = cat
        for c in COUNTRIES:
            if c.lower() in question:
                country = c.upper()

        _log_trace(state, "tool_incidents",
                   f"Buscando: status={status} category={category} country={country}")
        result = search_incidents(
            status=status,
            category=category,
            country=country,
            limit=5,
        )

    state["incident_result"] = result.model_dump()
    if result.success:
        _log_trace(state, "tool_incidents",
                   f"OK: {result.total} incidentes encontrados")
    else:
        _log_trace(state, "tool_incidents",
                   f"FALLBACK: {result.error} — {result.message}")

    return state


def tool_inventory(state: AgentState) -> AgentState:
    """Ejecuta la tool de consulta de inventario.

    Analiza la pregunta del usuario y decide si consultar por ID
    específico o buscar con filtros. Lee del gestor de inventario real.
    """
    question = state["question"].lower()
    _log_trace(state, "tool_inventory", f"Analizando: '{question[:60]}...'")

    # Detectar si la pregunta menciona un producto específico
    import re
    id_match = re.search(r'(?:producto|product|id)\s*(?::|nº|#|número)?\s*(\d+)', question)
    if id_match:
        product_id = int(id_match.group(1))
        _log_trace(state, "tool_inventory", f"Consultando producto ID {product_id}")
        result = query_product_stock(product_id)
    else:
        # Extraer posibles filtros de la pregunta
        category = None
        warehouse = None
        low_stock = any(p in question for p in (
            "stock bajo", "bajo stock", "low stock", "poco stock",
            "agotado", "sin stock", "umbral",
        ))

        for cat in ("fashion", "electronics", "cosmetics"):
            if cat in question:
                category = cat
        if "zgz" in question or "zaragoza" in question:
            warehouse = "ZGZ"
        elif "la" in question or "los ángeles" in question or "los angeles" in question:
            warehouse = "LA"

        _log_trace(state, "tool_inventory",
                   f"Buscando: category={category} warehouse={warehouse} low_stock={low_stock}")
        result = search_products(
            category=category,
            warehouse=warehouse,
            low_stock_only=low_stock,
            limit=10,
        )

    state["inventory_result"] = result.model_dump()
    if result.success:
        _log_trace(state, "tool_inventory",
                   f"OK: {result.total} productos encontrados")
    else:
        _log_trace(state, "tool_inventory",
                   f"FALLBACK: {result.error} — {result.message}")

    return state


# ---------------------------------------------------------------------------
# Enrutamiento semántico (HITO 28)
# ---------------------------------------------------------------------------


def _classify_question(question: str) -> str:
    """Clasifica la pregunta del usuario en una categoría de enrutamiento.

    Returns:
        "rag" — preguntas sobre políticas, procedimientos, documentación
        "incidents" — preguntas sobre tickets, incidentes, quejas
        "inventory" — preguntas sobre productos, stock, inventario
        "both" — preguntas que requieren ambas fuentes
    """
    q = question.lower()

    incident_score = sum(1 for kw in _INCIDENT_KEYWORDS if kw in q)
    inventory_score = sum(1 for kw in _INVENTORY_KEYWORDS if kw in q)

    # Alta certeza de incidentes
    if incident_score >= 1 and inventory_score == 0:
        return "incidents"
    # Alta certeza de inventario
    if inventory_score >= 1 and incident_score == 0:
        return "inventory"
    # Ambos
    if incident_score >= 1 and inventory_score >= 1:
        return "both"
    # Baja certeza o ninguna — usar RAG
    return "rag"


# ---------------------------------------------------------------------------
# Nodos existentes (sin cambios)
# ---------------------------------------------------------------------------


def generate_response(state: AgentState) -> AgentState:
    """Genera respuesta a partir del contexto recuperado y/o tools.

    Si se usaron tools, incorpora sus resultados en la respuesta.
    Si solo se usó RAG, funciona como antes.
    """
    question = state["question"]
    chunks = state.get("chunks", [])
    routing = state.get("routing_decision", "rag")

    _log_trace(state, "generate_response",
               f"Routing: {routing}, {len(chunks)} chunks, "
               f"incident_result={'yes' if state.get('incident_result') else 'no'}, "
               f"inventory_result={'yes' if state.get('inventory_result') else 'no'}")

    # Construir contexto combinado
    combined_parts = []

    # Contexto del RAG
    if chunks:
        context_text = "\n\n".join(
            c.get("content", c.get("text", "")) for c in chunks[:3]
        )
        combined_parts.append(f"Conocimiento de la base:\n{context_text}")

    # Resultado de tool de incidentes
    incident_result = state.get("incident_result")
    if incident_result and isinstance(incident_result, dict) and incident_result.get("success"):
        data = incident_result.get("data", [])
        if data:
            for rec in data:
                combined_parts.append(
                    f"Incidente {rec.get('incident_id', '?')}: "
                    f"estado={rec.get('status', '?')}, "
                    f"categoría={rec.get('category', '?')}, "
                    f"país={rec.get('country', '?')}, "
                    f"fecha={rec.get('date', '?')}"
                )
        # También incluir el mensaje de la tool
        combined_parts.append(
            f"Resultado de búsqueda: {incident_result.get('message', '')}"
        )
    elif incident_result and isinstance(incident_result, dict) and not incident_result.get("success"):
        combined_parts.append(
            f"Nota: {incident_result.get('message', 'No disponible.')}"
        )

    # Resultado de tool de inventario
    inventory_result = state.get("inventory_result")
    if inventory_result and isinstance(inventory_result, dict) and inventory_result.get("success"):
        data = inventory_result.get("data", [])
        if data:
            for prod in data:
                threshold = prod.get("threshold_quantity")
                stock_str = f"stock={prod.get('current_stock', '?')}"
                if threshold is not None:
                    stock_str += f" (umbral={threshold})"
                combined_parts.append(
                    f"Producto '{prod.get('name', '?')}' (SKU: {prod.get('sku', '?')}): "
                    f"{stock_str}, almacén={prod.get('warehouse', '?')}"
                )
        combined_parts.append(
            f"Resultado de búsqueda: {inventory_result.get('message', '')}"
        )
    elif inventory_result and isinstance(inventory_result, dict) and not inventory_result.get("success"):
        combined_parts.append(
            f"Nota: {inventory_result.get('message', 'No disponible.')}"
        )

    combined_context = "\n\n".join(combined_parts)

    try:
        if combined_context.strip():
            # Convertir a formato de lista de dicts que generate_answer espera
            _context_for_llm = [{"text": combined_context, "source": "combinado", "score": 1.0}]
            answer = generate_answer(question, _context_for_llm)
        else:
            # Sin contexto de ninguna fuente
            answer = (
                "No encontré información relevante en la base de conocimiento "
                "de TrackFlow ni en los sistemas de incidentes/inventario "
                "para responder tu pregunta."
            )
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
    con honestidad. Si hay resultados de tools, los usa igual.
    """
    has_tool_data = (
        (state.get("incident_result") and isinstance(state.get("incident_result"), dict)
         and state["incident_result"].get("success"))
        or (state.get("inventory_result") and isinstance(state.get("inventory_result"), dict)
            and state["inventory_result"].get("success"))
    )

    if has_tool_data:
        _log_trace(state, "no_context_response",
                   "Sin contexto RAG pero con datos de tools — pasando a generate")
        # Redirigir a generate_response que sí tiene datos de tools
        return generate_response(state)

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

def route_after_validate(state: AgentState) -> str:
    """Decide la siguiente ruta después de validar la entrada.

    Clasifica la pregunta semánticamente para decidir si usar RAG,
    tools de incidentes, tools de inventario, o ambos.

    Returns:
        Nombre del siguiente nodo:
        - "error_response" si hay error de validación
        - Nombre de tool o "retrieve_knowledge" según clasificación
    """
    if state.get("error"):
        return "error_response"

    decision = state.get("routing_decision", "rag")

    _log_trace(state, "route_after_validate",
               f"Routing: {decision}")

    if decision == "incidents":
        return "tool_incidents"
    elif decision == "inventory":
        return "tool_inventory"
    elif decision == "both":
        # Primero incidents, luego inventory
        return "tool_incidents"
    else:
        return "retrieve_knowledge"


def route_after_tool_incidents(state: AgentState) -> str:
    """Decide la ruta después de ejecutar la tool de incidentes.

    Si también se necesita inventario o RAG, encadena.
    """
    decision = state.get("routing_decision", "rag")
    _log_trace(state, "route_after_tool_incidents",
               f"Routing decision: {decision}")

    if decision == "both":
        # Después de incidents, va a inventory
        return "tool_inventory"
    elif decision == "incidents":
        # Solo incidents — va directo a generate
        return "generate_response"
    else:
        return "generate_response"


def route_after_tool_inventory(state: AgentState) -> str:
    """Decide la ruta después de ejecutar la tool de inventario.

    Si routing era "both", ahora va a retrieve_knowledge para completar
    con el RAG.
    """
    decision = state.get("routing_decision", "rag")
    _log_trace(state, "route_after_tool_inventory",
               f"Routing decision: {decision}")

    if decision == "both":
        # Después de inventory, va al RAG
        return "retrieve_knowledge"
    else:
        return "generate_response"


def route_after_retrieve(state: AgentState) -> str:
    """Decide la siguiente ruta después de recuperar contexto.

    - Si hubo error en retrieve → error_response
    - Si no hay chunks válidos → no_context_response (que puede usar tool data)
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

    Incluye nodos de tools externas (incidentes, inventario) y
    enrutamiento semántico entre RAG y tools.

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
    # HITO 28: nodos de tools externas
    graph.add_node("tool_incidents", tool_incidents)
    graph.add_node("tool_inventory", tool_inventory)

    # Arista inicial
    graph.add_edge(START, "validate_input")

    # --- Arista condicional desde validate_input ---
    # Enruta a la tool adecuada o al RAG según clasificación semántica
    graph.add_conditional_edges(
        "validate_input",
        route_after_validate,
        {
            "retrieve_knowledge": "retrieve_knowledge",
            "tool_incidents": "tool_incidents",
            "tool_inventory": "tool_inventory",
            "error_response": "error_response",
            END: END,
        },
    )

    # --- Aristas para tools externas ---
    # tool_incidents → tool_inventory (si "both") o → generate
    graph.add_conditional_edges(
        "tool_incidents",
        route_after_tool_incidents,
        {
            "tool_inventory": "tool_inventory",
            "generate_response": "generate_response",
        },
    )

    # tool_inventory → retrieve_knowledge (si "both") o → generate
    graph.add_conditional_edges(
        "tool_inventory",
        route_after_tool_inventory,
        {
            "retrieve_knowledge": "retrieve_knowledge",
            "generate_response": "generate_response",
        },
    )

    # --- Arista condicional desde retrieve_knowledge ---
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
        Dict con {answer, trace, error, routing_decision,
                 incident_result, inventory_result}
    """
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": f"run_{int(time.time())}"}}

    initial_state: AgentState = {
        "question": question,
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
        return {
            "answer": result.get("answer", ""),
            "trace": result.get("trace", []),
            "error": result.get("error"),
            "routing_decision": result.get("routing_decision", "rag"),
            "incident_result": result.get("incident_result"),
            "inventory_result": result.get("inventory_result"),
        }
    except Exception as e:
        logger.exception("Error al ejecutar el agente")
        return {
            "answer": f"Error al ejecutar el agente: {str(e)}",
            "trace": [],
            "error": str(e),
            "routing_decision": "rag",
            "incident_result": None,
            "inventory_result": None,
        }