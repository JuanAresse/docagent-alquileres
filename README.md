# DocAgent — ingreso documental agéntico para alquileres

Pipeline con estado que convierte una carpeta de documentos sintéticos de un postulante (DNI,
recibo de sueldo y contrato de alquiler) en un **Legajo** verificado y un **Contrato generado**
listo para revisión humana: extracción con evidencia, cruce OCR, verificación determinística,
bandeja de excepciones HITL, aprobación humana, snapshot inmutable, generación DOCX/PDF y
auditoría append-only. Para equipos inmobiliarios, gestorías y quienes construyen y evalúan
sistemas documentales con IA.

**Estado:** v1 — Fase B (tickets 01–15 implementados; P6 pendiente) · **Licencia:** MIT ·
**CI:**
[![CI](https://github.com/JuanAresse/docagent-alquileres/actions/workflows/ci.yml/badge.svg)](https://github.com/JuanAresse/docagent-alquileres/actions/workflows/ci.yml)

**Demo y quickstart:** [Demo y quickstart (5–10 min)](#quickstart) · [Resultados
medidos](#resultados) · [Reporte de evaluación](docs/evaluacion-docagent.md) · [Guía
técnica](docs/guia-tecnica.md) · [ADRs](docs/adr/) · [English summary](README.en.md) ·
[Guion del video](docs/guion-video.md)

> **Solo datos sintéticos.** Todo el dataset, los legajos, nombres, DNI, CUIL, montos y
contratos son ficticios; no hay PII real. La demo no tiene autenticación real ni debe usarse con
documentos de personas reales (ADR 0005). El contrato generado es una demostración sin validez
legal.
>
> **Video de 3 minutos: pendiente de decisión/grabación del owner.** El guion reproducible está
en [`docs/guion-video.md`](docs/guion-video.md); no hay video grabado todavía. **P6** (cola
durable, PostgreSQL, presupuesto con reservas y OTel) tampoco está implementado: ver tickets
16–22.

| Qué es | Evidencia | Stack |
|---|---|---|
| De documentos a Legajo verificado y contrato: cada Hallazgo no conforme abre una Excepción con Evidencia; nada se aprueba solo. | Real (`deepseek-v4.1-flash`): 30 Legajos sintéticos, 582 campos, exactitud 549/582 = 94.3 %, tipo 122/122, costo USD 0.07246586, fugas 0/20; 28/30 en revisión y 2/30 en error_procesamiento. Determinista: 542/582 = 93.1 %, straight-through 2/30. | Python 3.12+, FastAPI, Pydantic v2, SQLite WAL, Jinja2, Tesseract, LibreOffice, Docker Compose, OpenCode Go |

<a id="resultados"></a>
## Resultados medidos

**Límites que aplican a estas cifras:** N = 30 Legajos sintéticos (122 Documentos, 582 campos esperados) del split `eval` congelado; **una sola corrida versionada** por condición (22/12/2026; la corrida real previa a las correcciones de code-review queda en el historial de git); **no es holdout ciego** (se usó `dev` para desarrollo); la corrida real usa `OcrFalso` derivado del Ground truth **sin ruido** y un solo modelo; 28/30 Legajos completaron el pipeline y 2/30 quedaron en `error_procesamiento` (`respuesta_invalida` en Extracción: `eval-013`, `eval-018`); no hay usuarios reales ni uso en producción; el video está pendiente de decisión/grabación del owner y P6 no está implementado. Los porcentajes llevan IC 95 % Wilson cuando son proporciones; las medias macro no llevan IC.

### Corrida real — OpenCode Go (`deepseek-v4.1-flash`)

Condiciones: `2026-12-22T05:10:22Z`, commit `b334faf7daa3b747a94f72298959b2301bdbcb83`, dataset `sintetico-v1` (hash de manifiesto
`eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`), proveedor `opencode-go`,
prompts `clasificacion@1`/`extraccion@1`, reglas `reglas@1`, sesión `eval-real-20261222-r2`,
28/30 Legajos completados (2 en `error_procesamiento` por `respuesta_invalida` en Extracción),
presupuesto tope USD 1.80 / USD 0.25 por Legajo. Mide el modelo real y el pipeline completo; el
OCR de referencia es `OcrFalso` con texto del Ground truth sin perturbaciones y el PDF usa `ConvertidorPdfFalso`.

| Métrica | Resultado (IC 95 % Wilson) | N | Condición |
|---|---|---|---|
| Exactitud por campo (micro) | 549/582 = 94.3 % (IC 95 % 92.1–95.9 %) | 582 | campos esperados del Ground truth |
| Exactitud de clasificación (tipo) | 122/122 = 100.0 % (IC 95 % 96.9–100.0 %) | 122 | 4 clases |
| Exactitud de calidad | 114/122 = 93.4 % (IC 95 % 87.6–96.6 %) | 122 | 4 clases |
| Detección de inconsistencias — precisión / recall (micro) | 96/123 = 78.0 % (IC 95 % 69.9–84.5 %) / 96/113 = 85.0 % (IC 95 % 77.2–90.4 %) | 123 / 113 | contra oráculo del Ground truth; recall de instancias inyectadas 74/87 = 85.1 % |
| Tasa straight-through (`listo_para_aprobacion`) | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) | 30 | tras `POST /procesar`; `requiere_revision` 28/30 = 93.3 %; `error_procesamiento` 2/30 = 6.7 % |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | Legajos con Hallazgos no conformes del oráculo que llegan a `listo_para_aprobacion` |
| Documento generado | 0 evaluados; 30 fuera de la métrica (28 `requiere_revision`, 2 `error_procesamiento`; N=0, no aplica) | 0 | no se aprueban Legajos en la evaluación |
| Costo real del Proveedor | USD 0.07246586 (`list_cost`; `uso_proveedor` USD 0.06499398; `allowance` USD 0.08695874) | 30 | `usage.opencode.list_cost`, `billing_source=go-plus` |
| Tokens (total) | `usage.opencode` entrada 278,123 / salida 81,916 (`uso_proveedor` 271,943 / 69,628) | 30 | 237 llamadas HTTP vs 230 filas de uso (2 Legajos con `respuesta_invalida` y reintentos de JSON) |
| Latencia de pared por Legajo (p50 / p95) | 21,614.8 / 36,067.7 ms | 30 | incluye red y modelo; Proveedor por llamada p50/p95 1,995.0 / 4,546.6 ms (230 llamadas); total por Legajo (suma) p50/p95 17,600.5 / 23,140.5 ms |

### Corrida determinista — `ProveedorFalso` + `OcrFalso` + simulador sembrado

Condiciones: `2026-12-22T05:08:13Z`, commit `b334faf7daa3b747a94f72298959b2301bdbcb83`, mismo
dataset y reglas `reglas@1`; `simulador@1` con semilla `20261222` y tasas declaradas de 5 %
(campo omitido, error de clasificación, valor erróneo y error OCR), 0 red y 0 clave,
`ConvertidorPdfFalso`. Mide el pipeline, las reglas y el arnés; **no mide la calidad de un
LLM**.

| Métrica | Resultado (IC 95 % Wilson) | N | Condición |
|---|---|---|---|
| Exactitud por campo (micro) | 542/582 = 93.1 % (IC 95 % 90.8–94.9 %) | 582 | campos esperados del Ground truth |
| Exactitud de clasificación (tipo) | 120/122 = 98.4 % (IC 95 % 94.2–99.5 %) | 122 | 4 clases |
| Exactitud de calidad | 118/122 = 96.7 % (IC 95 % 91.9–98.7 %) | 122 | 4 clases |
| Detección de inconsistencias — precisión / recall (micro) | 113/155 = 72.9 % (IC 95 % 65.4–79.3 %) / 113/113 = 100.0 % (IC 95 % 96.7–100.0 %) | 155 / 113 | contra oráculo del Ground truth; recall de instancias inyectadas 87/87 = 100.0 % |
| Tasa straight-through (`listo_para_aprobacion`) | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) | 30 | tras `POST /procesar`; `requiere_revision` 28/30 = 93.3 % |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | Legajos con Hallazgos no conformes del oráculo que llegan a `listo_para_aprobacion` |
| Documento generado | 2 evaluados (`eval-003`, `eval-007`); texto exact-match DOCX y PDF 0/2 = 0.0 % (IC 95 % 0.0–65.8 %); marcadores correctos 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | 2 | 28 Legajos fuera de la métrica por `requiere_revision` |
| Costo y tokens del Proveedor | USD 0.00 y 0 tokens (uso simbólico; no aplica costo de modelo) | 30 | `ProveedorFalso`/`OcrFalso` |
| Latencia de pared total por Legajo (p50 / p95) | 725.3 / 1064.2 ms | 30 | overhead del pipeline y del arnés sobre TestClient; no determinista |

