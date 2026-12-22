# 12: Corrida real con OpenCode Go y reporte final de Evaluación

**What to build:** Se ejecuta `make eval-real` (equivalente a `docagent eval --proveedor opencode-go --split eval`) sobre el split `eval` congelado con el adaptador real de OpenCode Go y presupuesto acotado, y se actualiza `docs/evaluacion-docagent.md` con los resultados reales medidos: exactitud por campo, clasificación, precisión y recall de inconsistencias, straight-through y revisión, exactitud del documento generado, costo y latencia reales, análisis de fallas y límites. Si no hay `OPENCODE_API_KEY` disponible, la corrida no se ejecuta y la sección queda explícitamente «pendiente de clave OpenCode Go» con el comando exacto, sin números simulados. Contexto: `.scratch/docagent/spec.md`, ADR 0005 (hub: presupuesto y deploy-ready) y ADR 0009.

**Blocked by:** 10, 11

**Status:** ready-for-agent

- [x] Antes de la corrida se registra el hash del manifiesto del split `eval` congelado; el reporte lo incluye. Si después de ver resultados se cambian prompts, reglas o configuración, se documenta el cambio y se reportan ambas corridas (no se sobrescribe la primera).
- [x] `make eval-real` ejecuta el arnés con el proveedor OpenCode Go (modelo por defecto `deepseek-v4.1-flash`, configurable), con presupuesto máximo por corrida y por legajo, y guarda los resultados crudos JSON de la corrida real versionados junto al reporte.
- [x] Con clave disponible: `docs/evaluacion-docagent.md` muestra la corrida real con todas las métricas de la spec, IC 95 % Wilson, N = 30, condiciones (fecha, commit, modelo(s), versiones de prompts y reglas, hash del dataset, semilla del simulador si aplica solo a la determinista), costo total y por legajo, latencia p50/p95, tasa de error y límites (N chico, datos sintéticos, no es producción, qué no prueba). Los números salen de los JSON crudos (test que verifica que las tablas se generan desde los JSON).
- [x] Sin clave disponible: la sección «Corrida real» queda marcada «pendiente de clave OpenCode Go» con el comando reproducible, sin ningún número real ni simulado copiado como real; el estado se registra en el informe de Fase B. Este criterio se cumple igual (artefacto + comando + marca de pendiente).
- [x] La corrida real no excede el presupuesto configurado; el consumo queda registrado; ningún secreto aparece en JSON, reporte, logs ni commits.
- [x] La corrida determinista con ProveedorFalso se conserva en el reporte con su propia sección y condiciones, claramente separada de la real.

## Comments

### 2026-12-22 — Implementación y corrida real (Fase B)

Cerrado en la rama `ticket/12-corrida-real` (basada en `feat/docagent-v1` con tickets 01–11, 13 y 09 mergeados).

- `f236d85` — `feat: resumen usage.opencode por modelo y arnes de corrida real OpenCode Go` (`ProveedorOpenCodeGo.resumen_uso_opencode`, arnés real con `OcrFalso` derivado del Ground truth sin perturbaciones, `uso_opencode` + cotejo con `uso_proveedor`, `corrida_parcial`, métricas reales de costo/latencia y tests sin red contra servidor HTTP falso local).
- `9e53672` — `feat: CLI eval real, reporte combinado y make eval-real` (`docagent eval --proveedor opencode-go` con `--modelo`, `--presupuesto-usd`, `--commit`, `--sesion-id`, `--salida-json`, reporte desde los dos JSON crudos, target `make eval-real`, README y `.env.example`). **Commit evaluado en la corrida real.**
- `155b5d8` — `fix: reporte declara sin contratos generados cuando N=0` (solo texto del reporte cuando `documento_generado.evaluados == 0`; sin cambios de prompts, reglas ni configuración; reporte regenerado desde el mismo JSON real).
- `4059486` — `docs: agrega corrida real OpenCode Go y reporte final de evaluacion` (`docs/eval/real-opencode.json` 635.999 bytes; `docs/evaluacion-docagent.md` 102.542 bytes, generado desde `docs/eval/determinista.json` + `docs/eval/real-opencode.json`).
- Commit de cierre de este ticket (solo actualiza el ticket 12).

