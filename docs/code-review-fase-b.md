# Code review Fase B — DocAgent

**Fecha:** 2026-12-22 · **Rama:** `fix/code-review` · **Base evaluada:** `feat/docagent-v1`
(`7090e93`, tickets 01–15 implementados) · **Commit de código corregido:** `b334faf`
(`b334faf7daa3b747a94f72298959b2301bdbcb83`).

Este documento registra los informes de los dos revisores (`Standards` y `Spec`) y la
resolución de cada hallazgo. Solo datos sintéticos; sin PII real ni claves.

## 1. Informe Standards

### Altos

- **H1 — El camino por defecto de `pytest` incluye tests `real` e `integracion`.**
  `pyproject.toml:49` tenía `addopts = "-ra"` y Makefile/CI corrían `pytest` a secas. Con
  `OPENCODE_API_KEY` exportada, `tests/test_proveedor_opencode_real.py` haría llamadas
  reales pagas, y los tests `integracion` correrían si existe la imagen Docker local.
  Cita de `AGENTS.md`: «Tests por defecto sin red y deterministas: `ProveedorFalso`/
  `OcrFalso`; los adaptadores reales (Tesseract, OpenCode Go, LibreOffice) se prueban con
  contratos/integración marcados (`-m integracion`, `-m real`), nunca en el camino por
  defecto».
- **H2 — Un fallo a mitad de Clasificación repite llamadas y pierde el uso/costo pagado.**
  `src/docagent/pipeline/procesador.py` (Clasificación) acumulaba en memoria y persistía
  `uso_proveedor` recién en `_completar_clasificacion`; si fallaba el documento N, las
  N−1 llamadas pagas no quedaban en `uso_proveedor`, no contaban para el presupuesto por
  legajo y se volvían a pagar al reintentar. También es hallazgo **Spec A3**.

### Medios / accionables

- **M6 — `OPENCODE_GO_BASE_URL` acepta `http://` para cualquier host.**
  `src/docagent/config.py:200-211` y `src/docagent/proveedores/opencode.py:429-442`
  aceptaban `http://` en hosts remotos y habrían mandado la API key en claro.
- **M5 — Dependencias directas sin cota superior.** `pyproject.toml:14-33` declaraba
  `fastapi>=0.115`, `pydantic>=2.7`, `pytest>=8.2`, etc. sin límites superiores que eviten
  majors no probados. La imagen Docker instala `.[dev]` para correr tests de integración
  dentro del contenedor.
- **B10 — Faltaba `trace_id: None` en eventos de Auditoría.** Receptión
  (`legajo_recibido`, `documento_registrado`, `duplicado_descartado`),
  `legajo_aprobado` (revisión) y `contrato_generado` no reservaban el campo `trace_id`
  que sí usan los demás eventos.
- **B11 — `smoke.py` imprimía candidatos y cuerpos crudos en errores.**
  `src/docagent/smoke.py` imprimía valores candidatos en el progreso de la discrepancia
  y `respuesta.text` crudo en errores HTTP/JSON; debía imprimir solo nombres de
  campo/documento/causa y, en errores, `codigo`/`mensaje` del envelope JSON.
- **B12 — Logging de errores internos podía volcar valores personales.**
  `src/docagent/api/errores.py:99-108` logueaba `exc_info` crudo y `src/docagent/api/app.py`
  logueaba `str(exc)` en fallos de migración; una excepción no controlada podía arrastrar
  PII a logs (ADR 0005).
- **B17 — `seed.py` pisaba fixtures OCR en conflicto sin avisar.**
  `src/docagent/seed.py` comprobaba conflictos de fixtures del Proveedor entre legajos
  `dev`, pero `ocr.update(ocr_legajo)` sobrescribía silenciosamente si el mismo SHA-256
  tenía distinto texto OCR.
- **M3/A3 — Modelos tipados del catálogo sin uso en producción.**
  `CamposDni`/`CamposRecibo`/`CamposContrato` (`src/docagent/extraccion/campos.py:255-312`)
  existían y se exportaban pero no validaban los `campos` del Snapshot aprobado, pese a
  ADR 0004; un valor canónico inválido no fallaba ruidosamente.
- **M4 — `dict` sueltos cruzando interfaces.** El arnés usaba `.json()` crudo de la API en
  vez de `DetalleLegajo.model_validate(...)`; `seed.py` y `smoke.py` manejaban el Ground
  truth como `dict` en vez de `GroundTruth`.

