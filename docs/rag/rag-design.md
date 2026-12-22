# Diseño del Sistema RAG — TrackFlow Knowledge Base

## 1. Resumen

El sistema RAG (Retrieval-Augmented Generation) permite a account managers
y al equipo de Business Development (8 personas) de TrackFlow consultar la
base de conocimiento corporativa en lenguaje natural.

Combina **recuperación semántica** vía Qdrant con **generación de respuestas**
usando un LLM (OpenAI-compatible) que responde con la **voz comercial de
TrackFlow** definida en el BRIEFING. Si no hay LLM disponible, usa un template
con la misma voz comercial.

Documentos fuente (4, del BRIEFING):
- `trackflow-sla-delivery.es.md` — SLA de Entrega
- `trackflow-returns-policy.es.md` — Política de Devoluciones
- `trackflow-carrier-coverage.es.md` — Cobertura de Transportistas
- `trackflow-storage-pricing.es.md` — Tarifas de Almacenamiento

## 2. Arquitectura

```
Usuario (Account Manager / BD)
  │
  ▼
  POST /knowledge/query
  │                     ┌──────────────────────┐
  ├─► knowledge.py ────►  Router (FastAPI)     │
  │                     └────────┬─────────────┘
  │                              │
  │                    retrieve(query, k, min_score)
  │                              │
  │                     ┌────────▼──────────────┐
  │                     │  Embedding model       │
  │                     │  (fastembed            │
  │                     │   all-MiniLM-L6-v2)    │
  │                     └────────┬──────────────┘
  │                              │ vector (384d)
  │                     ┌────────▼──────────────┐
  │                     │  Qdrant                │
  │                     │  (vector DB)           │
  │                     │  Cosine Similarity     │
  │                     └────────┬──────────────┘
  │                              │ ScoredPoint[]
  │                     ┌────────▼──────────────┐
  │                     │  generate_answer()     │
  │                     │  ┌───────────────────┐ │
  │                     │  │ LLM (OpenAI API)  │ │
  │                     │  │ + fallback        │ │
  │                     │  │ template (voz TF) │ │
  │                     │  └───────────────────┘ │
  │                     └────────┬──────────────┘
  │                              │ Markdown string
  └─────► JSON { answer, sources }
```

### Componentes

| Componente | Tecnología | Rol |
|---|---|---|
| **API** | FastAPI (Python 3.12) | Endpoint REST `/knowledge/query` |
| **Vector DB** | Qdrant (localhost:6333) | Almacenamiento y búsqueda semántica |
| **Embeddings** | fastembed (all-MiniLM-L6-v2) | Texto → vector de 384 dimensiones |
| **LLM** | OpenAI-compatible API | Generación de respuestas con voz TrackFlow |
| **Indexador** | `data/process/rag.py` | Procesa documentos Markdown → chunks → Qdrant |
| **Pipeline** | `data/pipelines/rag.py` | Orquestación retrieve + generate_answer |
| **UI** | Next.js (`uis/backoffice/`) | Interfaz de consulta |

## 3. Pipeline de Indexación

```
data/company-knowledge-base/*.md  (solo 4 docs del BRIEFING)
  │
  ▼
_parse_chunks()
  │  Divide por párrafos (\n\n)
  │  Fusiona párrafos cortos (< 80 chars) con el siguiente
  │  Omite el título principal (#)
  ▼
embed() (fastembed → vector 384d)
  │
  ▼
_point_id() (UUID determinista vía UUID5)
  │
  ▼
Qdrant.upsert() → colección "trackflow_knowledge"
```

### Chunking (párrafos)

- **Separador**: Doble salto de línea (`\n\n`) — párrafos naturales
- **Umbral mínimo**: `MIN_CHUNK_LENGTH = 80` caracteres
  - Párrafos < 80 chars se fusionan con el siguiente
- **Título `#`**: Se omite (no se indexa como chunk separado)
- **Cobertura actual**: **18 chunks**
  - `trackflow-sla-delivery.es.md` → 4 chunks
  - `trackflow-returns-policy.es.md` → 6 chunks
  - `trackflow-carrier-coverage.es.md` → 4 chunks
  - `trackflow-storage-pricing.es.md` → 4 chunks

