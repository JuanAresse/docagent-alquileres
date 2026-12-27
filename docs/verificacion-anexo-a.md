# Verificación del Anexo A (DocAgent v1) y artefactos de Ficha 3

> **Actualización 22/12/2026 (code-review Fase B):** se corrigieron los
> hallazgos de Standards y Spec; el detalle y la trazabilidad están en
> [`code-review-fase-b.md`](code-review-fase-b.md). La corrida determinista con
> `ProveedorFalso`/`OcrFalso` y simulador mide el pipeline, las reglas y el arnés;
> la corrida real mide el modelo sobre el split `eval` congelado con `OcrFalso`
> sin ruido. Ambas usan `ConvertidorPdfFalso` para el PDF del contrato; la
> conversión real con LibreOffice se cubre por integración/golden y smoke Docker
> (ADR 0017).
>
> **Actualización 22/12/2026 (P6, tickets 16–22):** el modo durable
> (`DOCAGENT_EJECUCION=durable`) con PostgreSQL 17, worker, arriendo/fencing,
> reintentos con backoff, presupuesto con reservas, OTel opcional, harness de
> durabilidad y compose final quedó implementado en el repo con reporte
> [`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md) y JSON
> [`eval/durabilidad-p6.json`](eval/durabilidad-p6.json). El deploy real sigue
> sin activarse. El video de 3 min fue producido por el agente y aprobado por
> el owner el 27/12/2026 ([`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4)).

## Checklist del Anexo A — DocAgent v1

Ítems tomados de `research/portafolio-ai-engineer.md` (Anexo A, «DocAgent v1»).
El cuarto ítem del Anexo A agrupa video + README + ADRs + licencia; se
desglosa ítem por ítem; el video quedó producido y aprobado el 27/12/2026.

- [x] **Un paquete documental, 40–60 legajos sintéticos, generador incluido.**
  - **Alcance v1:** paquete DNI + recibo de sueldo + contrato de alquiler, más
    la clase `otro` sin extracción; ver
    [`adr/0001-alcance-v1-paquete-documental.md`](adr/0001-alcance-v1-paquete-documental.md),
    `src/docagent/dominio/` (`TipoDocumento`), `src/docagent/extraccion/campos.py`
    y `src/docagent/ingreso/archivos.py`.
    - **Dataset:** `sintetico-v1` con **50 Legajos** (20 `dev` + 30 `eval`),
    122 Documentos en `eval`, Ground truth, inconsistencias inyectadas,
    manifiesto con hashes y cero PII real. Versionado en
    [`data/sintetico/v1/`](../data/sintetico/v1/) y documentado en
    [`data/sintetico/v1/README.md`](../data/sintetico/v1/README.md).
    - **Generador abierto y determinista:** `src/docagent/dataset/`
    (`generar`, `Composicion`, `Semillas`), CLI `docagent dataset generar`
    (`src/docagent/cli.py`), regeneración byte a byte con el mismo
    `hash_manifiesto`
    (`eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6` en
    `docs/eval/*.json`). Evidencia de tests:
    [`tests/test_dataset_generador.py`](../tests/test_dataset_generador.py),
    [`tests/test_dataset_versionado.py`](../tests/test_dataset_versionado.py).