**Lectura:** la corrida determinista demuestra reproducibilidad del pipeline y del arnés; la
real muestra el modelo sobre texto de referencia perfecto y con N chico. En la real 28/30 Legajos
requirieron revisión humana, 2/30 terminaron en `error_procesamiento` (`respuesta_invalida` en
Extracción) y hubo 0 contratos evaluados; la calidad de 93.4 % incluye errores del modelo en
`borroso`/`ilegible`, la precisión de detección de 78.0 % está traccionada por 27 falsos positivos
de `R10_confianza_minima` y el recall de 85.0 % por 17 falsos negativos, incluidos los campos sin
extraer de los dos Legajos fallidos. El detalle completo, matrices de
confusión y análisis de fallas están en
[`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md); los crudos versionados son
[`docs/eval/real-opencode.json`](docs/eval/real-opencode.json) y
[`docs/eval/determinista.json`](docs/eval/determinista.json).

<a id="evaluacion"></a>
## Cómo se evalúa (y qué no prueba)

- **Dataset `sintetico-v1`:** 50 Legajos ficticios (20 `dev` / 30 `eval`), generador abierto y
  determinista en `src/docagent/dataset/`, manifiesto con semilla, conteos, SHA-256 por archivo
  y `hash_manifiesto`; cada Documento lleva «MUESTRA SINTÉTICA — SIN VALIDEZ» y cero PII real.
  Ver [`data/sintetico/v1/README.md`](data/sintetico/v1/README.md).
- **Graders determinísticos:** exactitud por campo y F1 de tokens contra el Ground truth;
  accuracy y matriz de confusión de Clasificación/Calidad; oráculo por Legajo = Hallazgos no
  conformes que el **Verificador** puro `reglas@1` produce sobre el Ground truth (no sobre la
  salida del modelo); precisión/recall de detección por `(legajo, regla)`; tasa
  straight-through, de revisión y de fugas; exactitud del contrato contra un golden de la
  plantilla `contrato_locacion@1`; costo/latencia y análisis de fallas. Las proporciones
  informan N e **IC 95 % Wilson**.
- **Simulador declarado:** `ProveedorFalso`/`OcrFalso` en modo evaluación usan `simulador@1`
  (semilla `20261222`, perturbaciones sembradas y contadas en el reporte); la corrida real no
  aplica perturbaciones y usa `OcrFalso` con el texto del Ground truth sin ruido.
- **Qué NO prueba:** la corrida determinista no prueba calidad de un LLM; la real no es holdout
  ciego, es una sola corrida con un solo modelo y N=30, no mide OCR real (Tesseract) ni
  documentos reales, no prueba comportamiento en producción, autenticación, concurrencia ni
  legalidad de un contrato; el PDF de la evaluación usa `ConvertidorPdfFalso`; los Legajos que
  requieren revisión no se aprueban en la evaluación. Metodología completa en
  [`docs/adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md`](docs/adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md)
  y reporte en [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md).

<a id="quickstart"></a>
## Demo y quickstart (verificable en 5–10 min)

Requisitos: Docker con Compose v2. Para el smoke y los tests, Python ≥ 3.12 con `.venv`
(`python -m venv .venv` y `.venv\Scripts\python -m pip install -e ".[dev]"` en Windows;
`make install` en Linux/macOS/WSL). `make` es opcional.

```bash
make up       # docker compose up --build -d
make seed     # docker compose run --rm app docagent seed (crea fixtures y 4 Legajos)
make smoke    # .venv/bin/python scripts/smoke_e2e.py --url http://localhost:8000
```

En PowerShell sin `make`:

```powershell
docker compose up --build -d
docker compose ps
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready
docker compose exec app docagent seed
# alternativa: docker compose run --rm app docagent seed
Start-Process http://localhost:8000/
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
docker compose down -v   # reset completo: borra base, originales, contratos y fixtures
```

**Recorrido en la UI (`http://localhost:8000/`):** la página inicial muestra el aviso de solo
datos sintéticos, el Operador activo, la carga de archivos/ZIP y la **Bandeja de excepciones**.
El seed crea `demo-discrepancia`, `demo-regla-negocio` y `demo-documento-otro` en
`requiere_revision`, y `demo-limpio` en `listo_para_aprobacion`:

1. Abrí `demo-discrepancia`: es un Legajo completo (`dev-002`) de 4 Documentos; en **Campos
extraídos**, `ingreso_neto` del recibo tiene Confianza baja, Evidencia (página 1) y candidatos
`proveedor: 2092428.00` / `ocr: 2051400.00`; en **Excepciones**, la Excepción
`R10_confianza_minima` muestra la discrepancia.
2. En el formulario de esa Excepción elegí el candidato `ocr: 2051400.00`, escribí un motivo
(obligatorio) y tocá **Asignar valor**. La re-verificación deja el Legajo en
`listo_para_aprobacion`.
3. Tocá **Aprobar Legajo** y confirmá: el Legajo pasa a `aprobado` y aparece el **Snapshot
aprobado** v1 con su hash SHA-256, Operador y fecha.
4. Tocá **Generar contrato** y confirmá: pasa a `contrato_generado` y muestra la tarjeta
**Contrato generado** (`contrato_locacion@1`, v1, hashes DOCX/PDF). Descargá con **Descargar
DOCX** y **Descargar PDF**.
5. Para el camino limpio, abrí `demo-limpio`: está en `listo_para_aprobacion` sin Excepciones;
se aprueba y genera igual. `demo-documento-otro` muestra `C03_documento_fuera_de_paquete` junto
con reglas de negocio y `R01_paquete_completo` solo permite rechazar.

**Smoke E2E:** `scripts/smoke_e2e.py` verifica salud, UI, sube `dev-003` (discrepancia) y
`dev-004` (limpio), procesa, resuelve por API con `asignar_valor`, aprueba, genera contrato,
descarga DOCX/PDF validando Content-Type, bytes mágicos y SHA-256, y comprueba Auditoría e
integridad. **Reset:** `docker compose down -v` (o `make down` conserva el volumen; `-v` lo
borra).

**Evaluación sin red ni clave** (regenera el JSON crudo y el reporte; ~30 s):

```powershell
.\.venv\Scripts\python -m docagent eval --proveedor falso --split eval
# equivalente: make eval
```

**Corrida real opcional:** `make eval-real` (o
`docagent eval --proveedor opencode-go --split eval`) requiere `OPENCODE_API_KEY` (entorno o
`.env.local`, nunca en el repo), Docker/poppler y presupuesto acotado (Makefile:
`DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00`, `DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25`,
`OPENCODE_SESSION_ID=eval-real-20261222`, salida `docs/eval/real-opencode.json`; la corrida
versionada r2 usó tope USD 1.80 y sesión `eval-real-20261222-r2`). En Windows sin
`pdftoppm`/`soffice` hay que correrlo dentro de la imagen, como se documenta acá:

```powershell
docker run --rm `
  --env-file C:\ruta\a\.env.local `
  -e DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00 `
  -e DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25 `
  -e OPENCODE_SESSION_ID=eval-real-20261222 `
  -v "${PWD}\docs:/app/docs" `
  docagent:local python -m docagent eval --proveedor opencode-go --split eval `
    --dataset data/sintetico/v1 --salida-json docs/eval/real-opencode.json `
    --reporte docs/evaluacion-docagent.md --commit <SHA> --modelo deepseek-v4.1-flash
```

La corrida versionada usó `OcrFalso` con texto derivado del Ground truth **sin perturbaciones**
y `ConvertidorPdfFalso`; su costo real fue USD 0.07246586 (`list_cost`; USD 0.0650 en
`uso_proveedor`). Para el camino completo con
Tesseract/LibreOffice reales y el runbook deploy-ready (sin activar nada), ver
[`docs/despliegue.md`](docs/despliegue.md) y la [guía técnica](docs/guia-tecnica.md).

- **Proveedor real en v1:** rasteriza PDF a imágenes con `pdftoppm` y envía siempre imágenes; el PDF nativo y el texto OCR auxiliar para modelos solo-texto quedan fuera hasta que haga falta, sin cambiar la interfaz `Proveedor` (ADR 0009). La imagen Docker instala `.[dev]` para correr pytest de integración dentro del contenedor (decisión/limitación de Fase B; el compose final/P6 puede separar stages).

**Tests, lint y CI:** `make test` / `pytest` corre por defecto **solo lo determinista y
sin red**: `pyproject.toml` excluye los marcadores `integracion` y `real` (`-m 'not
integracion and not real'`), así que no depende de Docker ni de `OPENCODE_API_KEY`.
`make test-integracion` / `pytest -m integracion` pide los tests que usan Tesseract y
LibreOffice reales dentro de la imagen `docagent:local`; `make test-real` /
`DOCAGENT_RUN_REAL=1 pytest -m real` pide el smoke real pago de OpenCode Go (requiere
además la clave en el entorno). `make lint` / `ruff check .` + `mypy`. El workflow
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) corre ruff, mypy y pytest
determinista en Python 3.12. En esta fase no hay trazas OTel (P6, ADR 0016); los logs
son JSON con redacción de claves y la Auditoría se verifica por API
(`/api/legajos/{id}/auditoria/integridad`).