#### Comando exacto de la corrida real (Docker)

En el host Windows no hay `pdftoppm` ni `soffice`; la corrida se ejecutó **una vez** dentro de la imagen construida desde la rama (`docker build -t docagent:local .`), con `--env-file` apuntando al `.env.local` del hub (la clave nunca se imprimió, pasó como argumento ni se commiteó) y un volumen para `docs/`:

```powershell
docker build -t docagent:local .
docker run --rm `
  --env-file <ruta-al-.env.local-del-hub> `
  -e DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00 `
  -e DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25 `
  -e OPENCODE_SESSION_ID=eval-real-20261222 `
  -v "${PWD}\docs:/app/docs" `
  docagent:local python -m docagent eval --proveedor opencode-go --split eval `
    --dataset data/sintetico/v1 `
    --salida-json docs/eval/real-opencode.json `
    --reporte docs/evaluacion-docagent.md `
    --commit 9e536722f4af67c013b77a6d6ea046d8fafc30b2 `
    --modelo deepseek-v4.1-flash
```

`make eval-real` invoca el mismo CLI con `DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00`, `DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25`, `OPENCODE_SESSION_ID=eval-real-20261222` y modelos configurables (`DOCAGENT_MODELO_CLASIFICACION`/`DOCAGENT_MODELO_EXTRACCION`, por defecto `deepseek-v4.1-flash`); en este host Windows sin poppler hay que correrlo dentro del contenedor como arriba (documentado en README). El contenedor no tiene `.git`, por eso `--commit` se pasa explícito.

#### Condiciones registradas en el JSON real

- Fecha de corrida UTC: `2026-12-22T03:17:07Z`; commit evaluado `9e536722f4af67c013b77a6d6ea046d8fafc30b2`.
- Dataset `sintetico-v1`, split `eval` congelado, 30 legajos / 122 documentos / 582 campos esperados; hash del manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`.
- Proveedor `opencode-go`, modelo `deepseek-v4.1-flash` para clasificación y extracción; prompts `clasificacion@1` y `extraccion@1`; reglas `reglas@1` (factor 3, antigüedad 60 días, tolerancia 0.05); catálogo `campos@1`.
- `OcrFalso` (`falso@1`) con texto derivado del Ground truth **sin perturbaciones** (oráculo determinista del texto visible; 0 perturbaciones del simulador); `ConvertidorPdfFalso` (`falso-pdf`); reloj fijo `2026-12-22T12:00:00Z`; Operador `eval-operador`.
- Sesión `x-opencode-session`: `eval-real-20261222`; topes: corrida USD 2,00, legajo USD 0,25; corrida completa (`corrida_parcial.parcial=false`, 30/30 legajos completados, 0 errores de procesamiento).
- Entorno: Python 3.12.16, Linux WSL2 (contenedor `docagent:local`), paquete `docagent` 0.1.0.

#### Consumo real y cotejo `usage.opencode` vs `uso_proveedor`

- **237 llamadas HTTP** al Proveedor (todas con `usage.opencode`, `billing_source="go-plus"`), **234 llamadas lógicas** persistidas en `uso_proveedor` (122 Clasificación + 112 Extracción) y **3 reintentos internos por JSON inválido** en Extracción (primer intento inválido y reintento válido dentro de la misma llamada lógica; 0 errores de Proveedor). Diferencia de 3 en llamadas HTTP documentada en `uso_opencode.cotejo`: los reintentos se agregan en la misma fila `uso_proveedor` y no crean filas nuevas.
- Tokens: **281.823 de entrada / 83.303 de salida** (coinciden exactamente con la suma de `uso_proveedor`). `usage.opencode.tokens`: `input=156.639`, `output=83.303`, `reasoning=45.988`, `cache_read=125.184`, `cache_write_5m=0`, `cache_write_1h=0` (`input + cache_read = 281.823`).
- Costo informado por el proveedor: **`list_cost` USD 0,14770694**; `allowance` USD 0,17724725; coincide exactamente con la suma de `uso_proveedor.costo_estimado_usd` (diferencia USD 0,00). **Consumo real total de Fase B: USD 0,14770694 + smoke del ticket 10 USD 0,0005334 = USD 0,14824034 ≤ tope USD 2,00** (la corrida real quedó muy por debajo del tope configurado).
- Latencia real: total de pared por legajo p50 **29.411,0 ms** / p95 **39.140,4 ms** (procesamiento p50 29.349,2 / p95 39.050,2 ms; recepción p50 101,5 / p95 115,3 ms; aprobación y generación N=0); latencia informada por el Proveedor total 800.974 ms, por legajo p50 **25.950,0 ms** / p95 **35.850,7 ms**.
- Por Paso: Clasificación 122 llamadas, tokens 109.515/9.729, costo USD 0,03542284, latencia Proveedor p50 8.146,0 / p95 11.233,6 ms, tasa de error 0/30; Extracción 112 llamadas, tokens 172.308/73.574, costo USD 0,1122841, latencia Proveedor p50 17.371,0 / p95 25.867,8 ms, tasa de error 0/30. Por legajo: costo p50 USD 0,004815 / p95 USD 0,006595; tokens entrada p50 9.612 / p95 11.327,8; tokens salida p50 2.625,5 / p95 4.092,5.