- [x] **Extracción con evidencia + verificación cruzada + HITL + generación + auditoría.**
  - **Extracción con Evidencia:** catálogo tipado de 21 campos
    (`src/docagent/extraccion/campos.py`), normalización canónica, Evidencia
    documento/página/fragmento/bbox opcional, parsers OCR y motores
    `OcrFalso`/`TesseractOcr` (`src/docagent/extraccion/`, `src/docagent/ocr/`).
    Tests:
    [`test_extraccion_campos.py`](../tests/test_extraccion_campos.py),
    [`test_extraccion_cruce.py`](../tests/test_extraccion_cruce.py),
    [`test_extraccion_parsers_ocr.py`](../tests/test_extraccion_parsers_ocr.py),
    [`test_extraccion_pipeline.py`](../tests/test_extraccion_pipeline.py),
    [`test_ocr.py`](../tests/test_ocr.py),
    [`test_ocr_tesseract_integracion.py`](../tests/test_ocr_tesseract_integracion.py).
  - **Verificación cruzada y Confianza derivada:** cruce Proveedor/OCR +
    Evidencia verificable en `src/docagent/extraccion/cruce.py` (ADR 0003) y
    Verificador puro `src/docagent/verificacion/verificador.py` con catálogo
    versionado `reglas@1` (`src/docagent/verificacion/config.py`); tests
    [`test_verificacion_verificador.py`](../tests/test_verificacion_verificador.py),
    [`test_verificacion_config.py`](../tests/test_verificacion_config.py),
    [`test_verificacion_pipeline.py`](../tests/test_verificacion_pipeline.py),
    [`test_verificacion_repositorio.py`](../tests/test_verificacion_repositorio.py).
  - **HITL sin aprobación automática:** Bandeja de excepciones, resolución
    (`asignar_valor`, `aceptar_justificada`), rechazo terminal y aprobación
    humana explícita que crea el Snapshot aprobado inmutable
    (`src/docagent/revision/revisor.py`, `src/docagent/revision/snapshot.py`,
    `src/docagent/revision/repositorio.py`; API/UI en `src/docagent/api/` y
    `src/docagent/templates/`). ADRs
    [`0002`](adr/0002-sin-aprobacion-automatica.md) y
    [`0003`](adr/0003-confianza-por-cruce-llm-ocr.md). Tests:
    [`test_revision_api.py`](../tests/test_revision_api.py),
    [`test_revision_ui.py`](../tests/test_revision_ui.py),
    [`test_aprobacion_api.py`](../tests/test_aprobacion_api.py),
    [`test_aprobacion_ui.py`](../tests/test_aprobacion_ui.py).
  - **Generación desde el Snapshot aprobado:** plantilla versionada
    `contrato_locacion@1` con leyenda «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ
    LEGAL»; DOCX con python-docx y PDF con LibreOffice headless (o
    `ConvertidorPdfFalso` en tests), idempotente y con hashes
    (`src/docagent/contrato/`). ADR
    [`0010`](adr/0010-generacion-solo-desde-snapshot-aprobado.md). Tests:
    [`test_contrato_plantilla.py`](../tests/test_contrato_plantilla.py),
    [`test_contrato_api.py`](../tests/test_contrato_api.py),
    [`test_contrato_ui.py`](../tests/test_contrato_ui.py),
    [`test_contrato_integracion.py`](../tests/test_contrato_integracion.py).
  - **Auditoría append-only:** cadena de hashes SHA-256 por Legajo, ancla en
    la misma transacción, triggers SQLite anti UPDATE/DELETE, verificación de
    integridad y consulta por API (`src/docagent/auditoria/auditoria.py`,
    `src/docagent/db/migraciones_sql/0001_auditoria.sql`, ADR
    [`0008`](adr/0008-auditoria-append-only-cadena-de-hashes.md)). Tests:
    [`test_auditoria.py`](../tests/test_auditoria.py),
    [`test_auditoria_api.py`](../tests/test_auditoria_api.py).
  - **Privacidad:** solo datos sintéticos con leyenda visible, sin PII real,
    redacción de claves/PII en logs y errores; ver
    [`adr/0005-datos-sinteticos-y-redaccion-de-pii.md`](adr/0005-datos-sinteticos-y-redaccion-de-pii.md),
    [`test_logging.py`](../tests/test_logging.py) y
    [`test_proveedor_opencode_api.py`](../tests/test_proveedor_opencode_api.py)
    (redacción de clave y ausencia de contenido en logs/errores/auditoría/uso).

