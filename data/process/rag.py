"""
data/process/rag.py — Indexación de documentos de conocimiento en Qdrant.

Uso:
    python -m data.process.rag               # upsert
    python -m data.process.rag --force        # recrea colección desde cero
"""

from __future__ import annotations

import hashlib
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

# Namespace UUID para derivar IDs deterministas del texto
_NS = uuid.uuid5(uuid.NAMESPACE_DNS, "trackflow.ai")


def _point_id(text: str) -> str:
    """UUID determinista basado en el contenido del chunk."""
    return str(uuid.uuid5(_NS, text))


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


def _parse_markdown_sections(text: str) -> list[str]:
    """Divide un documento markdown en chunks basados en secciones ##."""
    lines = text.split("\n")
    chunks: list[str] = []
    current_section: list[str] = []
    in_section = False

    for line in lines:
        if line.startswith("## "):
            if in_section and current_section:
                chunk = "\n".join(current_section).strip()
                if len(chunk) >= MIN_CHUNK_LENGTH:
                    chunks.append(chunk)
            current_section = [line]
            in_section = True
        elif in_section:
            current_section.append(line)

    if in_section and current_section:
        chunk = "\n".join(current_section).strip()
        if len(chunk) >= MIN_CHUNK_LENGTH:
            chunks.append(chunk)

    if not chunks and text.strip():
        chunks.append(text.strip())

    return chunks


def embed(text: str) -> list[float]:
    """Genera embedding para un texto."""
    model = _get_embedding_model()
    for embedding in model.embed(text):
        return embedding.tolist()
    return []


def setup(*, force_recreate: bool = False) -> int:
    """Indexa todos los documentos de company-knowledge-base en Qdrant."""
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

    md_files = sorted(DOCS_DIR.glob("*.md"))
    if not md_files:
        logger.warning("No se encontraron archivos .md en %s", DOCS_DIR)
        return 0

    all_chunks: list[dict] = []
    for md_path in md_files:
        text = md_path.read_text(encoding="utf-8")
        sections = _parse_markdown_sections(text)
        logger.info("  %s → %d chunks", md_path.name, len(sections))
        for chunk_text in sections:
            all_chunks.append({
                "text": chunk_text,
                "source": md_path.name,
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
            points.append(
                models.PointStruct(
                    id=_point_id(c["text"]),
                    vector=emb.tolist(),
                    payload={"text": c["text"], "source": c["source"]},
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