## Arquitectura y decisiones

```mermaid
flowchart LR
    R["Recepción<br/>hash · Procedencia · duplicados"] --> C["Clasificación<br/>tipo · calidad · confianza"]
    C --> E["Extracción<br/>Proveedor + OCR + Cruce/Confianza + caché"]
    E --> V["Verificación determinística<br/>reglas@1"]
    V --> H["HITL<br/>Bandeja · resolver · rechazar"]
    H --> S["Snapshot aprobado<br/>inmutable + hash"]
    S --> G["Generación<br/>DOCX/PDF contrato_locacion@1"]
    R -.-> A["Auditoría<br/>append-only + cadena de hashes"]
    C -.-> A
    E -.-> A
    V -.-> A
    H -.-> A
    S -.-> A
    G -.-> A
    subgraph Stack["Docker Compose: servicio app"]
        DB[("SQLite WAL")]
        OCR["Tesseract + poppler"]
        LO["LibreOffice headless"]
        FALSO["ProveedorFalso / OcrFalso"]
        REAL["OpenCode Go (opcional)"]
    end
    E -.-> DB
    E -.-> OCR
    E -.-> FALSO
    E -.-> REAL
    G -.-> LO
```

- **Alcance acotado y contrato tipado:** un paquete documental (DNI, recibo de sueldo, contrato
  de alquiler) más la clase `otro`; modelos Pydantic v2 con campos extra prohibidos y valores
  canónicos ([ADR 0001](docs/adr/0001-alcance-v1-paquete-documental.md), [ADR
  0004](docs/adr/0004-pydantic-como-contrato-de-datos.md)).
