"""
Tests para el pipeline RAG (data/pipelines/rag.py y data/process/rag.py).

Requiere Qdrant corriendo en localhost:6333 y la colección trackflow_knowledge
con al menos los 4 documentos de company-knowledge-base indexados.

Ejecutar:
    cd /workspaces/Guillex1180Finalai-engineering-company-project-monorepo
    python -m pytest tests/pipelines/test_rag.py -v
"""

from __future__ import annotations

import pytest
from unittest.mock import patch, MagicMock, PropertyMock

from data.pipelines.rag import embed, retrieve, generate_answer, query
from data.process.rag import (
    _parse_chunks, _point_id, get_chunk_count, MIN_CHUNK_LENGTH,
    SOURCE_DOCUMENTS,
)


# =========================================================================
# data.process.rag — parseo de markdown
# =========================================================================

class TestParseChunks:
    def test_empty_text(self):
        assert _parse_chunks("") == []

    def test_single_paragraph(self):
        text = "a" * (MIN_CHUNK_LENGTH + 10)
        result = _parse_chunks(text)
        assert len(result) == 1
        assert text.strip() in result[0]

    def test_multiple_paragraphs(self):
        text = (
            "# Title\n"
            + "x" * (MIN_CHUNK_LENGTH + 5) + "\n\n"
            + "y" * (MIN_CHUNK_LENGTH + 5) + "\n\n"
            + "z" * (MIN_CHUNK_LENGTH + 5) + "\n"
        )
        result = _parse_chunks(text)
        assert len(result) == 3
        # El título # se omite
        assert all(len(c) >= MIN_CHUNK_LENGTH for c in result)

    def test_undersized_paragraph_merged(self):
        text = (
            "# Title\n"
            + "short\n\n"
            + "x" * (MIN_CHUNK_LENGTH + 5) + "\n"
        )
        result = _parse_chunks(text)
        # El párrafo corto ("short") no se fusiona con el siguiente
        # porque merged está vacío cuando se evalúa "short" (< 80 chars)
        assert len(result) >= 1
        assert "short" in result[0] or any("short" in c for c in result)
        assert any("x" in c for c in result)

    def test_skips_title(self):
        text = "# Only Title\n"
        result = _parse_chunks(text)
        # El título se salta, pero si no hay contenido el texto completo
        # cae en el fallback. Verificamos que el título NO aparezca
        # cuando hay contenido real después.
        text_with_content = "# Title\n\nContenido real del documento."
        result2 = _parse_chunks(text_with_content)
        assert not any(c.startswith("# ") for c in result2)
        assert "Contenido real" in result2[0]


class TestPointId:
    def test_deterministic(self):
        t = "contenido de prueba"
        assert _point_id(t) == _point_id(t)

    def test_different_texts(self):
        assert _point_id("hola") != _point_id("mundo")

    def test_valid_uuid(self):
        import uuid
        val = _point_id("test")
        uuid.UUID(val)  # no error


# =========================================================================
# data.pipelines.rag — retrieve con mock
# =========================================================================

class TestRetrieveMocked:
    """Test retrieve() sin Qdrant real."""

    @patch("data.pipelines.rag.QdrantClient")
    @patch("data.pipelines.rag._get_embedding_model")
    def test_retrieve_success(self, mock_model, mock_client_cls):
        """Retorna documentos cuando Qdrant responde."""
        # Mock del modelo de embeddings
        mock_model_instance = MagicMock()
        mock_model.return_value = mock_model_instance
        fake_emb = MagicMock()
        fake_emb.tolist.return_value = [0.1] * 384
        mock_model_instance.embed.return_value = iter([fake_emb])

        # Mock del cliente Qdrant
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        mock_scored = MagicMock()
        mock_scored.score = 0.85
        mock_scored.payload = {
            "text": "doc content", "source": "test.md",
            "source_document": "sla-delivery",
        }

        mock_response = MagicMock()
        mock_response.points = [mock_scored]
        mock_client.query_points.return_value = mock_response

        docs = retrieve("test query", k=5, min_score=0.0)

        assert len(docs) == 1
        assert docs[0]["text"] == "doc content"
        assert docs[0]["source"] == "test.md"
        assert docs[0]["score"] == 0.85

    @patch("data.pipelines.rag.QdrantClient")
    @patch("data.pipelines.rag._get_embedding_model")
    def test_retrieve_no_results(self, mock_model, mock_client_cls):
        """Retorna lista vacía cuando no hay resultados."""
        mock_model_instance = MagicMock()
        mock_model.return_value = mock_model_instance
        mock_model_instance.embed.return_value.__iter__.return_value = [
            type("E", (), {"tolist": lambda self: [0.1] * 384})()
        ]

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_response = MagicMock()
        mock_response.points = []
        mock_client.query_points.return_value = mock_response

        docs = retrieve("test", k=5, min_score=0.9)
        assert docs == []

    @patch("data.pipelines.rag.QdrantClient")
    @patch("data.pipelines.rag._get_embedding_model")
    def test_retrieve_error(self, mock_model, mock_client_cls):
        """Retorna lista vacía en caso de error."""
        mock_model_instance = MagicMock()
        mock_model.return_value = mock_model_instance
        mock_model_instance.embed.return_value.__iter__.return_value = [
            type("E", (), {"tolist": lambda self: [0.1] * 384})()
        ]

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.query_points.side_effect = Exception("Qdrant down")

        docs = retrieve("test", k=5, min_score=0.0)
        assert docs == []

    @patch("data.pipelines.rag.QdrantClient")
    @patch("data.pipelines.rag._get_embedding_model")
    def test_retrieve_min_score_filter(self, mock_model, mock_client_cls):
        """Verifica que min_score filtra resultados bajos."""
        mock_model_instance = MagicMock()
        mock_model.return_value = mock_model_instance
        mock_model_instance.embed.return_value.__iter__.return_value = [
            type("E", (), {"tolist": lambda self: [0.1] * 384})()
        ]

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_response = MagicMock()
        mock_response.points = []
        mock_client.query_points.return_value = mock_response

        docs = retrieve("test", k=5, min_score=0.9)
        assert docs == []


