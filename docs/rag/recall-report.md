# Reporte de Recall@k — TrackFlow RAG

**Evaluación:** Recall@3 con umbral `min_score=0.2`

## Resultados Globales

| Métrica | Valor |
|---|---|
| Total queries | 11 |
| Hits | 11 |
| **Recall@3** | **100.0%** |
| Objetivo (80%) | ✅ Cumple |
| Umbral `min_score` | 0.2 |

## Resultados por Query

| ID | Pregunta | Fuente Esperada | Hit | Posición | Keywords |
|---|---|:---:|:---:|---:|
| returns-policy | ¿Cuál es la política de devoluciones de TrackFlow? | trackflow-returns-policy.es.md | ✅ | 2 | 1/3 |
| returns-international | ¿Cómo se manejan las devoluciones internacionales? | trackflow-returns-policy.es.md | ✅ | 1 | 1/2 |
| sla-delivery-standard | ¿Cuáles son los SLA de entrega estándar de TrackFlow? | trackflow-sla-delivery.es.md | ✅ | 1 | 0/3 |
| sla-black-friday | ¿Qué pasa con los SLA durante Black Friday o Navidad? | trackflow-sla-delivery.es.md | ✅ | 1 | 3/3 |
| carrier-coverage-us | ¿Qué transportistas usa TrackFlow en Estados Unidos? | trackflow-carrier-coverage.es.md | ✅ | 1 | 1/3 |
| carrier-coverage-spain | ¿Qué transportistas están disponibles en Zaragoza? | trackflow-carrier-coverage.es.md | ✅ | 1 | 3/3 |
| carrier-selection | ¿Quién elige el transportista para cada envío? | trackflow-carrier-coverage.es.md | ✅ | 1 | 3/3 |
| sla-compensation | ¿Cuándo tiene derecho un cliente a compensación por SLA? | trackflow-sla-delivery.es.md | ✅ | 1 | 3/3 |
| returns-costs | ¿Quién asume los costos de devolución? | trackflow-returns-policy.es.md | ✅ | 1 | 1/2 |
| storage-pricing | ¿Cómo se calculan las tarifas de almacenamiento? | trackflow-storage-pricing.es.md | ✅ | 1 | 3/3 |
| storage-discounts | ¿Hay descuentos por alto volumen de almacenamiento? | trackflow-storage-pricing.es.md | ✅ | 1 | 3/3 |

## Detalles de Recuperación

### returns-policy: ¿Cuál es la política de devoluciones de TrackFlow?

- **Fuente esperada:** `trackflow-returns-policy.es.md`
- **Hit:** ✅ Sí
- **Posición:** #2 de 3
- **Keywords encontrados:** 1/3
- **Fuentes recuperadas:**
  1. `trackflow-carrier-coverage.es.md` 
  2. `trackflow-returns-policy.es.md` ← esperada
  3. `trackflow-returns-policy.es.md` ← esperada

### returns-international: ¿Cómo se manejan las devoluciones internacionales?

- **Fuente esperada:** `trackflow-returns-policy.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 1/2
- **Fuentes recuperadas:**
  1. `trackflow-returns-policy.es.md` ← esperada
  2. `trackflow-carrier-coverage.es.md` 
  3. `trackflow-returns-policy.es.md` ← esperada

### sla-delivery-standard: ¿Cuáles son los SLA de entrega estándar de TrackFlow?

- **Fuente esperada:** `trackflow-sla-delivery.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 0/3
- **Fuentes recuperadas:**
  1. `trackflow-sla-delivery.es.md` ← esperada
  2. `trackflow-carrier-coverage.es.md` 
  3. `trackflow-sla-delivery.es.md` ← esperada

### sla-black-friday: ¿Qué pasa con los SLA durante Black Friday o Navidad?

- **Fuente esperada:** `trackflow-sla-delivery.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-sla-delivery.es.md` ← esperada
  2. `trackflow-sla-delivery.es.md` ← esperada
  3. `trackflow-returns-policy.es.md` 

### carrier-coverage-us: ¿Qué transportistas usa TrackFlow en Estados Unidos?

- **Fuente esperada:** `trackflow-carrier-coverage.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 1/3
- **Fuentes recuperadas:**
  1. `trackflow-carrier-coverage.es.md` ← esperada
  2. `trackflow-sla-delivery.es.md` 
  3. `trackflow-sla-delivery.es.md` 

### carrier-coverage-spain: ¿Qué transportistas están disponibles en Zaragoza?

- **Fuente esperada:** `trackflow-carrier-coverage.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-carrier-coverage.es.md` ← esperada
  2. `trackflow-carrier-coverage.es.md` ← esperada
  3. `trackflow-carrier-coverage.es.md` ← esperada

### carrier-selection: ¿Quién elige el transportista para cada envío?

- **Fuente esperada:** `trackflow-carrier-coverage.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-carrier-coverage.es.md` ← esperada
  2. `trackflow-carrier-coverage.es.md` ← esperada
  3. `trackflow-returns-policy.es.md` 

### sla-compensation: ¿Cuándo tiene derecho un cliente a compensación por SLA?

- **Fuente esperada:** `trackflow-sla-delivery.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-sla-delivery.es.md` ← esperada
  2. `trackflow-returns-policy.es.md` 
  3. `trackflow-storage-pricing.es.md` 

### returns-costs: ¿Quién asume los costos de devolución?

- **Fuente esperada:** `trackflow-returns-policy.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 1/2
- **Fuentes recuperadas:**
  1. `trackflow-returns-policy.es.md` ← esperada
  2. `trackflow-returns-policy.es.md` ← esperada
  3. `trackflow-storage-pricing.es.md` 

### storage-pricing: ¿Cómo se calculan las tarifas de almacenamiento?

- **Fuente esperada:** `trackflow-storage-pricing.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-storage-pricing.es.md` ← esperada
  2. `trackflow-storage-pricing.es.md` ← esperada
  3. `trackflow-storage-pricing.es.md` ← esperada

### storage-discounts: ¿Hay descuentos por alto volumen de almacenamiento?

- **Fuente esperada:** `trackflow-storage-pricing.es.md`
- **Hit:** ✅ Sí
- **Posición:** #1 de 3
- **Keywords encontrados:** 3/3
- **Fuentes recuperadas:**
  1. `trackflow-storage-pricing.es.md` ← esperada
  2. `trackflow-storage-pricing.es.md` ← esperada
  3. `trackflow-storage-pricing.es.md` ← esperada