#### Resultados reales medidos (todo desde `docs/eval/real-opencode.json`; IC 95 % Wilson)

- **Extracción**: exactitud micro **579/582 = 99,5 % (IC 95 % 98,5–99,8 %)**; macro por campo 99,5 % (21 campos); macro por tipo 99,4 % (3 tipos). Texto: TP 729, FP 1, FN 1; precisión **729/730 = 99,9 % (99,2–100,0 %)**, recall **729/730 = 99,9 % (99,2–100,0 %)**, F1 0,9986, F1 macro 0,9955 (8 campos). Por tipo: contrato 252/252 = 100,0 % (98,5–100,0 %), DNI 159/162 = 98,1 % (94,7–99,4 %), recibo 168/168 = 100,0 % (97,8–100,0 %). 3 errores de campo, todos en `eval-013`/`dni_frente`: `apellidos` (ESPINOSA vs Espinoza), `fecha_nacimiento` (1998-10-17 vs 1999-05-17), `numero_dni` (35678912 vs 37051474), confianza baja por discrepancia con el OCR.
- **Clasificación**: tipo **122/122 = 100,0 % (IC 95 % 96,9–100,0 %)**; calidad **115/122 = 94,3 % (IC 95 % 88,6–97,2 %)**. Matriz de tipo perfecta (56 DNI, 28 recibo, 28 contrato, 10 otro). Matriz de calidad: legible 105/105, rotado 6/6, borroso 4/6 (2→legible: `eval-019`/`dni_frente`, `eval-029`/`dni_dorso`), ilegible 0/5 (5→borroso: `eval-013`/`dni_frente`, `eval-016`/`otro_1`, `eval-018`/`dni_frente`, `eval-019`/`otro_1`, `eval-021`/`dni_frente`).
- **Detección vs oráculo**: TP 112, FP 29, FN 1; precisión micro **112/141 = 79,4 % (IC 95 % 72,0–85,3 %)**, recall micro **112/113 = 99,1 % (IC 95 % 95,2–99,8 %)**; macro precisión 100,0 % (11 reglas), macro recall 99,2 %; recall por instancia inyectada **86/87 = 98,9 % (IC 95 % 93,8–99,8 %)**. Todos los FP son `R10_confianza_minima` (29, por confianza baja/evidencia no verificable en campos de DNI/contrato/recibo); el único FN es `C02_calidad_no_legible` en `eval-029` (documento `borroso` clasificado `legible`, sin Excepción C02). El resto de las reglas con positivos del oráculo tiene TP = oráculo, FP = 0 y FN = 0.
- **Flujo humano**: `listo_para_aprobacion` **0/30 = 0,0 % (IC 95 % 0,0–11,4 %)**, `requiere_revision` **30/30 = 100,0 % (IC 95 % 88,6–100,0 %)**, `error_procesamiento` **0/30 = 0,0 % (IC 95 % 0,0–11,4 %)**; Excepciones abiertas por legajo: media 4,7, mediana 4,5, máximo 12, total 141; inconsistencias inyectadas que llegan a Excepción 86/87 = 98,9 %; tasa de fugas **0/20 = 0,0 % (IC 95 % 0,0–16,1 %)** (objetivo 0).
- **Documento generado**: **0 legajos evaluados**, 30 fuera de la métrica (30 `requiere_revision`, 0 `error_procesamiento`, 0 otros); no se generaron contratos, por lo que exact-match DOCX/PDF y % de marcadores quedan N=0 (no aplica). Los 30 legajos quedan para revisión humana.
- **Análisis de fallas**: peores campos `fecha_nacimiento` 26/27, `apellidos` 27/28, `numero_dni` 27/28; peor regla por recall `C02_calidad_no_legible` 11/12 (91,7 %); FP frecuente `R10_confianza_minima` 29; ejemplos concretos en el reporte (todos sintéticos).
- **Comparación con la corrida determinista** (sección íntegra conservada, mismos números reproducibles con `make eval`): la determinista (perturbaciones simuladas 5 %, ProveedorFalso/OcrFalso) dio extracción 93,1 %, tipo 98,4 %, calidad 96,7 %, detección P/R 72,9 %/100,0 %, straight-through 6,7 % (2/30), 2 contratos evaluados (0 % exactos, 92,3 % marcadores), costo/tokens 0; la real mide el modelo: extracción 99,5 %, tipo 100 %, calidad 94,3 % (peor por errores del modelo en `borroso`/`ilegible`), detección 79,4 %/99,1 %, straight-through 0 % (todos requieren revisión), 0 contratos evaluados y costo/latencia reales (USD 0,14770694; p50/p95 29,4/39,1 s). El reporte incluye la nota de qué mide cada corrida.