- **Sin aprobación automática:** un Legajo sin Excepciones queda `listo_para_aprobacion`; solo
  la acción humana explícita crea el Snapshot aprobado. La Confianza (alta/media/baja) se deriva
  del cruce Proveedor/OCR y de la Evidencia verificable, no de lo que declare el modelo ([ADR
  0002](docs/adr/0002-sin-aprobacion-automatica.md), [ADR
  0003](docs/adr/0003-confianza-por-cruce-llm-ocr.md)).
- **Verificación y reglas versionadas:** `reglas@1` (R01–R11, C01–C03) configurables por
  entorno; los defaults son de demo y no política legal ([ADR
  0011](docs/adr/0011-reglas-negocio-configurables-defaults-demo.md)).
- **Estado durable por Paso e idempotencia:** cada Paso (Recepción, Clasificación, Extracción,
  Verificación, Generación) persiste estado, versión, hash de entradas y resultado; la caché por
  Documento evita repetir llamadas. La base es SQLite WAL con SQL portable; PostgreSQL, cola
  durable, worker, presupuesto con reservas y OTel quedan para P6 ([ADR
  0006](docs/adr/0006-estado-persistido-por-paso-idempotencia.md), [ADR
  0007](docs/adr/0007-persistencia-sqlite-demo-portable-postgres.md), [ADRs
  0012–0016](docs/adr/)).