### Payload por chunk

| Campo | Valor | Ejemplo |
|---|---|---|
| `text` | Contenido del chunk | `"TrackFlow gestiona la última milla..."` |
| `source` | Nombre del archivo | `"trackflow-sla-delivery.es.md"` |
| `source_document` | Alias del documento | `"trackflow-sla-delivery"` |
| `section` | Título del documento (sin `#`) | `"SLA de Entrega"` |
| `company` | `"trackflow"` | `"trackflow"` |
| `language` | `"es"` | `"es"` |
| `chunk_index` | Índice del chunk (0-based) | `0` |

### Embeddings

- **Modelo**: `all-MiniLM-L6-v2` (vía fastembed)
- **Dimensiones**: 384
- **Similitud**: Coseno (Cosine)
- **Carga**: Lazy singleton via `_get_embedding_model()`

### Documentos excluidos

El indexador **solo procesa los 4 documentos del BRIEFING** definidos en
`SOURCE_DOCUMENTS`. El archivo `trackflow-company-overview.es.md` (visión
general de la compañía) se excluye explícitamente, ya que no forma parte
del alcance del BRIEFING.

## 4. Pipeline de Consulta (RAG)

### retrieve(query, k=5, min_score=0.2)

1. Genera embedding de la query via `_get_embedding_model().embed(query)`
2. Llama a `QdrantClient.query_points()` en la colección `trackflow_knowledge`
3. Filtra por `score_threshold` y limita a los top-k resultados
4. Retorna lista de dicts: `[{text, source, score}, ...]`

### generate_answer(question, context_chunks)

**Estrategia**: LLM-first con fallback a template.

1. **Si hay LLM configurado** (`GENERATION_API_KEY` o `OPENAI_API_KEY`):
   - Construye `system_prompt` con la **voz comercial de TrackFlow**:
     - 8 reglas de negocio (sin SLA en alta demanda, devoluciones internacionales
       manuales, descuentos requieren aprobación de Miguel Torres, etc.)
     - Tono: directo, orientado a ventas, transparente
   - Envía `question` + `context` al LLM via API OpenAI-compatible
   - Retorna respuesta generada

2. **Fallback** (sin LLM):
   - Formatea chunks como citas numeradas con fuente y score
   - Construye respuesta en Markdown con voz TrackFlow

**Configuración del LLM** (variables de entorno):

| Variable | Default | Propósito |
|---|---|---|
| `GENERATION_API_URL` | `http://localhost:1234/v1` | URL del endpoint OpenAI-compatible |
| `GENERATION_API_KEY` | — | API key (sin key = fallback) |
| `GENERATION_MODEL` | `"gpt-4o-mini"` | Modelo a usar |
| `OPENAI_BASE_URL` | — | Alternativa (compatibilidad) |
| `OPENAI_API_KEY` | — | Alternativa (compatibilidad) |
| `OPENAI_MODEL` | — | Alternativa (compatibilidad) |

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
  "answer": "# Respuesta en Markdown...",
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
| Puntos actuales | **18** (18 chunks de 4 documentos) |

## 7. Evaluación: Recall@k

### Resultados (min_score=0.20)

| K | Recall | Objetivo | Estado |
|---|---|---|---|
| 3 | **100%** (11/11) | ≥ 80% | ✅ CUMPLE |
| 5 | 100% | ≥ 80% | ✅ CUMPLE |

Cobertura por documento:
- `trackflow-sla-delivery.es.md` — 3 queries, 100% hit
- `trackflow-returns-policy.es.md` — 3 queries, 100% hit
- `trackflow-carrier-coverage.es.md` — 3 queries, 100% hit
- `trackflow-storage-pricing.es.md` — 2 queries, 100% hit

### Queries de Evaluación

Ver `data/eval/test-queries.json` — **11 preguntas** que cubren:
- SLA de entrega (3 queries: estándar, Black Friday, compensación)
- Política de devoluciones (3 queries: general, internacional, costos)
- Cobertura de transportistas (3 queries: EE. UU., España, selección)
- Tarifas de almacenamiento (2 queries: cálculo, descuentos)

