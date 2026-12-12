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
    _parse_markdown_sections, _point_id, get_chunk_count, MIN_CHUNK_LENGTH,
)


# =========================================================================
# data.process.rag — parseo de markdown
# =========================================================================

class TestParseMarkdownSections:
    def test_empty_text(self):
        assert _parse_markdown_sections("") == []

    def test_no_headers_short(self):
        text = "Hola mundo"
        # Fallback: texto sin ## se devuelve como chunk único
        result = _parse_markdown_sections(text)
        # Sin ## el parseo no genera chunks pero el fallback atrapa todo texto
        # "Hola mundo" (10 chars) es < MIN_CHUNK_LENGTH (80) pero igual se incluye
        assert len(result) == 1
        assert result[0] == "Hola mundo"

    def test_no_headers_long(self):
        text = "a" * (MIN_CHUNK_LENGTH + 10)
        result = _parse_markdown_sections(text)
        assert len(result) == 1
        assert result[0] == text

    def test_with_sections(self):
        text = (
            "# Title\n"
            "some intro\n"
            "## Section One\n"
            "content of section one that is long enough to pass the threshold. "
            + ("x" * MIN_CHUNK_LENGTH)
            + "\n"
            "## Section Two\n"
            "content of section two.\n"
        )
        result = _parse_markdown_sections(text)
        # La sección ## Two es muy corta (< MIN_CHUNK_LENGTH) y se descarta
        # Solo se devuelve la sección ## One si supera el umbral
        assert 1 <= len(result) <= 2

    def test_undersized_section_dropped(self):
        text = (
            "## Tiny\n"
            "short\n"
            "## Big\n"
            + "y" * (MIN_CHUNK_LENGTH + 5) + "\n"
        )
        result = _parse_markdown_sections(text)
        assert len(result) == 1
        assert "Big" in result[0]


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
        # fastembed.embed() es un generador; mock para que devuelva un embedding
        fake_emb = MagicMock()
        fake_emb.tolist.return_value = [0.1] * 384
        mock_model_instance.embed.return_value = iter([fake_emb])

        # Mock del cliente Qdrant
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        mock_scored = MagicMock()
        mock_scored.score = 0.85
        mock_scored.payload = {"text": "doc content", "source": "test.md"}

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


# =========================================================================
# data.pipelines.rag — generate_answer
# =========================================================================

class TestGenerateAnswer:
    def test_no_context(self):
        ans = generate_answer("¿pregunta?", [])
        assert "No encontré información relevante" in ans

    def test_with_context(self):
        context = [
            {"text": "TrackFlow es genial.", "source": "test.md", "score": 0.9},
        ]
        ans = generate_answer("¿Qué es TrackFlow?", context)
        assert "test.md" in ans
        assert "TrackFlow es genial" in ans
        assert "1 documento" in ans or "1" in ans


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
        assert "doc.md" in ans
        assert "info" in ans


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

    def test_query_end_to_end(self):
        ans = query("¿Cuál es la tarifa de almacenamiento?", k=3, min_score=0.2)
        assert "No encontré" not in ans
        assert "almacenamiento" in ans.lower() or "18 USD" in ans

    def test_embed(self):
        vec = embed("test de prueba")
        assert len(vec) == 384
        assert all(isinstance(v, float) for v in vec)