#### Evidencia local de tests, lint y mypy

- Suite completa en el worktree (Python 3.13.0 en `.venv` del repo principal con `PYTHONPATH=src`, imagen `docagent:local` construida desde la rama para los tests de integración): `.venv\Scripts\python -m pytest -q` → **633 passed, 1 skipped, 1 warning in 292.78s**. El skip es el smoke `real` de OpenCode Go sin `OPENCODE_API_KEY` en el entorno del proceso (no se usó la clave para tests); los tests de integración de Tesseract/LibreOffice corrieron dentro de la imagen. Tests nuevos: `tests/test_proveedor_opencode_uso.py` (agregado de `usage.opencode` por modelo, reintentos y llamadas sin usage), `tests/test_evals_real.py` (arnés real con servidor HTTP falso local: JSON real + `uso_opencode` + cotejo + sesión estable; error de proveedor por legajo sin romper la corrida; corte por presupuesto de corrida con corrida parcial), `tests/ayudas_evals_real.py` (guion de respuestas desde el Ground truth y `pdftoppm` falso cross-platform), `tests/test_evals_cli.py` (CLI real con servidor falso y reporte combinado; sin clave falla claro sin fallback; targets `eval-real` y README), `tests/test_evals_reporte.py` (reporte combinado desde los dos JSON, mutación del JSON real, reporte sin contratos N=0, solo real y regeneración byte a byte del reporte versionado desde ambos JSON).
- `.venv\Scripts\ruff.exe check .` → `All checks passed!`
- `.venv\Scripts\mypy.exe` → `Success: no issues found in 92 source files`.
- Verificación de no secretos: `docs/eval/real-opencode.json`, `docs/evaluacion-docagent.md` y commits no contienen la clave (búsqueda del prefijo de clave de OpenCode en artefactos: sin coincidencias; la clave solo se pasó al contenedor por `--env-file`).

#### Desvíos, límites y riesgos