- **Trazabilidad y salida controlada:** Auditoría append-only con cadena de hashes y triggers
  anti UPDATE/DELETE; el Contrato generado sale solo del Snapshot aprobado con plantilla
  `contrato_locacion@1`, triggers de inmutabilidad, escritura atómica y PDF por LibreOffice
  headless en Docker ([ADR 0008](docs/adr/0008-auditoria-append-only-cadena-de-hashes.md), [ADR
  0010](docs/adr/0010-generacion-solo-desde-snapshot-aprobado.md)).
- **Proveedor intercambiable y privacidad:** `ProveedorFalso` (sin red) y OpenCode Go
  (`x-opencode-session`, prompts versionados, JSON validado con reintentos acotados,
  costo/latencia por llamada, presupuesto secuencial); solo datos sintéticos y redacción de
  PII/claves en logs y auditoría ([ADR
  0009](docs/adr/0009-proveedor-compatible-openai-intercambiable.md), [ADR
  0005](docs/adr/0005-datos-sinteticos-y-redaccion-de-pii.md)); metodología y demo en [ADR
  0017](docs/adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md) y [ADR
  0018](docs/adr/0018-demo-sin-clave-fixtures-seed-smoke.md).

## Dataset, limitaciones y próximos pasos

- **Dataset:** [`data/sintetico/v1/`](data/sintetico/v1/) (50 Legajos: 20 `dev` + 30 `eval`, 122
  Documentos en `eval`, manifiesto y hash; regenerable con `docagent dataset generar` o
  `make dataset`); detalle en [`data/sintetico/v1/README.md`](data/sintetico/v1/README.md).
