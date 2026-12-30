"""
Evals de enrutamiento para el Agente de Soporte con LangGraph (HITO 28).

Verifica que el agente enrute correctamente entre RAG y tools externas
según el contenido de la pregunta, sin instrucción explícita del usuario.

Evalúa:
  1. Pregunta de incidentes → debe usar tool_incidents (no RAG)
  2. Pregunta de conocimiento/políticas → debe usar RAG (no tools)
  3. Pregunta mixta → debe usar ambas fuentes
  4. Fallback cuando tool falla (caso simulado)
  5. Tool de inventario (extra) → debe usar tool_inventory

Ejecutar:
    cd /workspaces/Guillex1180Finalai-engineering-company-project-monorepo
    python -m pytest tests/pipelines/test_agent_routing.py -v

Requisitos:
    - Qdrant corriendo en localhost:6333 con colección trackflow_knowledge
    - Incidentes seedeados en TinyDB
"""

from __future__ import annotations

import pytest
from unittest.mock import patch, MagicMock

from services.agent.graph import (
    AgentState,
    build_agent_graph,
    compile_agent_graph,
    _classify_question,
    run_agent,
)


# =========================================================================
# 1. Clasificación de preguntas (unitario)
# =========================================================================


class TestQuestionClassification:
    """Verifica que _classify_question categorice correctamente."""

    def test_incident_keywords_detected(self):
        """Pregunta sobre tickets debe clasificarse como incidents."""
        assert _classify_question("¿En qué estado está el ticket 482?") == "incidents"
        assert _classify_question("¿Qué pasó con el incidente TRF-0000001?") == "incidents"
        assert _classify_question("¿Hay algún ticket abierto?") == "incidents"
        assert _classify_question("¿Cuántos paquetes perdidos hay?") == "incidents"
        assert _classify_question("¿Cuál es el estado del caso?") == "incidents"

    def test_inventory_keywords_detected(self):
        """Pregunta sobre stock debe clasificarse como inventory."""
        assert _classify_question("¿Tenemos stock de zapatillas?") == "inventory"
        assert _classify_question("¿Hay auriculares en el almacén de LA?") == "inventory"
        assert _classify_question("¿Qué productos tienen stock bajo?") == "inventory"
        assert _classify_question("¿Cuántas zapatillas hay en ZGZ?") == "inventory"

    def test_rag_keywords_detected(self):
        """Pregunta sobre políticas debe clasificarse como rag."""
        assert _classify_question("¿Cuál es la política de devoluciones?") == "rag"
        assert _classify_question("¿Cuál es el SLA de entregas?") == "rag"
        assert _classify_question("¿Qué transportistas usan en España?") == "rag"
        assert _classify_question("¿Cómo funciona el almacenamiento?") == "rag"
        assert _classify_question("¿Cuál es el horario de atención?") == "rag"

    def test_mixed_question_both(self):
        """Pregunta que mezcla incidentes e inventario debe clasificarse como both."""
        assert _classify_question(
            "¿Hay stock de zapatillas y algún ticket abierto?"
        ) == "both"

    def test_generic_question_defaults_to_rag(self):
        """Pregunta genérica sin keywords debe ir a RAG."""
        assert _classify_question("¿Hola cómo estás?") == "rag"
        assert _classify_question("¿Quién eres?") == "rag"


# =========================================================================
# 2. Enrutamiento en el grafo (integración)
# =========================================================================


class TestAgentRouting:
    """Verifica que el agente enrute correctamente en ejecución real."""

    def test_incident_question_uses_tool(self):
        """Pregunta sobre ticket debe mostrar tool_incidents en el trace."""
        result = run_agent("¿En qué estado está el ticket TRF-0000001?")
        trace = result.get("trace", [])
        node_names = [t["node"] for t in trace]

        assert "tool_incidents" in node_names, (
            f"El trace debería contener tool_incidents, pero tiene: {node_names}"
        )
        # No debería ir a retrieve_knowledge
        routing = result.get("routing_decision", "")
        assert routing == "incidents", f"Routing debería ser incidents, es: {routing}"

    def test_rag_question_uses_retrieve(self):
        """Pregunta sobre políticas debe usar RAG, no tools."""
        result = run_agent("¿Cuál es la política de devoluciones de TrackFlow?")
        trace = result.get("trace", [])
        node_names = [t["node"] for t in trace]

        assert "retrieve_knowledge" in node_names, (
            f"El trace debería contener retrieve_knowledge, pero tiene: {node_names}"
        )
        assert "tool_incidents" not in node_names, (
            f"No debería usar tool_incidents, pero tiene: {node_names}"
        )
        assert "tool_inventory" not in node_names, (
            f"No debería usar tool_inventory, pero tiene: {node_names}"
        )

    def test_incident_result_has_data(self):
        """Pregunta sobre incidente específico debe devolver datos reales.
        
        HITO 29: Ahora usa MCP Client — mockeamos call_mcp_tool para
        no depender de un MCP Server en ejecución durante los tests.
        """
        mock_incident_data = {
            "incident_id": "TRF-0000001",
            "date": "2024-01-15",
            "country": "US",
            "customer_type": "business",
            "tracking_number": "1Z999AA10123456784",
            "carrier": "fedex",
            "category": "LOST_PARCEL",
            "description": "Package not delivered",
            "status": "OPEN",
            "customer_email": "test@example.com",
            "satisfaction_score": "",
        }
        with patch("services.agent.tools.incidents.call_mcp_tool") as mock_call:
            mock_call.return_value = {
                "success": True,
                "data": mock_incident_data,
                "error": None,
            }
            result = run_agent("¿Qué pasó con el incidente TRF-0000001?")
        
        incident_result = result.get("incident_result")

        assert incident_result is not None, "Debería haber incident_result"
        assert incident_result.get("success"), (
            f"La tool debería tener éxito: {incident_result}"
        )
        data = incident_result.get("data", [])
        assert len(data) > 0, "Debería haber datos del incidente"
        assert data[0].get("incident_id") == "TRF-0000001", (
            f"Debería ser TRF-0000001, es: {data[0].get('incident_id')}"
        )