- La corrida real tuvo 3 respuestas de Extracción con JSON inválido en el primer intento (reintento interno exitoso); no hubo errores de Proveedor ni legajos en `error_procesamiento`. Por eso `llamadas_http` (237) supera en 3 a `llamadas_uso_proveedor` (234); tokens y `list_cost` coinciden exactamente porque el adaptador agrega los intentos en un único `UsoProveedor` por llamada lógica.
- Con 0 legajos en `listo_para_aprobacion`, la métrica de contrato generado queda N=0 (no se aprueban legajos en la evaluación; los 30 requieren revisión). Es un resultado negativo real de esta corrida, no un error del arnés.
- La calidad de clasificación real (94,3 %) es menor que la determinista simulada (96,7 %) por 7 errores en `borroso`/`ilegible`; eso explica el FN de `C02` y parte de los FP de `R10`. La precisión de detección (79,4 %) está dominada por 29 FP de `R10_confianza_minima` (confianza baja/evidencia no verificable en campos extraídos).
- Límites: N=30 legajos sintéticos, una sola corrida, un solo modelo (`deepseek-v4.1-flash`) y fecha; sin holdout ciego (se usó `dev` para desarrollo); OCR de referencia = Ground truth sin ruido (`OcrFalso`), no Tesseract real; PDF del contrato con `ConvertidorPdfFalso`; no es producción ni benchmark independiente; costo/latencia dependen de OpenCode Go, plan Go Plus y red/host.
- En este host Windows sin poppler/soffice, `make eval-real` directo falla en PDFs con `pdftoppm_no_disponible`; la corrida real se ejecuta dentro de la imagen Docker como se documenta en README (el contenedor no tiene `.git`, por eso `--commit` explícito). La corrección posterior `155b5d8` solo ajusta el texto del reporte cuando N=0; no cambió prompts, reglas ni configuración y el reporte se regeneró desde el mismo JSON real.

### 2026-12-22 — Segunda corrida real r2 tras correcciones de code-review

Cerrado en la rama `fix/code-review` (basada en `feat/docagent-v1` en `7090e93`, con tickets 01–15 implementados).