- **Limitaciones v1:** un solo paquete documental y 4 tipos; solo datos sintéticos; demo de un
  único Operador sin autenticación real; SQLite y pipeline en proceso, sin cola durable,
  reintentos automáticos de errores transitorios, HA ni OTel; PDF de evaluación con
  `ConvertidorPdfFalso`; OCR de referencia sin ruido en la corrida real; N=30 y una corrida; sin
  holdout ciego; ninguna garantía legal. Detalle en
  [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md) y
  [`docs/despliegue.md`](docs/despliegue.md).
- **Próximos pasos:** grabación del video de 3 min (pendiente de decisión/grabación del owner;
  guion en [`docs/guion-video.md`](docs/guion-video.md)); borrador del post en
  [`docs/post.md`](docs/post.md) (resumen EN en [`docs/post.en.md`](docs/post.en.md), publicación
  pendiente de OK del owner); P6 en los tickets 16–22 (modo durable con PostgreSQL, fencing,
  presupuesto con reservas, OTel); piloto con datos reales fuera del alcance de v1 y sujeto a
  decisión del owner.

## Documentación y estructura

- [Guía técnica](docs/guia-tecnica.md) (detalle de tickets 01–15), [Reporte de
  evaluación](docs/evaluacion-docagent.md), [ADRs](docs/adr/), [Runbook de
  despliegue](docs/despliegue.md), [Guion del video](docs/guion-video.md), [Borrador del
  post](docs/post.md) y [resumen EN](docs/post.en.md), [Verificación del Anexo A](docs/verificacion-anexo-a.md),
  [English summary](README.en.md), [Especificación](.scratch/docagent/spec.md),
  [Glosario](GLOSSARY.md), [Dataset](data/sintetico/v1/README.md), [`.env.example`](.env.example).
- `src/docagent/`: paquete instalable (API FastAPI, UI Jinja2, pipeline, extracción,
  verificación, revisión, contrato, proveedores, OCR, auditoría, dataset, evals, seed/smoke).
  `tests/`: suite determinista y de integración. `scripts/smoke_e2e.py`: smoke E2E.
  `data/sintetico/v1/`: dataset versionado. `docs/`: reporte, ADRs, guía, runbook, guion y
  verificación. `Dockerfile`, `docker-compose.yml`, `Makefile`, `.github/workflows/ci.yml`.

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