- [x] **Evals: campos, clasificación, consistencia (P/R), straight-through, costo/latencia; análisis de fallas.**
  - **Corrida determinista** (`ProveedorFalso` + `OcrFalso` + `simulador@1`,
    semilla `20261222`) y **corrida real r2** (OpenCode Go `deepseek-v4.1-flash`,
    `OcrFalso` derivado del Ground truth sin perturbaciones, sesión
    `eval-real-20261222-r2`, 2026-12-22) en
    [`evaluacion-docagent.md`](evaluacion-docagent.md), con crudos
    [`docs/eval/determinista.json`](eval/determinista.json) y
    [`docs/eval/real-opencode.json`](eval/real-opencode.json).
    - Métricas presentes: exactitud por campo (micro/macro, por tipo y campo),
    F1 de tokens de texto, accuracy y matriz de confusión de Clasificación (tipo
    y calidad), precisión/recall micro/macro y por regla de detección,
    recall de instancias inyectadas, straight-through, revisión, error de
    procesamiento, fugas, Excepciones por Legajo, contrato generado (exactitud
    DOCX/PDF y marcadores), costo/tokens/latencia p50/p95 y análisis de fallas
    con ejemplos sintéticos.
    - Toda proporción del reporte lleva N e IC 95 % Wilson; las condiciones,
    commit, dataset, hash de manifiesto, semilla/tasas y límites están
    declarados. La corrida real r2 tuvo 0 contratos evaluados porque 28/30
    Legajos requirieron revisión y 2/30 terminaron en `error_procesamiento`
    (`respuesta_invalida` en Extracción: `eval-013`, `eval-018`) (resultado
    negativo reportado, no oculto).
    - **Metodología y ADRs:** [`0017`](adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md)
    (simulador/oráculo/OCR de referencia), [`0011`](adr/0011-reglas-negocio-configurables-defaults-demo.md)
    (reglas/defaults de demo), [`0009`](adr/0009-proveedor-compatible-openai-intercambiable.md)
    (Proveedor real).
    - **Tests:** [`test_evals_metricas.py`](../tests/test_evals_metricas.py),
    [`test_evals_simulador.py`](../tests/test_evals_simulador.py),
    [`test_evals_arnes.py`](../tests/test_evals_arnes.py),
    [`test_evals_reporte.py`](../tests/test_evals_reporte.py),
    [`test_evals_cli.py`](../tests/test_evals_cli.py),
    [`test_evals_real.py`](../tests/test_evals_real.py),
    [`test_proveedor_opencode.py`](../tests/test_proveedor_opencode.py),
    [`test_proveedor_opencode_uso.py`](../tests/test_proveedor_opencode_uso.py).