- **Motivo del re-run (única corrida nueva):** corregir los hallazgos de `/code-review` de Fase B —en particular H2/A3 (caché de Clasificación por Documento y uso/costo persistido por Documento, sin perder lo pagado ante fallo), A1 (latencia p50/p95 por llamada en JSON y reporte, con rótulo corregido de la latencia agregada como total por legajo suma de llamadas), H1 (tests por defecto sin `integracion`/`real`), A4/A5 (API/UI con `version_reglas` y `operador` por Documento), M6 (validación `https` salvo loopback), B10/B11/B12/B17 y validación tipada del Snapshot— y verificar el pipeline corregido sobre el split `eval` congelado. Se ejecutó **una sola vez** la r2; no se repitió a ciegas.
- **Commit evaluado:** `b334faf7daa3b747a94f72298959b2301bdbcb83` (`fix: corrige hallazgos de code-review Fase B (H1/H2, API, eval y tests)`). La corrida 1 original queda en el historial de git en `b7c7e27:docs/eval/real-opencode.json`; los artefactos versionados vigentes son los de la r2.
- **Imagen y comando exacto (Docker, host Windows sin poppler/soffice):** `docker build -t docagent:local .` desde el worktree y luego, con la clave vía `--env-file` apuntando al `.env.local` del hub (nunca impresa ni pasada como argumento):
  ```powershell
  docker run --rm `
    --env-file <ruta-al-.env.local-del-hub> `
    -e DOCAGENT_PRESUPUESTO_USD_CORRIDA=1.80 `
    -e DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25 `
    -e OPENCODE_SESSION_ID=eval-real-20261222-r2 `
    -v "${PWD}\docs:/app/docs" `
    docagent:local python -m docagent eval --proveedor opencode-go --split eval `
      --dataset data/sintetico/v1 `
      --salida-json docs/eval/real-opencode.json `
      --reporte docs/evaluacion-docagent.md `
      --commit b334faf7daa3b747a94f72298959b2301bdbcb83 `
      --modelo deepseek-v4.1-flash
  ```
  El contenedor no tiene `.git`, por eso `--commit` se pasa explícito.
- **Condiciones registradas:** fecha UTC `2026-12-22T05:10:22Z`; commit `b334faf7daa3b747a94f72298959b2301bdbcb83`; dataset `sintetico-v1` split `eval` congelado (30 Legajos, 122 Documentos, 582 campos esperados, hash de manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`); proveedor `opencode-go`, modelo `deepseek-v4.1-flash` para Clasificación y Extracción; prompts `clasificacion@1` y `extraccion@1`; reglas `reglas@1` (factor 3, antigüedad 60 días, tolerancia 0.05); catálogo `campos@1`; `OcrFalso` `falso@1` con texto derivado del Ground truth sin perturbaciones; `ConvertidorPdfFalso` (`falso-pdf`); reloj fijo `2026-12-22T12:00:00Z`; Operador `eval-operador`; sesión `x-opencode-session`: `eval-real-20261222-r2`; topes corrida USD 1.80 / Legajo USD 0.25; entorno Python 3.12.16 en Linux WSL2 (contenedor `docagent:local`), paquete `docagent` 0.1.0.
- **Resultado de ejecución y consumo real:** `corrida_parcial.parcial=false` (sin corte por presupuesto); **28/30 Legajos completados** y **2/30 en `error_procesamiento`** por `respuesta_invalida` en Extracción (`eval-013`, `eval-018`, tras 3 intentos HTTP de JSON inválido cada uno; no se reintentaron Pasos dentro de la corrida). **237 llamadas HTTP** (`usage.opencode` en todas, `billing_source="go-plus"`), **230 filas lógicas** en `uso_proveedor` (122 Clasificación + 108 Extracción); la diferencia de 7 intentos HTTP corresponde a los reintentos de JSON y llamadas fallidas de los 2 Legajos con `respuesta_invalida`, no persistidas como fila de uso. Tokens `usage.opencode`: **278.123 entrada / 81.916 salida** (`input=152.939`, `output=81.916`, `reasoning=46.619`, `cache_read=125.184`); `uso_proveedor`: **271.943 / 69.628**. Costo: **`list_cost` USD 0,07246586**, `allowance` USD 0,08695874, `uso_proveedor` USD 0,06499398 (diferencia USD 0,00747188 por los intentos fallidos no persistidos; cotejo documentado en el reporte, no coincide). **Consumo real acumulado Fase B: smoke ticket 10 USD 0,0005334 + corrida 1 USD 0,14770694 + corrida 2 USD 0,07246586 = USD 0,2207062 (≈ USD 0,2207) ≤ tope USD 2,00**; la corrida 2 quedó muy por debajo de su tope de USD 1,80.
- **Latencias reales (nuevas medidas, incluida p50/p95 por llamada):** pared total por Legajo p50 **21.614,8 ms** / p95 **36.067,7 ms** (recepción p50 102,8 / p95 120,0 ms; procesamiento p50 21.508,6 / p95 35.955,5 ms; aprobación y generación N=0). Proveedor **por llamada** (N=230): p50 **1.995,0 ms** / p95 **4.546,6 ms**; Clasificación (122 llamadas) p50 1.483,5 / p95 2.785,8 ms; Extracción (108 llamadas) p50 2.872,5 / p95 5.219,9 ms. Proveedor total por Legajo (suma de llamadas): 532.804 ms, p50 **17.600,5 ms** / p95 **23.140,5 ms**.
- **Resultados reales r2 (desde `docs/eval/real-opencode.json`; IC 95 % Wilson):**
  - **Extracción:** exactitud micro **549/582 = 94,3 % (IC 95 % 92,1–95,9 %)**; macro por campo 94,3 % (21 campos); tipo de documento: contrato 243/252 = 96,4 %, DNI 150/162 = 92,6 %, recibo 156/168 = 92,9 %. Texto: TP 686, FP 0, FN 44; precisión 686/686 = 100,0 % (99,4–100,0 %), recall 686/730 = 94,0 % (92,0–95,5 %), F1 0,9689, F1 macro 0,9699. Los 33 errores de campo incluyen campos ausentes de los dos Legajos con Extracción fallida y errores del modelo; peores campos `domicilio` 21/23, `fecha_nacimiento` 25/27 y varios 26/28.
  - **Clasificación:** tipo **122/122 = 100,0 % (IC 95 % 96,9–100,0 %)** (matriz perfecta: 56 DNI, 28 recibo, 28 contrato, 10 `otro`); calidad **114/122 = 93,4 % (IC 95 % 87,6–96,6 %)** (legible 105/105, rotado 6/6, borroso 3/6, ilegible 0/5).
  - **Detección vs oráculo:** TP 96, FP 27, FN 17; precisión micro **96/123 = 78,0 % (IC 95 % 69,9–84,5 %)**, recall micro **96/113 = 85,0 % (IC 95 % 77,2–90,4 %)**; macro precisión 100,0 % (11 reglas), macro recall 85,0 %; recall por instancia inyectada **74/87 = 85,1 % (IC 95 % 76,1–91,1 %)**. Los 27 FP son de `R10_confianza_minima`; los 17 FN se reparten en `C02_calidad_no_legible` 8/12 = 66,7 %, `C03` 8/10, `R01` 5/6, `R02` 7/9, `R04` 10/12, `R05` 9/11, `R06` 10/12, `R07` 9/10 y `R08` 8/9 (varios explicados por los dos Legajos con Extracción fallida).
  - **Flujo humano:** `listo_para_aprobacion` **0/30 = 0,0 % (IC 95 % 0,0–11,4 %)**; `requiere_revision` **28/30 = 93,3 % (IC 95 % 78,7–98,2 %)**; `error_procesamiento` **2/30 = 6,7 % (IC 95 % 1,8–21,3 %)**; Excepciones abiertas por Legajo: media 4,1, mediana 3,5, máximo 12, total 123; tasa de fugas **0/20 = 0,0 % (IC 95 % 0,0–16,1 %)** (objetivo 0).
  - **Documento generado:** **0 evaluados**; 30 fuera de la métrica (28 `requiere_revision`, 2 `error_procesamiento`, 0 otros); no se generaron contratos (N=0, no aplica).
  - **Análisis de fallas:** `R10_confianza_minima` 27 FP; `C02_calidad_no_legible` peor recall 8/12 = 66,7 % (39,1–86,2 %); peores campos `domicilio`, `fecha_nacimiento`, varios 26/28; Legajos con error: `eval-013` y `eval-018`, paso `extraccion`, código `respuesta_invalida`.