## 8. Tests

- **23 tests** (17 unitarios con mock + 6 de integración contra Qdrant real)
- Unitarios:
  - `TestParseChunks` (5): texto vacío, párrafo único, múltiples, fusión, título
  - `TestPointId` (3): determinista, diferentes textos, UUID válido
  - `TestRetrieveMocked` (4): éxito, sin resultados, error, filtro min_score
  - `TestGenerateAnswer` (3): sin contexto, template fallback, con LLM
  - `TestQueryMocked` (2): sin resultados, con resultados
- Integración:
  - `test_get_chunk_count`: verifica 18 chunks
  - `test_retrieve_returns_policy`: consulta real contra Qdrant
  - `test_retrieve_carrier_coverage`: consulta real contra Qdrant
  - `test_retrieve_min_score_filters`: verifica filtro por score
  - `test_query_end_to_end`: pipeline completo (retrieve + generate)
  - `test_embed`: embedding real con fastembed
- Ejecución: `python -m pytest tests/pipelines/test_rag.py -v`

## 9. Decisiones Técnicas

### ¿Por qué fastembed y no OpenAI Embeddings API?
- Sin dependencia externa ni costo por API call
- all-MiniLM-L6-v2: 384 dimensiones, rápido en CPU, calidad aceptable
- Se carga lazy al primer uso (evita overhead en startup)

### ¿Por qué LLM + fallback template?
- **LLM**: Proporciona respuestas naturales con la voz comercial de TrackFlow,
  manteniendo las reglas de negocio del BRIEFING
- **Fallback template**: Garantiza funcionamiento incluso sin API key
- La decisión de qué usar se toma en runtime según configuración

### ¿Por qué chunking por párrafos y no por secciones `##`?
- Los documentos del BRIEFING tienen estructura plana (solo título `#`),
  sin subsecciones `##`
- El párrafo (`\n\n`) es la unidad semántica natural en estos documentos
- Cada párrafo equivale a una regla de negocio o política completa

### ¿Por qué excluir company-overview?
- El BRIEFING especifica solo 4 áreas de conocimiento (SLA, devoluciones,
  transportistas, almacenamiento)
- company-overview es contexto general, no operable para consultas comerciales

### ¿Por qué min_score default 0.2?
- Los scores de fastembed/all-MiniLM-L6-v2 con Cosine en Qdrant
  típicamente van de 0.2 a 0.5 para textos relacionados
- Umbral muy alto (0.5+) descarta resultados válidos
- Umbral muy bajo (0.0) trae ruido no relevante
- Validado: Recall@3=100% con min_score=0.20

### ¿Por qué UUID determinista (`_point_id`)?
- Permite idempotencia: re-indexar el mismo documento no duplica puntos
- Basado en UUID5 del texto del chunk → consistente entre ejecuciones

### ¿Por qué OpenAI-compatible y no vendor específico?
- Permite usar cualquier proveedor (OpenAI, Azure, Ollama, LocalAI, etc.)
- Configurable via variables de entorno sin cambiar código
- La URL por defecto apunta a servidor local (LM Studio / Ollama)

## 10. Voz Comercial de TrackFlow (System Prompt)

El `_build_system_prompt()` en `data/pipelines/rag.py` define 8 reglas
de negocio que el LLM debe seguir:

1. **Voz directa y orientada a ventas** — responder como ejecutivo comercial
2. **Transparencia** — comunicar SLA y limitaciones claramente
3. **Black Friday/Navidad** — sin SLA garantizado, tiempos pueden
   extenderse hasta 40% adicional
4. **Devoluciones internacionales** — proceso manual, no estándar
5. **Descuentos en almacenamiento** — requieren aprobación de Miguel Torres
6. **Compensaciones** — aplican solo tras 2 meses consecutivos bajo 90%
7. **Cobertura** — logística en EE. UU. y España, no otros países
8. **Selección de transportista** — TrackFlow elige según ruta y servicio