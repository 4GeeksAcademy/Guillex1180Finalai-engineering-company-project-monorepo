# Pipeline de Desempeño de Negocio - TrackFlow

## 1. Current State

### Estado actual

TrackFlow no dispone de un consolidado automático para analizar el desempeño semanal por almacén y cliente. Ana y Miguel todavía elaboran manualmente, cada domingo por la noche, la carga entrante, capacidad de salida, quiebres de stock y precisión de inventario.

La telemetría está disponible en `telemetry_events`, pero los eventos crudos no muestran directamente al CEO ni a Operaciones un resumen operacional listo para decidir.

### Brecha de negocio

- Thomas, CEO, no dispone de un reporte ejecutivo al iniciar la semana.
- Ana no puede comparar consistentemente `los_angeles` y `zaragoza` por cliente.
- Miguel no tiene una alerta semanal consolidada sobre quiebres de stock y discrepancias.
- El proceso manual consume tiempo y puede producir cálculos inconsistentes.
- No existe una fuente única de verdad para el estado, duración, registros procesados y errores de una corrida.

### Estado objetivo

Ejecutar automáticamente un pipeline semanal que agregue únicamente los eventos de negocio válidos, escriba un snapshot en `reporting.weekly_warehouse_client_performance` y lo exponga mediante FastAPI. El reporte debe estar disponible en la mañana del lunes.

Frecuencia prevista: una vez por semana, el lunes a las 02:00 UTC, para cerrar la semana ISO anterior. También debe existir ejecución manual.

## 2. Entregable y audiencia

El entregable es el **Reporte Semanal de Desempeño por Almacén y Cliente**.

- Audiencia: Thomas (CEO) y Ana (Head of Warehouse Operations).
- Grano: una fila por `(warehouse, client_id, week_start)`.
- Calendario: semana ISO cuyo `week_start` es el lunes en UTC.
- Alcance: volumen operativo y precisión de inventario, sin ingresos ni costos.

## 3. KPIs semanales

| KPI                        | Definición                                      | Evento fuente                    | Agregación                                                                |
| -------------------------- | ----------------------------------------------- | -------------------------------- | ------------------------------------------------------------------------- |
| `inbound_units_count`      | Unidades recibidas por el cliente en el almacén | `inbound_order_created`          | Suma de `quantity`                                                        |
| `outbound_orders_count`    | Pedidos preparados y despachados                | `outbound_order_created`         | Conteo de eventos                                                         |
| `stockout_events_count`    | Veces que el SKU cayó por debajo del mínimo     | `stock_threshold_triggered`      | Conteo de eventos                                                         |
| `discrepancy_events_count` | Discrepancias detectadas                        | `inventory_discrepancy_detected` | Conteo de eventos                                                         |
| `discrepancy_rate`         | Proporción de pedidos asociados a discrepancias | Ambos conjuntos                  | `discrepancy_events_count / outbound_orders_count`; `0` si no hay pedidos |

Solo se procesan los cuatro tipos de evento anteriores. No se procesan eventos técnicos ni telemetría ajena a estos KPIs.

## 4. Modelo de datos

### Tabla fuente: `telemetry_events`

Campos usados:

- `id`: identificador único del evento.
- `timestamp`: instante UTC del evento.
- `event_type`: clasifica el evento de negocio.
- `tags`: contiene `warehouse`, `client_id` o identificadores compatibles según el contrato de telemetría.

El pipeline realiza lectura solo. Nunca modifica `telemetry_events`.

### Tabla destino

```sql
CREATE TABLE reporting.weekly_warehouse_client_performance (
  id UUID PRIMARY KEY,
  warehouse TEXT NOT NULL,
  client_id TEXT NOT NULL,
  week_start DATE NOT NULL,
  inbound_units_count INTEGER NOT NULL DEFAULT 0,
  outbound_orders_count INTEGER NOT NULL DEFAULT 0,
  stockout_events_count INTEGER NOT NULL DEFAULT 0,
  discrepancy_events_count INTEGER NOT NULL DEFAULT 0,
  discrepancy_rate NUMERIC NOT NULL DEFAULT 0,
  computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (warehouse, client_id, week_start)
);
```

`UNIQUE (warehouse, client_id, week_start)` es el ancla de idempotencia.

### Registro de ejecuciones: `pipeline_run_log`