### Deuda aceptada (sin cambio de código)

- **M8 — SQL embebido en servicios vs. módulos de repositorio.** El SQL de P3 es corto,
  portable y está cubierto por tests de API/DB; extraer repositorios ahora no cambia el
  comportamiento y P6 podrá hacerlo al portar a PostgreSQL (ADR 0007/0012).
- **B14 — Módulos grandes** (`procesador.py`, `arnes.py`, etc.). Están separados en
  secciones por Paso/etapa y con tests de costura; dividirlos ahora agrega churn sin
  beneficio funcional en Fase B.
- **B13 — Nombres técnicos `Revisor` y `carga`.** El vocabulario de dominio se respeta en
  API, UI y campos JSON (`Legajo`, `Documento`, `Operador`, etc.); los nombres internos
  de módulos son plomería técnica y renombrarlos rompe imports y documentación sin
  cambiar el contrato público.
- **B15 — Payload de Auditoría sin allowlist.** Cada evento se construye explícitamente
  con referencias, hashes, estados y conteos, y los tests verifican ausencia de PII y
  claves; una allowlist rígida por tipo puede agregarse en P6 sin bloquear la evolución
  de eventos actual.
- **B16 — Tests con `monkeypatch`.** Se usa en bordes acotados (entorno de tests, fixtures
  de seed) y la mayoría de la suite prueba las costuras HTTP/CLI/Verificador; migrar los
  helpers a dobles de borde no cambia la cobertura.

## 2. Informe Spec

- **H2 / A3 — Clasificación sin caché ni uso persistido por Documento (Alto).** La spec
  pide idempotencia por Paso y no repetir llamadas pagas; `Procesador._clasificar`
  acumulaba en memoria y `_completar_clasificacion` persistía el uso solo al final. El
  ticket 10 y la guía documentaban el límite en vez de corregirlo.
- **A1 — Falta latencia p50/p95 por llamada y rótulo incorrecto (Medio).** La spec pide
  «p50 y p95 de latencia total y por llamada»; `evals/metricas.py` solo calculaba
  percentiles por legajo (suma de llamadas) y `evals/reporte.py:295-300` lo rotulaba
  «latencia informada por el Proveedor por llamada lógica».
- **A2 — Proveedor real: desviación entre spec y v1 (Medio).** La spec
  (`.scratch/docagent/spec.md:433-436`) decía «imágenes o PDF según soporte del modelo» y
  texto OCR auxiliar para modelos solo-texto; la v1 rasteriza PDF a PNG y siempre manda
  imágenes. No había decisión formal documentada en ADR 0009.
- **A4 — `version_reglas` no se exponía en la API/UI de detalle (Medio).**
  `HallazgoDetalle` y `ExcepcionDetalle` (`src/docagent/api/modelos.py:132-158`) no
  incluían `version_reglas` aunque la spec lo pide en cada Hallazgo, ni la UI lo mostraba.
- **A5 — La Procedencia por Documento no incluía `operador` (Medio).** `documentos` no
  tenía columna `operador`; la Procedencia solo lo mostraba a nivel Legajo, contra la
  spec («nombre original, tamaño, hash SHA-256, fecha y hora de recepción y Operador que
  lo cargó»).
- **C1 — Rutas locales del autor en tickets (Medio).** `.scratch/docagent/issues/10-...md`
  y `12-...md` citaban una ruta absoluta local de Windows del `.env.local` del hub;
  `tests/test_documentacion.py` solo escaneaba docs principales y la guía.
- **C2 — Afirmaciones desactualizadas de alcance (Medio).** `README.md` decía «tickets
  01–13 implementados», `docs/despliegue.md` «tickets 01–10 y 13», y el ticket 10
  afirmaba que el límite de Clasificación estaba documentado en el README; también
  quedaban rangos 01–13 en la guía y la verificación del Anexo A.
- **C3 — Badge/claim de CI remota en contradicción (Medio).** El README muestra el badge
  de GitHub Actions y `README.en.md` declara CI configurada; `docs/verificacion-anexo-a.md`
  decía que la CI remota estaba pendiente sin aclarar que el workflow ya está configurado
  y se verifica en `main` al publicar.
- **M3/A3 — Catálogo tipado sin validar el Snapshot (Medio).** Ver Standards: los campos
  del Snapshot aprobado no se contrastaban contra `modelo_de_tipo(tipo)`.