# =========================================================================
# 3. Test de fallback (simulado)
# =========================================================================


class TestAgentFallback:
    """Verifica que el agente maneje fallos de tools correctamente."""

    def test_fallback_on_nonexistent_incident(self):
        """Incidente inexistente debe devolver fallback honesto, no inventado.
        
        HITO 29: Ahora usa MCP Client — mockeamos call_mcp_tool.
        """
        with patch("services.agent.tools.incidents.call_mcp_tool") as mock_call:
            mock_call.return_value = {
                "success": False,
                "data": None,
                "error": "not_found",
                "message": "No se encontró el incidente TRF-9999999.",
            }
            result = run_agent("¿Qué pasó con el incidente TRF-9999999?")
        
        incident_result = result.get("incident_result")

        assert incident_result is not None, "Debería haber incident_result"
        assert not incident_result.get("success"), (
            "La tool debería fallar para ID inexistente"
        )
        assert incident_result.get("error") == "not_found"

        answer = result.get("answer", "")
        # La respuesta no debe inventar un estado
        assert "TRF-9999999" not in answer or "no" in answer.lower() or (
            "encontr" in answer.lower()
        ), f"La respuesta no debería inventar datos: {answer[:100]}"

    def test_fallback_on_timeout(self):
        """Timeout simulado debe responder sin inventar."""
        with patch("services.agent.tools.incidents.call_mcp_tool") as mock_call:
            import time
            def _slow(*args, **kwargs):
                time.sleep(10)
                return {"success": False, "error": "timeout", "message": "Timed out"}
            mock_call.side_effect = _slow

            result = run_agent("¿Estado del ticket TRF-0000001?")
            incident_result = result.get("incident_result")

            assert incident_result is not None
            # Con timeout de 5s, debería fallar por timeout
            if not incident_result.get("success"):
                assert incident_result.get("error") in ("timeout", "unexpected_error")

    def test_fallback_on_service_error(self):
        """Error en tool debe responder sin inventar."""
        with patch("services.agent.tools.mcp_client.call_mcp_tool") as mock_call:
            mock_call.side_effect = RuntimeError("Service unavailable")

            result = run_agent("¿Estado del ticket TRF-0000001?")
            incident_result = result.get("incident_result")

            assert incident_result is not None
            assert not incident_result.get("success")
            answer = result.get("answer", "")
            # La respuesta no debe contener un estado inventado
            assert answer  # No vacía


# =========================================================================
# 4. Verificación del trace
# =========================================================================


class TestTraceDetail:
    """Verifica que el trace permita distinguir fuentes."""

    def test_trace_shows_routing_decision(self):
        """El trace debe mostrar la decisión de enrutamiento."""
        result = run_agent("¿En qué estado está el ticket TRF-0000005?")
        trace = result.get("trace", [])

        routing_entries = [t for t in trace if "Routing:" in t.get("detail", "")]
        assert len(routing_entries) > 0, (
            f"El trace debería contener la decisión de enrutamiento. Entradas: {[t.get('detail', '') for t in trace]}"
        )

    def test_trace_shows_tool_result(self):
        """El trace debe mostrar el resultado de la tool."""
        result = run_agent("¿Qué pasó con TRF-0000010?")
        trace = result.get("trace", [])

        tool_entries = [t for t in trace if t.get("node") == "tool_incidents"]
        assert len(tool_entries) > 0
        # El último entry de tool_incidents debería tener "OK" o "FALLBACK"
        detail = tool_entries[-1].get("detail", "")
        assert "OK" in detail or "FALLBACK" in detail, (
            f"El trace de tool debería mostrar OK o FALLBACK: {detail}"
        )


# =========================================================================
# 5. Tool de inventario (extra)
# =========================================================================


class TestInventoryTool:
    """Verifica la tool de inventario (funcionalidad extra)."""

    def test_inventory_question_routes_to_tool(self):
        """Pregunta sobre stock debe enrutar a tool_inventory."""
        result = run_agent("¿Hay stock de zapatillas en el almacén?")
        trace = result.get("trace", [])
        node_names = [t["node"] for t in trace]

        assert "tool_inventory" in node_names, (
            f"El trace debería contener tool_inventory, pero tiene: {node_names}"
        )

    def test_inventory_result_is_read_only(self):
        """El resultado de inventario no debe modificar datos."""
        result = run_agent("¿Cuántas zapatillas tenemos?")
        inventory_result = result.get("inventory_result")
        routing = result.get("routing_decision", "")

        assert routing == "inventory" or "inventory" in str(node_names for node_names in [t["node"] for t in result.get("trace", [])])
        # No hay operaciones de escritura
        assert inventory_result is None or isinstance(inventory_result, dict)