| Campo               | Tipo SQL                             | Obligatorio   | Justificación                                                    |
| ------------------- | ------------------------------------ | ------------- | ---------------------------------------------------------------- |
| `id`                | `UUID` o `TEXT` según el adaptador   | Sí            | Identificador único de la corrida.                               |
| `pipeline_name`     | `TEXT NOT NULL`                      | Sí            | Permite distinguir y filtrar pipelines.                          |
| `start_time`        | `TIMESTAMPTZ NOT NULL`               | Sí            | Hora de inicio real en UTC; permite duración y ordenamiento.     |
| `end_time`          | `TIMESTAMPTZ NULL`                   | Al finalizar  | Hora de finalización; queda nula si hay interrupción inesperada. |
| `records_processed` | `INTEGER NOT NULL DEFAULT 0`         | Sí            | Número de filas agregadas o actualizadas.                        |
| `status`            | `TEXT NOT NULL`                      | Sí            | Estado: `running`, `success`, `failed` o `error`.                |
| `error_message`     | `TEXT NULL`                          | Solo en fallo | Diagnóstico seguro sin exponer trazas completas al cliente.      |
| `details`           | `TEXT/JSON NULL`                     | No            | Rango solicitado, semanas procesadas o identificador externo.    |
| `created_at`        | `TIMESTAMPTZ NOT NULL DEFAULT NOW()` | Sí            | Momento de creación independiente de `start_time`.               |

Los cinco campos mínimos exigidos son `start_time`, `end_time`, `records_processed`, `status` y `error_message`.

## 5. Arquitectura Prefect

La implementación canónica vive en `data/pipelines/pipeline.py` y usa Prefect 3. `services/reporting/pipeline_v2.py` se conserva únicamente como fachada de compatibilidad; no contiene ETL. Celery ejecuta el flow canónico desde el worker para que el endpoint no bloquee FastAPI.

```text
Trigger cron o POST manual
        |
        v
run_pipeline_flow(start_date, end_date)
        |
        +--> subflow_extract
        |      +--> load_client_map
        |      +--> extract_business_events
        |
        +--> subflow_transform
        |      +--> transform_aggregate_kpis
        |
        +--> subflow_load
               +--> load_upsert_results
               +--> log_pipeline_run
        |
        +--> subflow_notify (opcional)
               +--> notify_pipeline_complete
```

### Tasks y responsabilidades

- `load_client_map`: resuelve nombres o identificadores a `client_id`.
- `extract_business_events`: ejecuta SQL filtrado por los cuatro `event_type` y el intervalo UTC.
- `transform_aggregate_kpis`: normaliza JSON, convierte timestamps a UTC, calcula semana ISO y agrega KPIs.
- `load_upsert_results`: aplica el UPSERT idempotente.
- `log_pipeline_run`: registra inicio, fin, estado, conteo y errores.
- `notify_pipeline_complete`: notifica sin convertir un fallo secundario en fallo del ETL.

`extract_business_events` usa tres reintentos con espera de diez segundos. Se eligieron tres reintentos para manejar fallos transitorios sin una espera indefinida.

`transform_aggregate_kpis` usa caché durante una hora. La clave combina `start_date`, `end_date` y el contenido del mapa de clientes.

El subflow opcional se invoca como `subflow_notify(result, return_state=True)`, API de Prefect 3 que devuelve un `State`. Si la notificación falla, el flow registra el fallo no crítico y conserva el resultado del ETL.

## 6. Flujo por etapas

### Extract

- Calcular el intervalo UTC.
- Validar `start_date < end_date`.
- Consultar solo los cuatro tipos de evento en el rango.
- Resolver clientes desde el catálogo disponible.
- No leer ni modificar `services/telemetry/analysis.py`.

### Transform

- Convertir `timestamp` a `datetime` UTC antes de agrupar.
- Extraer `warehouse` y `client_id` desde `tags`.
- Calcular `week_start` como el lunes de la semana ISO.
- Resolver dimensiones desconocidas o descartarlas de forma auditable.
- Calcular suma de entrada, conteos de salida y quiebres, conteo de discrepancias y tasa.

### Load

- Ejecutar una transacción.
- Para cada combinación `(warehouse, client_id, week_start)`, aplicar UPSERT:
  - `INSERT` si no existe.
  - `UPDATE` si ya existe, reemplazando los valores calculados y `computed_at`.