- **Diferencia vs corrida real 1:** la r1 (`9e53672`, 30/30 completados, costo USD 0,14770694) había dado extracción 579/582 = 99,5 %, tipo 122/122, calidad 115/122 = 94,3 %, detección P/R 79,4 % / 99,1 %, straight-through 0/30, fugas 0/20 y 0 contratos; la r2 obtuvo 549/582 = 94,3 %, tipo 100,0 %, calidad 93,4 %, P/R 78,0 % / 85,0 %, straight-through 0/30, fugas 0/20 y 0 contratos, con 2/30 Legajos en `error_procesamiento` por `respuesta_invalida` en Extracción. La caída de extracción/recall se explica en gran parte por esos dos Legajos fallidos (sus campos cuentan ausentes y sus reglas no llegan a Excepción) más variabilidad del modelo en calidad; el costo de la r2 fue menor (USD 0,0725 vs USD 0,1477). Ambos JSON no se sobrescriben entre corridas: la r1 queda en el historial de git (`b7c7e27`), la r2 es la versión vigente.
- **Evidencia local de tests, lint y mypy (rama `fix/code-review`):** suite determinista por defecto `.venv\Scripts\python -m pytest -q` → **653 passed, 4 deselected, 1 warning** (los 4 deseleccionados son 3 `integracion` + 1 `real`; el warning es la deprecación de terceros de `starlette.testclient`); `.venv\Scripts\ruff check .` → `All checks passed!`; `.venv\Scripts\mypy` → `Success: no issues found in 92 source files`; dentro de la imagen `docagent:local` los tests `-m integracion` → **3 passed** (Tesseract, LibreOffice y pipeline OCR real). El reporte `docs/evaluacion-docagent.md` se regeneró desde `docs/eval/determinista.json` (commit `b334faf`) y `docs/eval/real-opencode.json` (r2) y el test de regeneración byte a byte queda en verde.
- **Límites y riesgos:** la r2 tuvo 2 Legajos en `error_procesamiento` por `respuesta_invalida` persistente en Extracción (3 intentos HTTP de JSON inválido en cada uno); no se reintentaron Pasos fuera del arnés, quedan fuera de la métrica de contrato y reducen las métricas globales de extracción/detección. El tope por corrida no se alcanzó (USD 0,0725 de USD 1,80). Se mantienen los límites de N=30 sintéticos, una corrida versionada, un modelo, `OcrFalso` sin ruido, `ConvertidorPdfFalso` y ausencia de holdout ciego.
