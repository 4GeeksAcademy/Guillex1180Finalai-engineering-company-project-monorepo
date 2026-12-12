# Diseño del Sistema RAG — TrackFlow Knowledge Base

## 1. Resumen

El sistema RAG (Retrieval-Augmented Generation) permite a usuarios internos
de TrackFlow consultar la base de conocimiento corporativa en lenguaje natural.
Combina **recuperación semántica** vía Qdrant con **generación de respuestas**
estructuradas (sin LLM externo — usa un template inteligente que formatea los
chunks recuperados como un informe con citas).

## 2. Arquitectura

```
Usuario
  │
  ▼
  POST /knowledge/query
  │                     ┌───────────────────┐
  ├─► knowledge.py ────►  Router (FastAPI)  │
  │                     └────────┬──────────┘
  │                              │
  │                    retrieve(query, k, min_score)
  │                              │
  │                     ┌────────▼──────────┐
  │                     │  Embedding model   │
  │                     │  (fastembed        │
  │                     │   all-MiniLM-L6-v2)│
  │                     └────────┬──────────┘
  │                              │ vector (384d)
  │                     ┌────────▼──────────┐
  │                     │  Qdrant            │
  │                     │  (vector DB)       │
  │                     │  Cosine Similarity │
  │                     └────────┬──────────┘
  │                              │ ScoredPoint[]
  │                     ┌────────▼──────────┐
  │                     │  generate_answer() │
  │                     │  (Template-based)  │
  │                     └────────┬──────────┘
  │                              │ Markdown string
  └─────► JSON { answer, sources }
```

### Componentes

| Componente | Tecnología | Rol |
|---|---|---|
| **API** | FastAPI (Python 3.12) | Endpoint REST `/knowledge/query` |
| **Vector DB** | Qdrant (localhost:6333) | Almacenamiento y búsqueda semántica |
| **Embeddings** | fastembed (all-MiniLM-L6-v2) | Texto → vector de 384 dimensiones |
| **Indexador** | `data/process/rag.py` | Procesa documentos Markdown → chunks → Qdrant |
| **Pipeline** | `data/pipelines/rag.py` | Orquestación retrieve + generate |
| **UI** | Next.js (`uis/backoffice/`) | Interfaz de consulta |

## 3. Pipeline de Indexación

```
data/company-knowledge-base/*.md
  │
  ▼
_parse_markdown_sections()
  │  Divide por ## (secciones)
  │  Descarta secciones < 80 caracteres
  ▼
embed() (fastembed → vector 384d)
  │
  ▼
_point_id() (UUID determinista vía MD5)
  │
  ▼
Qdrant.upsert() → colección "trackflow_knowledge"
```

### Chunking

- **Separador**: `##` (headers nivel 2 en Markdown)
- **Umbral mínimo**: `MIN_CHUNK_LENGTH = 80` caracteres
- **Fallback**: si el documento no tiene `##`, se indexa como un solo chunk
- **Campos guardados**: `text` (el contenido), `source` (nombre del archivo)

### Embeddings

- **Modelo**: `all-MiniLM-L6-v2` (vía fastembed)
- **Dimensiones**: 384
- **Similitud**: Coseno (Cosine)
- **Carga**: Lazy singleton via `_get_embedding_model()`

## 4. Pipeline de Consulta (RAG)

### retrieve(query, k=5, min_score=0.2)

1. Genera embedding de la query via `_get_embedding_model().embed(query)`
2. Llama a `QdrantClient.query_points()` en la colección `trackflow_knowledge`
3. Filtra por `score_threshold` y limita a los top-k resultados
4. Retorna lista de dicts: `[{text, source, score}, ...]`

### generate_answer(question, context_chunks)

1. Ordena chunks por score descendente
2. Formatea cada chunk como cita numerada:
   ```
   [{n}] (fuente: {source}, relevancia: {score})
   {texto}
   ```
3. Construye respuesta en Markdown con resumen introductorio
4. No usa LLM — template puro

### query(question, k=5, min_score=0.2)

Orquestador:
```
chunks = retrieve(question, k, min_score)
answer = generate_answer(question, chunks)
return answer
```

## 5. API REST

### POST /knowledge/query

```json
{
  "question": "¿Cuál es la política de devoluciones?",
  "k": 3,
  "min_score": 0.2
}
```

**Response (200)**:

```json
{
  "question": "¿Cuál es la política de devoluciones?",
  "answer": "# Answer en Markdown...",
  "sources": [
    {"text": "...", "source": "trackflow-returns-policy.es.md", "score": 0.38}
  ]
}
```

**Response (404)**: `{"detail": "No se encontró información relevante..."}`

### GET /knowledge/health

```json
{"status": "ok", "collection": "trackflow_knowledge", "collections_accessible": true}
```

## 6. Colección Qdrant

| Propiedad | Valor |
|---|---|
| Nombre | `trackflow_knowledge` |
| Dimensión | 384 |
| Distancia | Cosine |
| Puntos actuales | 4 (4 chunks indexados) |

## 7. Tests

- **20 tests** (17 unitarios con mock + 3 de integración contra Qdrant real)
- Unitarios: parseo de markdown, point_id, retrieve, generate_answer, query
- Integración: chunk count, retrieve real, query end-to-end, embed real
- Ejecución: `python -m pytest tests/pipelines/test_rag.py -v`

## 8. Decisiones Técnicas

### ¿Por qué fastembed y no OpenAI Embeddings API?
- Sin dependencia externa ni costo por API call
- all-MiniLM-L6-v2: 384 dimensiones, rápido en CPU, calidad aceptable
- Se carga lazy al primer uso (evita overhead en startup)

### ¿Por qué Template-based generation y no LLM?
- La base de conocimiento es pequeña (4 documentos)
- Los chunks recuperados ya contienen la respuesta literal
- Template evita alucinaciones, latencia y costos de LLM
- Si la KB creciera, se podría migrar a un LLM local (Ollama) sin cambiar
  la interfaz

### ¿Por qué 2 endpoints en el router (health + query)?
- Health check permite monitoreo independiente de Qdrant
- El pipeline RAG hace retrieve + generate en secuencia limpia

### ¿Por qué min_score default 0.2?
- Los scores de fastembed/all-MiniLM-L6-v2 con Cosine en Qdrant
  típicamente van de 0.2 a 0.5 para textos relacionados
- Umbral muy alto (0.5+) descarta resultados válidos
- Umbral muy bajo (0.0) trae ruido no relevante

### ¿Por qué UUID determinista (`_point_id`)?
- Permite idempotencia: re-indexar el mismo documento no duplica puntos
- Basado en MD5 del texto del chunk → consistente entre ejecuciones

## 9. Queries de Evaluación

Ver `data/eval/test-queries.json` — 10 preguntas que cubren:
- Política de devoluciones (3 queries)
- SLA de entrega (3 queries)
- Cobertura de transportistas (3 queries)
- Visión general de TrackFlow (1 query)

Cada query incluye: source esperada, keywords requeridos, score mínimo,
y categoría.

## 10. Proyectos Relacionados

| Archivo | Propósito |
|---|---|
| `data/pipelines/rag.py` | Pipeline RAG (retrieve + generate + query) |
| `data/process/rag.py` | Indexador de documentos a Qdrant |
| `services/api/routers/knowledge.py` | Router FastAPI |
| `services/api/main.py` | Entry point (include_router) |
| `tests/pipelines/test_rag.py` | Tests (20 tests) |
| `data/eval/test-queries.json` | Queries de evaluación |
| `uis/backoffice/src/app/backoffice/knowledge/` | UI |