- **A7 — IC de medias macro sin decisión explícita (Bajo).** Las medias macro se
  reportaban sin IC pero ADR 0017 no lo formalizaba como decisión.
- **A8 — `ConvertidorPdfFalso` en la evaluación sin decisión explícita (Bajo).** Ambas
  corridas usaban el convertidor falso determinista para el PDF del contrato; faltaba
  documentar en ADR 0017 que la conversión real con LibreOffice se cubre por
  integración/golden y smoke Docker.
- **M7 — Presupuesto de corrida en instancia compartida del servidor (Bajo/Medio).** El
  acumulador «por corrida» del Proveedor real vive en la instancia compartida de
  `Servicios`: en modo servidor es un tope por proceso; el arnés crea una app por corrida
  y P6 persistirá reservas. Faltaba documentarlo en ADR 0009.

## 3. Resolución

| Hallazgo | Estado | Commit / evidencia |
|---|---|---|
| H1 tests por defecto sin `integracion`/`real`; opt-in `DOCAGENT_RUN_REAL=1` | Corregido | `b334faf`: `pyproject.toml`, `Makefile` (`test-integracion`, `test-real`), `.github/workflows/ci.yml`, `tests/conftest.py`, `tests/test_proveedor_opencode_real.py`, `.env.example`; docs en `d4fadfb6d9a498463517420c9f1405168a3e7466` |
| H2/A3 caché de Clasificación por Documento y uso persistido por Documento | Corregido | `b334faf`: migración `0009_cache_clasificacion.sql`, `pipeline/procesador.py`, `pipeline/repositorio.py`, tests en `tests/test_pipeline.py` y `tests/test_evals_real.py`; ADR 0006/0009 y guía en `d4fadfb6d9a498463517420c9f1405168a3e7466` |
| A1 latencia p50/p95 por llamada y rótulo «total por legajo (suma de llamadas)» | Corregido | `b334faf`: `evals/arnes.py`, `evals/metricas.py`, `evals/reporte.py`, tests de métricas/arnés/reporte; JSON/reporte regenerados en `d4fadfb6d9a498463517420c9f1405168a3e7466` |
| A2 recorte v1 del Proveedor real (PDF rasterizado a imágenes; sin PDF nativo ni texto OCR auxiliar) | Documentado | `d4fadfb6d9a498463517420c9f1405168a3e7466`: ADR 0009, `docs/guia-tecnica.md`, `README.md` |
| A4 `version_reglas` en `HallazgoDetalle`/`ExcepcionDetalle` y UI | Corregido | `b334faf`: `api/modelos.py`, `api/consultas.py`, `templates/legajo_detalle.html`, tests API/UI/pipeline |
| A5 `operador` en Procedencia de Documento (migración 0010 con backfill) | Corregido | `b334faf`: `0010_documento_operador.sql`, `ingreso/modelos.py`, `ingreso/recepcion.py`, `ingreso/repositorio.py`, `api/modelos.py`, `api/consultas.py`, plantilla y tests; docs en `d4fadfb6d9a498463517420c9f1405168a3e7466` |
| M6 validar `https://` salvo loopback en `OPENCODE_GO_BASE_URL` | Corregido | `b334faf`: `config.py`, `proveedores/opencode.py`, tests de configuración y Proveedor; ADR 0009/guía/despliegue en `d4fadfb6d9a498463517420c9f1405168a3e7466` |
| C1 rutas locales en tickets y escaneo ampliado de documentación | Corregido | `d4fadfb6d9a498463517420c9f1405168a3e7466`: tickets 10/12 y `tests/test_documentacion.py` (escanea `docs/*.md` y `.scratch/docagent/issues/*.md` buscando rutas absolutas de Windows de perfil de usuario) |
| C2 rangos/afirmaciones obsoletas (01–15, límite de Clasificación) | Corregido | `d4fadfb6d9a498463517420c9f1405168a3e7466`: `README.md`, `README.en.md`, `docs/despliegue.md`, `docs/guia-tecnica.md`, `docs/verificacion-anexo-a.md`, ticket 10 actualizado |
| C3 badge/claim de CI remota | Documentado/ajustado | `d4fadfb6d9a498463517420c9f1405168a3e7466`: badge conservado; `docs/verificacion-anexo-a.md` aclara que la CI está configurada y se verifica en `main` al publicar (orquestador) |
| M3/A3 validación tipada del Snapshot contra `modelo_de_tipo` | Corregido | `b334faf`: `revision/snapshot.py` y test en `tests/test_aprobacion_api.py`; ADR 0004/guía |
| M4 `DetalleLegajo.model_validate` en el arnés y `GroundTruth` en seed/smoke | Corregido (deuda menor acotada) | `b334faf`: `evals/arnes.py` valida `DetalleLegajo`, `LegajoRecepcion` y `ContratoGeneradoDetalle`; `seed.py` y `smoke.py` usan `GroundTruth`. Deuda aceptada: `smoke.py` aún parsea envelopes JSON de la API como `dict` (plomería externa, no cruza interfaces de dominio). |
| M5 cotas superiores de dependencias; decisión `.[dev]` en Docker | Corregido | `b334faf`: `pyproject.toml`; `d4fadfb6d9a498463517420c9f1405168a3e7466`: guía y `docs/despliegue.md` documentan cotas y decisión/limitación de la imagen |
| B10 `trace_id: None` en eventos de recepción, aprobación y contrato | Corregido | `b334faf`: `ingreso/recepcion.py`, `revision/revisor.py`, `contrato/generador.py` y tests de recepción/aprobación/contrato |
| B11 smoke sin valores candidatos ni cuerpos crudos; solo `codigo`/`mensaje` | Corregido | `b334faf`: `smoke.py` y tests en `tests/test_smoke_directo.py` |
| B12 logs internos sin `str(exc)`/`exc_info` crudo | Corregido | `b334faf`: `api/errores.py`, `api/app.py` y tests en `tests/test_logging.py` |
| B17 conflicto de fixtures OCR entre legajos `dev` en seed | Corregido | `b334faf`: `seed.py` y test en `tests/test_seed.py` |
| A7 medias macro con N y sin IC (decisión explícita) | Documentado | `d4fadfb6d9a498463517420c9f1405168a3e7466`: ADR 0017, guía técnica y reporte generado |
| A8 `ConvertidorPdfFalso` en ambas corridas de la evaluación | Documentado | `d4fadfb6d9a498463517420c9f1405168a3e7466`: ADR 0017, guía técnica y límites del reporte |
| M7 alcance del acumulador de presupuesto de corrida en modo servidor | Documentado | `d4fadfb6d9a498463517420c9f1405168a3e7466`: ADR 0009, guía técnica y `docs/despliegue.md` |
| M8 SQL embebido vs. repositorios | Deuda aceptada | Justificación en Standards (arriba): SQL corto/portable, cubierto por tests; P6 lo migra al portar a PostgreSQL |
| B14 módulos grandes | Deuda aceptada | Justificación en Standards: secciones por Paso/etapa y cobertura de costura; dividir ahora no cambia comportamiento |
| B13 nombres técnicos `Revisor`/`carga` | Deuda aceptada | Justificación en Standards: vocabulario de dominio respetado en API/UI/JSON; renombrar plomería rompe imports sin beneficio |
| B15 payload de Auditoría sin allowlist | Deuda aceptada | Justificación en Standards: eventos explícitos sin PII, tests de redacción; allowlist por tipo puede sumarse en P6 |
| B16 tests con `monkeypatch` | Deuda aceptada | Justificación en Standards: uso acotado en bordes; la suite principal prueba costuras HTTP/CLI/Verificador |

### Nota de verificación

Los commits de código y tests (`b334faf`) se validaron con la suite determinista por
defecto (`pytest -q` → **653 passed, 4 deselected**, sin `integracion` ni `real`),
`ruff check .` (`All checks passed!`) y `mypy` (`Success: no issues found in 92 source
files`); los 3 tests de integración se corrieron dentro de la imagen `docagent:local`
(**3 passed**). La corrida determinista y la segunda corrida real
(`eval-real-20261222-r2`, 2026-12-22T05:10:22Z, commit `b334faf7daa3b747a94f72298959b2301bdbcb83`)
se regeneraron con el commit de código `b334faf` y están versionadas en
`docs/eval/determinista.json`, `docs/eval/real-opencode.json` y
`docs/evaluacion-docagent.md`. En la r2, 28/30 Legajos completaron el pipeline y 2/30
(`eval-013`, `eval-018`) quedaron en `error_procesamiento` por `respuesta_invalida`
persistente en Extracción; el reporte lo refleja y no se ocultó el resultado negativo. La
corrida real 1 original queda en el historial de git (`b7c7e27:docs/eval/real-opencode.json`).