- No acumular contadores sobre resultados anteriores.

### Notify

- Registrar estado `success` o `failed`.
- Registrar notificaciones opcionales sin revertir el ETL.
- Exponer el estado mediante el endpoint latest.

## 7. Idempotencia

La idempotencia depende de:

1. `UNIQUE (warehouse, client_id, week_start)`.
2. UPSERT que reemplaza valores en lugar de sumar ejecuciones pasadas.

Ejecutar el mismo rango dos veces debe producir el mismo número de filas y los mismos valores que una sola ejecución.

## 8. Diagrama de decisión

```mermaid
flowchart TD
  A[Trigger cron o POST manual] --> B[Crear pipeline_run_log running]
  B --> C{Intervalo valido?}
  C -->|No| F[Registrar failed]
  C -->|Si| D[Extract: SQL filtrado UTC]
  D --> E{Extract fallo?}
  E -->|Si despues de retries| F
  E -->|No| G[Transform: Pandas + semana ISO]
  G --> H{Transform fallo?}
  H -->|Si| F
  H -->|No| I[Load: UPSERT por clave unica]
  I --> J{Load fallo?}
  J -->|Si| F
  J -->|No| K[Registrar success]
  K --> L[Notify opcional]
  F --> M[error_message + end_time]
  L --> N[Endpoint latest expone estado]
  M --> N
```

## 9. Endpoints en `services/reporting/`

### Consultar KPIs

`GET /reporting/weekly-warehouse-client-performance`

Query parameters:

- `week_start` opcional; si se omite, usa la semana disponible más reciente.
- `warehouse` opcional.
- `client_id` opcional.

Respuesta:

```json
{
  "week_start": "2026-07-13",
  "entries": [
    {
      "warehouse": "los_angeles",
      "client_id": "fashion-co",
      "inbound_units_count": 4200,
      "outbound_orders_count": 980,
      "stockout_events_count": 3,
      "discrepancy_events_count": 2,
      "discrepancy_rate": 0.002
    }
  ]
}
```

### Consultar la última corrida

`GET /reporting/pipeline-runs/latest`

Devuelve:

- `id`
- `pipeline_name`
- `start_time`
- `end_time`
- `records_processed`
- `run_status`
- `error_message`

### Disparar una corrida manual

`POST /reporting/pipeline-runs`

Acepta opcionalmente `start_date` y `end_date` en formato ISO 8601. Devuelve `202 Accepted` y un `task_id` de Celery que puede consultarse mediante `GET /tasks/{task_id}`.

## 10. Ejecución

Implementación activa:

```bash
python data/pipelines/pipeline.py
python data/pipelines/pipeline.py --start-date 2026-07-13 --end-date 2026-07-20
```

El endpoint `POST /reporting/pipeline-runs` encola una tarea Celery. `services/celery_app.py` importa `run_pipeline_flow` desde `data.pipelines.pipeline` dentro del worker. Así se mantiene la ejecución asíncrona sin invertir la dependencia ni duplicar lógica ETL en los routers.

`services/reporting/pipeline_v2.py` solo reexporta el módulo canónico para callers históricos; todo código nuevo debe importar desde `data.pipelines.pipeline`.

## 11. Resiliencia y observabilidad

- Reintentos ante fallos transitorios de base de datos.
- Caché de transformación por rango y mapa de clientes.
- Notificación opcional que no puede revertir el ETL.
- Registro de inicio antes del procesamiento.
- Registro de `failed` y `end_time` ante excepciones.
- Logs con timestamp, nombre del pipeline y estado.
- Caché HTTP con TTL para consultas de KPIs y estado de corrida.

## 12. Criterios de aceptación

- Incluye extract, transform, load y notify.
- Procesa solo los cuatro tipos de evento obligatorios.
- Calcula los cuatro KPIs principales por almacén, cliente y semana ISO.
- Incluye `discrepancy_events_count` como apoyo de `discrepancy_rate`.
- Escribe solo en `reporting.weekly_warehouse_client_performance`.
- UPSERT por clave única evita duplicados.
- Registra los cinco campos mínimos de metadata.
- Expone consulta KPIs, última corrida y disparador manual.
- Puede ejecutarse desde la línea de comandos.
- La notificación no puede bloquear ni revertir el ETL.
- `telemetry_events` y `services/telemetry/analysis.py` quedan fuera del alcance de cambios.