- [x] **Video de 3 minutos — producido por el agente y aprobado por el owner el 27/12/2026.**
  - **Video y archivos:** [`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4)
    (ES, subtítulos ES incrustados) y [`demo/docagent-demo-3min-en.mp4`](demo/docagent-demo-3min-en.mp4)
    (EN, subtítulos EN incrustados), ambos 2:58,70, 1920×1080, 30 fps, H.264/AAC;
    voz sintética ES + música local. SRT externos:
    [`demo/docagent-demo-3min.srt`](demo/docagent-demo-3min.srt) (ES) y
    [`demo/docagent-demo-3min.en.srt`](demo/docagent-demo-3min.en.srt) (EN);
    póster (placa de cierre):
    [`demo/docagent-demo-3min-poster.png`](demo/docagent-demo-3min-poster.png).
    Guion de referencia: [`guion-video.md`](guion-video.md) (escaleta 0:00–3:00).
  - **Condiciones:** stack local Docker Compose (PostgreSQL 17 + API + worker),
    modo demo `ProveedorFalso` + `OcrFalso` con fixtures del seed, UI real de
    `demo-discrepancia` (discrepancia OCR vs Proveedor, Asignar valor, Aprobar
    Legajo → Snapshot aprobado, Generar contrato → DOCX/PDF real), datos
    sintéticos únicamente y sin claves ni rutas locales expuestas. El primer
    build/pull requiere red; después la demo corre local sin clave.

- [x] **README con resultados.**
  - [`README.md`](../README.md) (español, conciso): qué es y para quién, estado
    v1/Fase B/MIT/CI, aviso de solo datos sintéticos y video aprobado; tabla
    «Qué es / Evidencia / Stack»; resultados medidos arriba de la corrida real
    y de la determinista por separado, con N, IC 95 %, condiciones y límites;
    sección «Cómo se evalúa (y qué no prueba)»; quickstart Docker de 5–10 min
    con PowerShell sin `make`; diagrama Mermaid; decisiones con enlaces a ADRs;
    dataset, límites, próximos pasos y licencia.
  - **Resumen en inglés:** [`README.en.md`](../README.en.md) (250–400
    palabras) enlazado desde el README.
  - **Detalle movido:** [`guia-tecnica.md`](guia-tecnica.md) conserva el
    detalle técnico de tickets 01–15 con enlaces relativos ajustados.
  - **Verificación:** [`tests/test_documentacion.py`](../tests/test_documentacion.py)
    comprueba enlaces relativos existentes, que los números clave del README
    aparezcan en el reporte/JSON crudos y no haya métricas inventadas en las
    tablas de resultados, ADRs sin huecos y estado «aprobado» del video.

- [x] **ADRs de HITL y privacidad (y revisión de ADRs 0001–0018).**
  - HITL/sin aprobación automática: [`adr/0002-sin-aprobacion-automatica.md`](adr/0002-sin-aprobacion-automatica.md),
    [`adr/0003-confianza-por-cruce-llm-ocr.md`](adr/0003-confianza-por-cruce-llm-ocr.md),
    [`adr/0004-pydantic-como-contrato-de-datos.md`](adr/0004-pydantic-como-contrato-de-datos.md),
    [`adr/0010-generacion-solo-desde-snapshot-aprobado.md`](adr/0010-generacion-solo-desde-snapshot-aprobado.md).
  - Privacidad: [`adr/0005-datos-sinteticos-y-redaccion-de-pii.md`](adr/0005-datos-sinteticos-y-redaccion-de-pii.md).
  - Se revisaron y actualizaron textualmente los ADRs 0003 (campo ausente sin
    Confianza), 0004 (reintentos fijos: hasta 2, no configurables), 0007
    (v1 solo acepta `sqlite:///`; PostgreSQL es la extensión P6, ya
    implementada en ADR 0012), 0009
    (`x-opencode-session`, reintentos de JSON agregados, presupuesto
    secuencial) y 0010 (triggers, escritura atómica y compensación); 0011 se
    precisó (formatos admitidos fijos en v1, parámetros y defaults de demo).
    Se agregaron [`0017`](adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md)
    (evaluación) y [`0018`](adr/0018-demo-sin-clave-fixtures-seed-smoke.md)
    (seed/fixtures/smoke). Los ADRs 0012–0016 quedaron implementados en P6
    (tickets 16–22, 22/12/2026) y no se renumeraron; el compose por defecto es
    durable (PostgreSQL 17 + api + worker) y `docker-compose.sqlite.yml`
    conserva la alternativa P3.
  - Evidencia de revisión: ver tabla de ADRs más abajo y
    [`tests/test_documentacion.py`](../tests/test_documentacion.py) (sin huecos
    ni duplicados, enlaces existentes).

- [x] **Licencia MIT.**
  - [`LICENSE`](../LICENSE) (MIT, Copyright 2026 Juan Arese) y
    `pyproject.toml` (`license = "MIT"`, `license-files = ["LICENSE"]`);
    declarada en `README.md`, `README.en.md` y `pyproject.toml`.

**Balance del Anexo A:** 4 de los 4 grupos están verificados; dentro del cuarto
grupo, el video quedó producido por el agente y aprobado por el owner el
27/12/2026. El Anexo A queda cerrado; publicar o difundir el video fuera del
repo requiere OK del owner.

## Criterio de terminado del research (DocAgent)

El research no trae una línea separada «Criterio de terminado» para DocAgent
como en las Fichas 1 y 2; se aplica el estándar de la Ficha 3, la sección 6.2
(README con resultados y límites arriba), el Anexo A y el alcance del ticket 14:

| Criterio | Estado | Evidencia |
|---|---|---|
| README con resultados medidos y límites en la primera pantalla, ES + resumen EN | `[x]` | [`README.md`](../README.md), [`README.en.md`](../README.en.md), [`test_documentacion.py`](../tests/test_documentacion.py) |
| ADRs de las decisiones reales (HITL, privacidad, Pydantic, cross-check, P6) | `[x]` | `docs/adr/0001`–`0018`, tabla siguiente |
| Licencia MIT | `[x]` | [`LICENSE`](../LICENSE) |
| Demo reproducible en 5–10 min sin clave y `make eval` que reproduce el reporte | `[x]` | [`README.md`](../README.md#quickstart) (quickstart), `docs/despliegue.md`, [`guia-tecnica.md`](guia-tecnica.md), [`evaluacion-docagent.md`](evaluacion-docagent.md) |
| Video de 3 min | `[x]` | Producido por el agente y aprobado por el owner el 27/12/2026: [`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4) (ES, 2:58,70, 1080p, subtítulos ES incrustados) y [`demo/docagent-demo-3min-en.mp4`](demo/docagent-demo-3min-en.mp4) (EN, subtítulos EN incrustados), con SRT ES/EN externos y póster; guion de referencia en [`guion-video.md`](guion-video.md) |
| Publicación del repo/demo/post | `[x]` (post publicado; demo/deploy no activados) | **Repo público:** `https://github.com/JuanAresse/docagent-alquileres`, `main` en `7d32c69` (PR #1 mergeado el 22/12/2026 y correcciones posteriores; CI en verde). **Post publicado en LinkedIn el 26/12/2026** (ticket 15: [`post.md`](post.md), [`post.en.md`](post.en.md)); demo pública y deploy no se activaron por decisión del owner |

## Artefactos de la Ficha 3

| Artefacto de Ficha 3 | Estado | Evidencia |
|---|---|---|
| Repo con dataset sintético abierto y generador | `[x]` | [`data/sintetico/v1/README.md`](../data/sintetico/v1/README.md), `src/docagent/dataset/`, tests de generador y versionado |
| Reporte de evals | `[x]` | [`evaluacion-docagent.md`](evaluacion-docagent.md), [`docs/eval/`](eval/determinista.json) (dos corridas) |
| ADRs (HITL, sin auto-aprobación, Pydantic, redacción PII, cross-check OCR) | `[x]` | `docs/adr/0001`–`0018` (0002, 0003, 0004, 0005, 0010, 0011, 0012–0016 P6, 0017–0018 P3) |
| Diagrama de arquitectura | `[x]` | Mermaid en [`README.md`](../README.md) y [`despliegue.md`](despliegue.md) |
| Post/write-up «De OCR + formularios a un pipeline agéntico…» | `[x]` | **Post publicado en LinkedIn el 26/12/2026**; [`post.md`](post.md) (800–1.500 palabras) y [`post.en.md`](post.en.md) (150–200 palabras, resumen EN) quedan como referencias en el repo, con `## Notas de publicación`, títulos alternativos, canales y enlaces internos (ticket 15) |
| Sin datos de clientes ni PII real | `[x]` | ADR 0005, dataset sintético, aviso visible en UI y README |

## Revisión de ADRs 0001–0018 contra la implementación final

| ADR | Estado | Verificación contra código/tests/reportes |
|---|---|---|
| [`0001`](adr/0001-alcance-v1-paquete-documental.md) alcance v1 | Verificado | `TipoDocumento` (4 tipos), `campos.py` (21 campos en 3 tipos), `C01`–`C03`; sin extracción de `otro`. |
| [`0002`](adr/0002-sin-aprobacion-automatica.md) sin aprobación automática | Verificado | `Revisor.aprobar_legajo` única transición a `aprobado`; `R01`/`R10`/`R11` sin waiver; tests API/UI de 409 y snapshot. |
| [`0003`](adr/0003-confianza-por-cruce-llm-ocr.md) Confianza por cruce | Verificado y actualizado | `evaluar_campo`/`verificar_evidencia`: alta/media/baja y `campo_ausente` sin Confianza; se corrigió el texto de «campo ausente». |
| [`0004`](adr/0004-pydantic-como-contrato-de-datos.md) Pydantic | Verificado y actualizado | Modelos `frozen`/`extra=forbid`; se precisó que los reintentos de JSON son hasta 2 (tope fijo, no configurable). |
| [`0005`](adr/0005-datos-sinteticos-y-redaccion-de-pii.md) privacidad | Verificado | Dataset sintético, leyendas, redacción de clave y ausencia de contenido en logs/auditoría/uso; `test_logging` y `test_proveedor_opencode_api`. |
| [`0006`](adr/0006-estado-persistido-por-paso-idempotencia.md) Pasos/idempotencia | Verificado y actualizado | Tabla `pasos` (5 pasos), claves `(legajo, paso, hash, versión)`, reanudación, caché por Documento en Clasificación y Extracción (migración `0009_cache_clasificacion.sql`; uso persistido Documento a Documento, sin perder lo pagado ante fallo), `trace_id` reservado en uso/auditoría y luego poblado en P6; P6 implementado en tickets 16–22 sobre estas claves (ADR 0013). |
| [`0007`](adr/0007-persistencia-sqlite-demo-portable-postgres.md) SQLite portable | Verificado y actualizado | `parsear_url_sqlite` solo acepta `sqlite:///`; SQL portable y triggers SQLite. En P6 se agregó `BaseDatosPostgreSQL` y las migraciones PostgreSQL 0001–0017 (ADR 0012): `DOCAGENT_EJECUCION=durable` usa PostgreSQL y el compose por defecto es durable; `docker-compose.sqlite.yml` conserva el modo en proceso. |
| [`0008`](adr/0008-auditoria-append-only-cadena-de-hashes.md) auditoría | Verificado | Triggers anti UPDATE/DELETE en `eventos_auditoria`, ancla y `verificar_integridad`; tests de alteración/borrado y endpoint de integridad. |
| [`0009`](adr/0009-proveedor-compatible-openai-intercambiable.md) Proveedor | Verificado y actualizado | `ProveedorOpenCodeGo` y `ProveedorFalso`; se agregaron `x-opencode-session`, reintentos de JSON (2) agregados a un `UsoProveedor`, sin reintento de transitorios y presupuesto secuencial/`usage.opencode`; recorte v1 documentado (PDF rasterizado a imágenes, sin PDF nativo ni texto OCR auxiliar para modelos solo-texto), `https` obligatorio salvo loopback y alcance del acumulador de corrida por proceso en modo servidor (el arnés crea un Proveedor por corrida). |
| [`0010`](adr/0010-generacion-solo-desde-snapshot-aprobado.md) generación | Verificado y actualizado | Solo desde `Snapshot`; triggers en `snapshots_aprobados` y `contratos_generados`; `os.replace`+compensación; plantilla `contrato_locacion@1`; PDF LibreOffice en Docker / falso en tests. |
| [`0011`](adr/0011-reglas-negocio-configurables-defaults-demo.md) reglas/defaults | Verificado y actualizado | `ConfigReglas`/`Settings`: factor 3, antigüedad 60, tolerancia 0.05, tamaño 20 MB, presupuestos 3.00/0.25; se precisó que los formatos PDF/PNG/JPG no son configurables en v1. |
| [`0012`](adr/0012-cola-durable-postgres-sin-broker.md)–[`0016`](adr/0016-otel-contexto-persistido-por-intento.md) P6 | Implementado en P6 (tickets 16–22) | Modo `DOCAGENT_EJECUCION=durable` con PostgreSQL 17, worker (`docagent worker`), arriendo/época/heartbeat/fencing, checkpoints = Pasos P3, reintentos Full Jitter, generación como tarea durable, ledger de presupuesto con reservas, OTel W3C/GenAI v0.1.0 y compose final durable; `docker-compose.sqlite.yml` conserva el modo en proceso P3. Evidencia: `src/docagent/durable/`, `observabilidad.py`, `harness/`, tests PG/harness/OTel y [`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md). |
| [`0017`](adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md) evaluación | Nuevo y actualizado | Documenta simulador `simulador@1`, oráculo sobre Ground truth y `OcrFalso` sin ruido en la corrida real; se agregaron decisión explícita de medias macro con N y sin IC, latencia por llamada vs. total por legajo (suma) leída de `uso_proveedor`, y uso de `ConvertidorPdfFalso` en ambas corridas (LibreOffice real por integración/golden y smoke Docker); implementado en `src/docagent/evals/` y los dos JSON versionados. |
| [`0018`](adr/0018-demo-sin-clave-fixtures-seed-smoke.md) demo/seed | Nuevo | Documenta fixtures derivados del Ground truth, alteración +2 % de `dev-002`/`dev-003`, 4 Legajos semilla, recarga y smoke; implementado en `docagent.seed`/`smoke` y `docs/despliegue.md`. |

## Decisiones pendientes del owner

- [x] **Video de 3 minutos:** producido por el agente y aprobado por el owner
  el 27/12/2026 ([`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4);
  guion en [`guion-video.md`](guion-video.md)); Anexo A y README actualizados.
  Publicarlo o difundirlo fuera del repo requiere OK del owner.
- [x] **Publicación del post (ticket 15):** el owner publicó el post en
  LinkedIn el 26/12/2026; [`post.md`](post.md) y [`post.en.md`](post.en.md)
  quedan como versión de referencia en el repo. El repo
  `JuanAresse/docagent-alquileres` es público, con `/code-review` aprobado y CI
  en verde. **CI:** el workflow [`../.github/workflows/ci.yml`](../.github/workflows/ci.yml)
  corre ruff, mypy y pytest con PostgreSQL 17 real (suite P3 SQLite + P6 PG) y
  un job `harness-p6` en Linux con artefactos; valida `docker compose config`.
  El deploy/demo pública no se activó (decisión del owner).
- [ ] **Valores de reglas para un cliente real:** factor de ingreso, antigüedad
  máxima del recibo, tolerancia, tamaño máximo y presupuestos actuales son
  defaults de demo (ADR 0011); el owner debe definirlos antes de cualquier uso
  real.
- [ ] **`OPENCODE_API_KEY` y activación/deploy real:** la clave ya está
  disponible para la corrida real, pero el deploy, servidor, dominio/TLS,
  secretos y restricciones de acceso son pasos humanos no ejecutados (runbook
  [`despliegue.md`](despliegue.md)). La corrida real r2 consumió **USD 0.07246586**
  (`list_cost`), la corrida real r1 **USD 0.14770694** (historial en
  `b7c7e27:docs/eval/real-opencode.json`) y el smoke del ticket 10
  **USD 0.0005334**: total **USD 0.2207062** (≈ USD 0.2207) ≤ tope de
  **USD 2.00**; no hubo otras compras ni claves pagas. Antes de activar el
  Proveedor real en un entorno servido se requiere decisión del owner y
  monitoreo de presupuesto.
- [ ] **Deploy/activación en modo durable:** P6 y el compose final con
  PostgreSQL 17 + api + worker están implementados e integrados (tickets 16–22,
  ADRs 0012–0016); el compose por defecto es durable y SQLite queda como
  alternativa. Queda pendiente de decisión del owner el deploy real, las
  credenciales productivas, los backups PostgreSQL + volumen, la activación del
  Proveedor real y si se habilita el colector OTel; nada de eso se contrató ni
  ejecutó.
- [ ] **Datos reales / piloto fuera de alcance v1:** no se cargan documentos
  reales ni hay anonimización; un piloto exige decisión explícita del owner,
  análisis de privacidad, autenticación/roles, retención y presupuesto.
- [ ] **Autenticación y exposición:** la demo es de un único Operador sin
  autenticación real; publicar una instancia accesible requiere definir
  autenticación/restricciones (ver checklist de activación en
  [`despliegue.md`](despliegue.md)).
- [x] **Video (post y repo cerrados):** el post se publicó en LinkedIn el
  26/12/2026, el repo es público y el video de 3 min fue producido por el
  agente y aprobado por el owner el 27/12/2026.