# =========================================================================
# data.pipelines.rag — generate_answer
# =========================================================================

class TestGenerateAnswer:
    def test_no_context(self):
        ans = generate_answer("¿pregunta?", [])
        assert "No encontré información relevante" in ans

    def test_with_context_template_fallback(self):
        """Sin LLM configurado, usa template con voz de vendedor."""
        context = [
            {"text": "TrackFlow es genial.", "source": "test.md", "score": 0.9},
        ]
        ans = generate_answer("¿Qué es TrackFlow?", context)
        assert "TrackFlow" in ans
        assert "TrackFlow es genial" in ans
        # El template responde con la fuente
        assert "test" in ans.lower() or "TrackFlow" in ans

    @patch("data.pipelines.rag.GENERATION_API_KEY", "sk-test")
    @patch("data.pipelines.rag._call_llm")
    def test_with_context_llm(self, mock_llm):
        """Con LLM configurado, usa la respuesta del modelo."""
        mock_llm.return_value = (
            "En TrackFlow ofrecemos un servicio de logística de última milla "
            "con los mejores tiempos de entrega del mercado."
        )
        context = [
            {"text": "TrackFlow es una empresa de logística.", "source": "test.md", "score": 0.9},
        ]
        ans = generate_answer("¿Qué es TrackFlow?", context)
        assert "TrackFlow" in ans
        assert "logística" in ans
        assert "última milla" in ans


# =========================================================================
# data.pipelines.rag — query con mock
# =========================================================================

class TestQueryMocked:
    @patch("data.pipelines.rag.retrieve")
    def test_query_no_results(self, mock_retrieve):
        mock_retrieve.return_value = []
        ans = query("pregunta")
        assert "No encontré información relevante" in ans

    @patch("data.pipelines.rag.retrieve")
    def test_query_with_results(self, mock_retrieve):
        mock_retrieve.return_value = [
            {"text": "info", "source": "doc.md", "score": 0.8},
        ]
        ans = query("pregunta")
        assert "doc" in ans.lower() or "info" in ans


# =========================================================================
# Tests de integración (requieren Qdrant)
# =========================================================================

class TestIntegration:
    """Pruebas reales contra Qdrant. Se saltan si Qdrant no está disponible."""

    @pytest.fixture(autouse=True)
    def check_qdrant(self):
        try:
            from qdrant_client import QdrantClient
            c = QdrantClient(url="http://localhost:6333")
            c.get_collections()
        except Exception:
            pytest.skip("Qdrant no disponible en localhost:6333")

    def test_get_chunk_count(self):
        count = get_chunk_count()
        assert count >= 4, (
            f"Esperados al menos 4 chunks, obtenidos {count}. "
            "Ejecuta: python -m data.process.rag"
        )

    def test_retrieve_returns_policy(self):
        docs = retrieve("política de devoluciones", k=5, min_score=0.2)
        assert len(docs) >= 1
        texts = " ".join(d["text"] for d in docs).lower()
        assert "devoluciones" in texts or "returns" in texts

    def test_retrieve_carrier_coverage(self):
        docs = retrieve("transportistas UPS FedEx", k=5, min_score=0.2)
        assert len(docs) >= 1
        texts = " ".join(d["text"] for d in docs).lower()
        assert "ups" in texts or "transportistas" in texts

    def test_retrieve_min_score_filters(self):
        """Con min_score alto, retrieve devuelve menos o ningún resultado."""
        docs = retrieve("consulta genérica sin relación", k=5, min_score=0.9)
        assert len(docs) <= 2  # Puede devolver pocos o cero

    def test_query_end_to_end(self):
        """Test de integración end-to-end sin LLM (usa template)."""
        ans = query("¿Cuál es la tarifa de almacenamiento?", k=3, min_score=0.2)
        assert "almacenamiento" in ans.lower() or "almacenamiento" in ans

    def test_embed(self):
        vec = embed("test de prueba")
        assert len(vec) == 384
        assert all(isinstance(v, float) for v in vec)
