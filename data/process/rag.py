"""
data/process/rag.py — Indexación de documentos de conocimiento en Qdrant.

Uso:
    python -m data.process.rag               # upsert
    python -m data.process.rag --force        # recrea colección desde cero
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from pathlib import Path

from qdrant_client import QdrantClient, models

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("rag-indexer")

# Constantes
COLLECTION_NAME = "trackflow_knowledge"
VECTOR_SIZE = 384  # all-MiniLM-L6-v2
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
DOCS_DIR = Path(__file__).resolve().parent.parent.parent / \
    "docs" / "company-knowledge-base"
BATCH_SIZE = 32
MIN_CHUNK_LENGTH = 80

# Documentos fuente del BRIEFING (excluir company-overview que no está en el brief)
SOURCE_DOCUMENTS = [
    "trackflow-sla-delivery.es.md",
    "trackflow-returns-policy.es.md",
    "trackflow-carrier-coverage.es.md",
    "trackflow-storage-pricing.es.md",
]

# Namespace UUID para derivar IDs deterministas del texto
_NS = uuid.uuid5(uuid.NAMESPACE_DNS, "trackflow.ai")


def _point_id(text: str) -> str:
    """UUID determinista basado en el contenido del chunk."""
    return str(uuid.uuid5(_NS, text))


def _get_source_document_alias(filename: str) -> str:
    """Convierte nombre de archivo al alias del BRIEFING."""
    mapping = {
        "trackflow-sla-delivery.es.md": "sla-delivery",
        "trackflow-returns-policy.es.md": "returns-policy",
        "trackflow-carrier-coverage.es.md": "carrier-coverage",
        "trackflow-storage-pricing.es.md": "storage-pricing",
        "trackflow-company-overview.es.md": "company-overview",
    }
    return mapping.get(filename, filename.replace(".es.md", "").replace(".md", ""))


def _parse_chunks(text: str) -> list[str]:
    """
    Divide un documento markdown en chunks semánticos.

    Usa el doble salto de línea (párrafo) como separador natural.
    Si un párrafo es muy corto (< MIN_CHUNK_LENGTH), se fusiona con
    el siguiente. Si es muy largo, se queda solo.
    """
    lines = text.split("\n")
    paragraphs = []
    current = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if current:
                paragraphs.append("\n".join(current))
                current = []
        else:
            # Saltar el título principal (#)
            if stripped.startswith("# ") and not current:
                continue
            current.append(line)

    if current:
        paragraphs.append("\n".join(current))

    # Fusionar párrafos cortos con el siguiente
    merged = []
    for p in paragraphs:
        p = p.strip()
        if not p:
            continue
        if len(p) < MIN_CHUNK_LENGTH and merged:
            merged[-1] = merged[-1] + "\n\n" + p
        else:
            merged.append(p)

    # Si no hay chunks, devolver todo el texto
    if not merged and text.strip():
        merged = [text.strip()]

    return merged


# Modelo de embeddings (lazy singleton)
_model = None


def _get_embedding_model():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding(
            model_name="sentence-transformers/all-MiniLM-L6-v2")
        logger.info(
            "Modelo de embeddings cargado: all-MiniLM-L6-v2 (fastembed)")
    return _model


def embed(text: str) -> list[float]:
    """Genera embedding para un texto."""
    model = _get_embedding_model()
    for embedding in model.embed(text):
        return embedding.tolist()
    return []


def _get_first_heading(text: str) -> str:
    """Extrae el primer título # del texto."""
    for line in text.split("\n"):
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def setup(*, force_recreate: bool = False) -> int:
    """Indexa los documentos fuente del BRIEFING en Qdrant."""
    client = QdrantClient(url=QDRANT_URL)
    model = _get_embedding_model()

    if force_recreate:
        try:
            client.delete_collection(COLLECTION_NAME)
            logger.info(
                "Colección %s eliminada (force_recreate=True)", COLLECTION_NAME)
        except Exception:
            pass

    collections = [c.name for c in client.get_collections().collections]
    if COLLECTION_NAME not in collections:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=models.VectorParams(
                size=VECTOR_SIZE, distance=models.Distance.COSINE),
        )
        logger.info("Colección %s creada (%d dims, COSINE)",
                    COLLECTION_NAME, VECTOR_SIZE)

    # Indexar solo los documentos del BRIEFING
    all_chunks: list[dict] = []
    for filename in SOURCE_DOCUMENTS:
        md_path = DOCS_DIR / filename
        if not md_path.exists():
            logger.warning("Documento no encontrado: %s", filename)
            continue

        text = md_path.read_text(encoding="utf-8")
        sections = _parse_chunks(text)
        source_alias = _get_source_document_alias(filename)
        section_title = _get_first_heading(text)

        logger.info("  %s → %d chunks", filename, len(sections))

        for idx, chunk_text in enumerate(sections):
            all_chunks.append({
                "text": chunk_text,
                "source": filename,
                "source_document": source_alias,
                "section": section_title,
                "company": "trackflow",
                "language": "es",
                "chunk_index": idx,
            })

    if not all_chunks:
        logger.warning("No se generaron chunks válidos")
        return 0

    logger.info("Generando embeddings para %d chunks...", len(all_chunks))
    total_upserted = 0

    for i in range(0, len(all_chunks), BATCH_SIZE):
        batch = all_chunks[i: i + BATCH_SIZE]
        texts = [c["text"] for c in batch]
        embeddings_list = list(model.embed(texts))

        points = []
        for idx, (c, emb) in enumerate(zip(batch, embeddings_list)):
            payload = {
                "text": c["text"],
                "source": c["source"],
                "source_document": c["source_document"],
                "section": c["section"],
                "company": c["company"],
                "language": c["language"],
                "chunk_index": c["chunk_index"],
            }
            points.append(
                models.PointStruct(
                    id=_point_id(c["text"]),
                    vector=emb.tolist(),
                    payload=payload,
                )
            )

        client.upsert(collection_name=COLLECTION_NAME, points=points)
        total_upserted += len(points)
        logger.info("  Batch %d/%d upsertado (%d points)", i // BATCH_SIZE + 1,
                    (len(all_chunks) + BATCH_SIZE - 1) // BATCH_SIZE, len(points))

    logger.info("Indexación completada: %d chunks insertados en %s",
                total_upserted, COLLECTION_NAME)
    return total_upserted


def get_chunk_count() -> int:
    """Retorna el número de puntos en la colección."""
    client = QdrantClient(url=QDRANT_URL)
    try:
        result = client.get_collection(COLLECTION_NAME)
        return result.points_count
    except Exception:
        return 0


if __name__ == "__main__":
    force = "--force" in sys.argv
    count = setup(force_recreate=force)
    print(f"Total chunks indexados: {count}")
