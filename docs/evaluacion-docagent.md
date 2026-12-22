# Evaluación de DocAgent

> Archivo generado por `docagent eval` desde los JSON crudos `docs/eval/determinista.json` y `docs/eval/real-opencode.json`; no editar a mano. Dataset sintético: todos los legajos, ids y valores son ficticios y sin PII real.

## Qué mide cada corrida

- **Corrida determinista (`ProveedorFalso` + `OcrFalso` + simulador):** mide el pipeline, las reglas, el arnés y la reproducibilidad con perturbaciones sembradas declaradas; no mide la calidad de un LLM.
- **Corrida real (OpenCode Go + `OcrFalso` con texto derivado del Ground truth sin perturbaciones):** mide el modelo real y el pipeline completo sobre el split `eval` congelado; es una sola corrida con N=30, datos sintéticos y OCR de referencia sin ruido.

## Corrida determinista — ProveedorFalso

Corrida determinista del split `eval` con ProveedorFalso, OcrFalso y ConvertidorPdfFalso, sin red ni clave. Mide el pipeline real (Recepción → Clasificación → Extracción → Verificación → Aprobación sintética → Generación) sobre el dataset versionado; sus números son reproducibles con `make eval`.

## Resumen de resultados

Todas las proporciones informan N e intervalo de confianza Wilson del 95 % (z = 1.959964). Las medias macro son promedios de proporciones y no llevan IC; se indica su N. Los valores se leen del JSON crudo versionado.

N legajos evaluados: 30. Condiciones completas en la sección siguiente.

| Métrica | Resultado (IC 95 % Wilson) | N | Condiciones / definición |
|---|---|---|---|
| Exactitud por campo (micro) | 542/582 = 93.1 % (IC 95 % 90.8–94.9 %) | 582 | todos los campos esperados del Ground truth |
| Exactitud por campo (macro) | 93.1 % (media macro de 21 campos, sin IC) | 21 | media de exactitudes por campo con N>0 |
| Precisión de tokens de texto (micro) | 719/729 = 98.6 % (IC 95 % 97.5–99.3 %) | 729 | tokens normalizados de campos de texto |
| Recall de tokens de texto (micro) | 719/730 = 98.5 % (IC 95 % 97.3–99.2 %) | 730 | tokens normalizados de campos de texto |
| F1 de tokens de texto (micro) | 0.9856 (armónico de P y R de tokens) | 219 | campos de texto evaluados |
| F1 de tokens de texto (macro) | 0.9813 (media macro de 8 campos, sin IC) | 8 | media de F1 por campo de texto |
| Exactitud de clasificación (tipo) | 120/122 = 98.4 % (IC 95 % 94.2–99.5 %) | 122 | documentos del split (4 clases) |
| Exactitud de calidad | 118/122 = 96.7 % (IC 95 % 91.9–98.7 %) | 122 | documentos del split (4 clases) |
| Precisión de detección de inconsistencias (micro) | 113/155 = 72.9 % (IC 95 % 65.4–79.3 %) | 155 | pares (legajo, regla) emitidos como Excepción abierta |
| Recall de detección de inconsistencias (micro) | 113/113 = 100.0 % (IC 95 % 96.7–100.0 %) | 113 | pares (legajo, regla) del oráculo |
| Precisión de detección (macro) | 89.9 % (media macro de 11 reglas, sin IC) | 11 | reglas con al menos un positivo del oráculo |
| Recall de detección (macro) | 100.0 % (media macro de 11 reglas, sin IC) | 11 | reglas con al menos un positivo del oráculo |
| Recall por instancia inyectada | 87/87 = 100.0 % (IC 95 % 95.8–100.0 %) | 87 | pares (legajo, regla) de inconsistencias_inyectadas |
| Tasa straight-through (listo_para_aprobacion) | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) | 30 | legajos evaluados; estado tras POST /procesar |
| Tasa de requiere_revision | 28/30 = 93.3 % (IC 95 % 78.7–98.2 %) | 30 | legajos con al menos una Excepción abierta |
| Tasa de error_procesamiento | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) | 30 | legajos con un Paso fallido |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | legajos con Hallazgos no conformes del oráculo que terminan en listo_para_aprobacion |
| Contrato generado — texto DOCX exact-match | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | 2 | legajos en listo_para_aprobacion aprobados y generados |
| Contrato generado — texto PDF exact-match | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | 2 | golden derivado de contrato_locacion@1 + Ground truth |
| Contrato generado — campos correctos (DOCX) | 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | 26 | marcadores correctos sobre el total evaluado |
| Contrato generado — campos correctos (PDF) | 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | 26 | marcadores correctos sobre el total evaluado |
| Costo estimado del Proveedor (total) | USD 0.00 — con ProveedorFalso no aplica (uso simbólico) | 30 | legajos evaluados; tokens de entrada/salida = 0 |
| Latencia de pared total por legajo (p50 / p95) | 725.3 / 1064.2 ms | 30 | overhead propio del pipeline y arnés; no determinista |
| Latencia del Proveedor por llamada (p50 / p95) | 0.0 / 0.0 ms | 233 | uso simbólico del ProveedorFalso (0 ms por llamada) |

## Condiciones

- **Fecha de la corrida**: `2026-12-22T05:08:13Z`.
- **Commit evaluado**: `b334faf7daa3b747a94f72298959b2301bdbcb83`.
- **Tipo de corrida**: `determinista` (sin red ni clave; ProveedorFalso + OcrFalso + ConvertidorPdfFalso).
- **Proveedor**: `falso` — modelos `falso` (clasificación) y `falso` (extracción).
- **Motor OCR**: `falso@1`; **convertidor PDF**: `falso-pdf`.
- **Versiones de prompts**: `clasificacion` = `clasificacion@1`, `extraccion` = `extraccion@1`.
- **Catálogo de campos**: `campos@1`.
- **Reglas**: `reglas@1` — factor de ingreso mínimo `3`, antigüedad máxima del recibo `60` días, tolerancia entre ingreso declarado y recibo `0.05`.
- **Reloj fijo de evaluación**: `2026-12-22T12:00:00Z` (fecha de emisión del contrato y de referencia usada por el pipeline en la corrida).
- **Operador sintético de evaluación**: `eval-operador`.
- **Dataset**: `data/sintetico/v1` — versión `sintetico-v1`, split `eval`, hash del manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`.
- **Simulador**: versión `simulador@1`, semilla `20261222`, `tasa_error_clasificacion` = 0.05, `tasa_campo_omitido` = 0.05, `tasa_valor_erroneo` = 0.05, `tasa_error_ocr` = 0.05.
- **Entorno**: Python `3.13.0`, `Windows-11-10.0.26300-SP0`, paquete `docagent` `0.1.0`.

Perturbaciones sembradas aplicadas por el simulador: `campo_omitido` 33, `clasificacion_calidad` 4, `clasificacion_confianza_baja` 0, `clasificacion_tipo` 2, `error_ocr` 34, `valor_erroneo` 32.

## Composición del dataset

- Legajos: **30** (limpios 10, con inconsistencias inyectadas 20).
- Documentos: **122**; PDFs escaneados sin capa de texto: 11.
- Entradas de `inconsistencias_inyectadas`: 92; pares únicos `(legajo, regla)`: **87**.
- Campos esperados del Ground truth (todos los documentos del paquete, incluidos opcionales presentes): **582**.

Documentos por tipo y calidad:

| Tipo de documento | Documentos |
|---|---|
| `contrato_alquiler` | 28 |
| `dni` | 56 |
| `otro` | 10 |
| `recibo_sueldo` | 28 |

| Calidad | Documentos |
|---|---|
| `borroso` | 6 |
| `ilegible` | 5 |
| `legible` | 105 |
| `rotado` | 6 |

Pares inyectados únicos `(legajo, regla)` por regla:

| Regla | Pares (legajo, regla) |
|---|---|
| `C02_calidad_no_legible` | 12 |
| `C03_documento_fuera_de_paquete` | 10 |
| `R01_paquete_completo` | 6 |
| `R02_cuil_valido` | 7 |
| `R03_cuil_dni_coherente` | 7 |
| `R04_nombre_coherente` | 6 |
| `R05_ingreso_declarado_vs_recibo` | 7 |
| `R06_ingreso_minimo` | 8 |
| `R07_fechas_contrato` | 8 |
| `R08_dni_vigente` | 7 |
| `R09_recibo_vigente` | 9 |

Campos esperados por tipo de documento:

| Tipo de documento | Campos esperados |
|---|---|
| `contrato_alquiler` | 252 |
| `dni` | 162 |
| `recibo_sueldo` | 168 |

## Oráculo

Oráculo por legajo = Hallazgos no conformes (`discrepancia` o `no_verificable`) que el Verificador puro produce con `ConfigReglas()` por defecto sobre los documentos y campos del Ground truth (confianza alta, sin waivers).

- Legajos limpios sin Hallazgos no conformes del oráculo: **10** de 10.
- Pares `(legajo, regla)` del oráculo: **113** = 87 inyectados + 26 `no_verificable` derivados.
- Las `discrepancias` del oráculo igualan exactamente las `inconsistencias_inyectadas` de cada legajo: **True**.
- Los `no_verificable` derivados aparecen en legajos con `R01_paquete_completo` (falta un documento del paquete): reglas que dependen de ese documento también son no conformes y generan Excepción según la spec.

| Regla | Pares del oráculo | Discrepancias | No verificables | Inyectadas |
|---|---|---|---|---|
| `C01_clasificacion_dudosa` | 0 | 0 | 0 | 0 |
| `C02_calidad_no_legible` | 12 | 12 | 0 | 12 |
| `C03_documento_fuera_de_paquete` | 10 | 10 | 0 | 10 |
| `R01_paquete_completo` | 6 | 6 | 0 | 6 |
| `R02_cuil_valido` | 9 | 7 | 2 | 7 |
| `R03_cuil_dni_coherente` | 11 | 7 | 4 | 7 |
| `R04_nombre_coherente` | 12 | 6 | 6 | 6 |
| `R05_ingreso_declarado_vs_recibo` | 11 | 7 | 4 | 7 |
| `R06_ingreso_minimo` | 12 | 8 | 4 | 8 |
| `R07_fechas_contrato` | 10 | 8 | 2 | 8 |
| `R08_dni_vigente` | 9 | 7 | 2 | 7 |
| `R09_recibo_vigente` | 11 | 9 | 2 | 9 |
| `R10_confianza_minima` | 0 | 0 | 0 | 0 |
| `R11_campo_requerido_faltante` | 0 | 0 | 0 | 0 |

## Exactitud por campo

Definiciones: campos de valor exacto (fechas, montos, documentos, CUIL, moneda) por igualdad canónica; campos de texto (nombres, domicilios, empleador) por igualdad tras normalizar minúsculas, sin acentos y con espacios colapsados, más F1 de tokens normalizados (multiconjunto; precisión/recall de tokens). Un campo ausente o de un documento mal clasificado cuenta como error. Global micro = aciertos / campos esperados; macro = media de las exactitudes por campo con N>0.

- Exactitud global micro: **542/582 = 93.1 % (IC 95 % 90.8–94.9 %)**.
- Exactitud global macro (por campo): **93.1 % (media macro de 21 campos, sin IC)**.
- Exactitud global macro (por tipo de documento): **93.0 % (media macro de 3 tipos, sin IC)**.
- Tokens de texto: TP=719, FP=10, FN=11; precisión micro **719/729 = 98.6 % (IC 95 % 97.5–99.3 %)**; recall micro **719/730 = 98.5 % (IC 95 % 97.3–99.2 %)**; F1 micro **0.9856**; F1 macro **0.9813 (media macro de 8 campos, sin IC)**.

### Por tipo de documento

| Tipo de documento | N | Aciertos | Exactitud (IC 95 %) | Precisión tokens (IC 95 %) | Recall tokens (IC 95 %) | F1 tokens |
|---|---|---|---|---|---|---|
| `contrato_alquiler` | 252 | 236 | 236/252 = 93.7 % (IC 95 % 89.9–96.1 %) | 314/319 = 98.4 % (IC 95 % 96.4–99.3 %) | 314/315 = 99.7 % (IC 95 % 98.2–99.9 %) | 0.9905 |
| `dni` | 162 | 147 | 147/162 = 90.7 % (IC 95 % 85.3–94.3 %) | 192/194 = 99.0 % (IC 95 % 96.3–99.7 %) | 192/202 = 95.0 % (IC 95 % 91.1–97.3 %) | 0.9697 |
| `recibo_sueldo` | 168 | 159 | 159/168 = 94.6 % (IC 95 % 90.1–97.2 %) | 213/216 = 98.6 % (IC 95 % 96.0–99.5 %) | 213/213 = 100.0 % (IC 95 % 98.2–100.0 %) | 0.9930 |

### Por campo

| Campo | Tipo de documento | Categoría | N | Aciertos | Exactitud (IC 95 %) | F1 tokens |
|---|---|---|---|---|---|---|
| `apellidos` | `dni` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9643 |
| `domicilio` | `dni` | texto | 23 | 21 | 21/23 = 91.3 % (IC 95 % 73.2–97.6 %) | 0.9704 |
| `empleador` | `recibo_sueldo` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9967 |
| `fecha_emision` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `fecha_fin` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `fecha_firma` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `fecha_ingreso` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `fecha_inicio` | `contrato_alquiler` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `fecha_nacimiento` | `dni` | exacto | 27 | 25 | 25/27 = 92.6 % (IC 95 % 76.6–97.9 %) | — |
| `fecha_vencimiento` | `dni` | exacto | 28 | 23 | 23/28 = 82.1 % (IC 95 % 64.4–92.1 %) | — |
| `ingreso_declarado` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `ingreso_neto` | `recibo_sueldo` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `inmueble_domicilio` | `contrato_alquiler` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9948 |
| `locador_nombre` | `contrato_alquiler` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9916 |
| `locatario_nombre` | `contrato_alquiler` | texto | 28 | 25 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) | 0.9771 |
| `moneda` | `contrato_alquiler` | exacto | 28 | 25 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) | — |
| `monto_alquiler` | `contrato_alquiler` | exacto | 28 | 25 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) | — |
| `nombres` | `dni` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9714 |
| `numero_dni` | `dni` | exacto | 28 | 25 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) | — |
| `trabajador_cuil` | `recibo_sueldo` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `trabajador_nombre` | `recibo_sueldo` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9841 |

### F1 de tokens por campo de texto

| Campo | TP | FP | FN | Precisión tokens (IC 95 %) | Recall tokens (IC 95 %) | F1 |
|---|---|---|---|---|---|---|
| `apellidos` | 27 | 1 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9643 |
| `domicilio` | 131 | 1 | 7 | 131/132 = 99.2 % (IC 95 % 95.8–99.9 %) | 131/138 = 94.9 % (IC 95 % 89.9–97.5 %) | 0.9704 |
| `empleador` | 151 | 1 | 0 | 151/152 = 99.3 % (IC 95 % 96.4–99.9 %) | 151/151 = 100.0 % (IC 95 % 97.5–100.0 %) | 0.9967 |
| `inmueble_domicilio` | 191 | 1 | 1 | 191/192 = 99.5 % (IC 95 % 97.1–99.9 %) | 191/192 = 99.5 % (IC 95 % 97.1–99.9 %) | 0.9948 |
| `locador_nombre` | 59 | 1 | 0 | 59/60 = 98.3 % (IC 95 % 91.1–99.7 %) | 59/59 = 100.0 % (IC 95 % 93.9–100.0 %) | 0.9916 |
| `locatario_nombre` | 64 | 3 | 0 | 64/67 = 95.5 % (IC 95 % 87.6–98.5 %) | 64/64 = 100.0 % (IC 95 % 94.3–100.0 %) | 0.9771 |
| `nombres` | 34 | 0 | 2 | 34/34 = 100.0 % (IC 95 % 89.8–100.0 %) | 34/36 = 94.4 % (IC 95 % 81.9–98.5 %) | 0.9714 |
| `trabajador_nombre` | 62 | 2 | 0 | 62/64 = 96.9 % (IC 95 % 89.3–99.1 %) | 62/62 = 100.0 % (IC 95 % 94.2–100.0 %) | 0.9841 |

## Clasificación y calidad

Documentos evaluados: **122**.

- Accuracy de **tipo** (4 clases): **120/122 = 98.4 % (IC 95 % 94.2–99.5 %)**.
- Accuracy de **calidad** (4 clases): **118/122 = 96.7 % (IC 95 % 91.9–98.7 %)**.

**Matriz de confusión de tipo** (filas = esperado, columnas = predicho por el pipeline):

| Esperado \ Predicho | `dni` | `recibo_sueldo` | `contrato_alquiler` | `otro` |
|---|---|---|---|---|
| `dni` | 54 | 1 | 0 | 1 |
| `recibo_sueldo` | 0 | 28 | 0 | 0 |
| `contrato_alquiler` | 0 | 0 | 28 | 0 |
| `otro` | 0 | 0 | 0 | 10 |

Documentos sin clasificar (predicho ausente): 0.

**Matriz de confusión de calidad** (filas = esperado, columnas = predicho por el pipeline):

| Esperado \ Predicho | `legible` | `rotado` | `borroso` | `ilegible` |
|---|---|---|---|---|
| `legible` | 101 | 0 | 2 | 2 |
| `rotado` | 0 | 6 | 0 | 0 |
| `borroso` | 0 | 0 | 6 | 0 |
| `ilegible` | 0 | 0 | 0 | 5 |

Documentos sin clasificar (predicho ausente): 0.

## Detección de inconsistencias

Se compara por `(legajo, regla)` el conjunto de reglas con Excepción abierta emitida por el pipeline (último intento de Verificación del detalle) contra el oráculo del Ground truth: TP, FP y FN. Recall por instancia inyectada = pares únicos `(legajo, regla)` de `inconsistencias_inyectadas` con Excepción abierta de esa regla.

- Global micro: TP=113, FP=42, FN=0; precisión **113/155 = 72.9 % (IC 95 % 65.4–79.3 %)**; recall **113/113 = 100.0 % (IC 95 % 96.7–100.0 %)**.
- Global macro precisión: **89.9 % (media macro de 11 reglas, sin IC)**; macro recall: **100.0 % (media macro de 11 reglas, sin IC)**.
- El macro se calcula solo sobre reglas con al menos un positivo del oráculo: `R01_paquete_completo`, `R02_cuil_valido`, `R03_cuil_dni_coherente`, `R04_nombre_coherente`, `R05_ingreso_declarado_vs_recibo`, `R06_ingreso_minimo`, `R07_fechas_contrato`, `R08_dni_vigente`, `R09_recibo_vigente`, `C02_calidad_no_legible`, `C03_documento_fuera_de_paquete`. En el macro, una regla con positivos del oráculo y ninguna Excepción emitida cuenta precisión 0; las reglas sin positivos del oráculo no entran en el macro (sus FP sí suman al micro y se muestran en la tabla).
- Recall por instancia inyectada: **87/87 = 100.0 % (IC 95 % 95.8–100.0 %)** (87/87 pares).

| Regla | Positivos oráculo (N) | Emitidas (N) | TP | FP | FN | Precisión (IC 95 %) | Recall (IC 95 %) | Recall instancias inyectadas (IC 95 %) | Detectadas / inyectadas |
|---|---|---|---|---|---|---|---|---|---|
| `C01_clasificacion_dudosa` | 0 | 0 | 0 | 0 | 0 | — (N=0) | — (N=0) | — (N=0) | 0/0 |
| `C02_calidad_no_legible` | 12 | 14 | 12 | 2 | 0 | 12/14 = 85.7 % (IC 95 % 60.1–96.0 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) | 12/12 |
| `C03_documento_fuera_de_paquete` | 10 | 11 | 10 | 1 | 0 | 10/11 = 90.9 % (IC 95 % 62.3–98.4 %) | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/10 |
| `R01_paquete_completo` | 6 | 7 | 6 | 1 | 0 | 6/7 = 85.7 % (IC 95 % 48.7–97.4 %) | 6/6 = 100.0 % (IC 95 % 61.0–100.0 %) | 6/6 = 100.0 % (IC 95 % 61.0–100.0 %) | 6/6 |
| `R02_cuil_valido` | 9 | 9 | 9 | 0 | 0 | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/7 |
| `R03_cuil_dni_coherente` | 11 | 13 | 11 | 2 | 0 | 11/13 = 84.6 % (IC 95 % 57.8–95.7 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/7 |
| `R04_nombre_coherente` | 12 | 18 | 12 | 6 | 0 | 12/18 = 66.7 % (IC 95 % 43.7–83.7 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) | 6/6 = 100.0 % (IC 95 % 61.0–100.0 %) | 6/6 |
| `R05_ingreso_declarado_vs_recibo` | 11 | 11 | 11 | 0 | 0 | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/7 |
| `R06_ingreso_minimo` | 12 | 14 | 12 | 2 | 0 | 12/14 = 85.7 % (IC 95 % 60.1–96.0 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/8 |
| `R07_fechas_contrato` | 10 | 10 | 10 | 0 | 0 | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/8 |
| `R08_dni_vigente` | 9 | 10 | 9 | 1 | 0 | 9/10 = 90.0 % (IC 95 % 59.6–98.2 %) | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/7 |
| `R09_recibo_vigente` | 11 | 11 | 11 | 0 | 0 | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/9 |
| `R10_confianza_minima` | 0 | 25 | 0 | 25 | 0 | 0/25 = 0.0 % (IC 95 % 0.0–13.3 %) | — (N=0) | — (N=0) | 0/0 |
| `R11_campo_requerido_faltante` | 0 | 2 | 0 | 2 | 0 | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | — (N=0) | — (N=0) | 0/0 |

## Flujo humano: straight-through, revisión y fugas

Estados tras `POST /procesar` (antes de la aprobación sintética de evaluación):

| Estado | Legajos | Proporción (IC 95 % Wilson) |
|---|---|---|
| `listo_para_aprobacion` | 2 | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) |
| `requiere_revision` | 28 | 28/30 = 93.3 % (IC 95 % 78.7–98.2 %) |
| `error_procesamiento` | 0 | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) |

- Tasa straight-through (`listo_para_aprobacion`): **2/30 = 6.7 % (IC 95 % 1.8–21.3 %)**.
- Excepciones abiertas por legajo: media **5.167**, mediana **5.0**, máximo **12**, total **155** en 30 legajos.
- Distribución de cantidad de Excepciones abiertas por legajo: 0 excepción(es): 2 legajo(s), 1 excepción(es): 4 legajo(s), 2 excepción(es): 3 legajo(s), 3 excepción(es): 2 legajo(s), 4 excepción(es): 3 legajo(s), 5 excepción(es): 2 legajo(s), 6 excepción(es): 3 legajo(s), 7 excepción(es): 2 legajo(s), 8 excepción(es): 3 legajo(s), 9 excepción(es): 2 legajo(s), 10 excepción(es): 2 legajo(s), 11 excepción(es): 1 legajo(s), 12 excepción(es): 1 legajo(s).
- Proporción de inconsistencias inyectadas que llegan a Excepción: **87/87 = 100.0 % (IC 95 % 95.8–100.0 %)**.
- **Tasa de fugas** = legajos con Hallazgos no conformes del oráculo que terminan en `listo_para_aprobacion`: **0/20 = 0.0 % (IC 95 % 0.0–16.1 %)** (objetivo 0; N = legajos con Hallazgos no conformes del oráculo).
- Legajos con fuga: ninguno.

Excepciones abiertas por regla (solo reglas con al menos una):

| Regla | Legajos con Excepción | Total de Excepciones |
|---|---|---|
| `C02_calidad_no_legible` | 14 | 14 |
| `C03_documento_fuera_de_paquete` | 11 | 11 |
| `R01_paquete_completo` | 7 | 7 |
| `R02_cuil_valido` | 9 | 9 |
| `R03_cuil_dni_coherente` | 13 | 13 |
| `R04_nombre_coherente` | 18 | 18 |
| `R05_ingreso_declarado_vs_recibo` | 11 | 11 |
| `R06_ingreso_minimo` | 14 | 14 |
| `R07_fechas_contrato` | 10 | 10 |
| `R08_dni_vigente` | 10 | 10 |
| `R09_recibo_vigente` | 11 | 11 |
| `R10_confianza_minima` | 25 | 25 |
| `R11_campo_requerido_faltante` | 2 | 2 |

## Documento generado

Para cada legajo que termina en `listo_para_aprobacion`, el arnés invoca `POST /aprobar` y `POST /contrato` (Generación real) con el Operador sintético de evaluación y compara el texto normalizado extraído del DOCX (python-docx) y del PDF (pypdf) contra el golden derivado de la plantilla `contrato_locacion@1` y del Ground truth, con fecha de emisión `22/12/2026` (reloj fijo).

- Legajos evaluados con contrato generado: **2**.
- Legajos fuera de esta métrica: **28** (requiere_revision 28, error_procesamiento 0, otros 0). Los legajos que requieren revisión no se aprueban en la evaluación.
- Motivos y legajos fuera de la métrica:
  - `requiere_revision` (28): `eval-001`, `eval-002`, `eval-004`, `eval-005`, `eval-006`, `eval-008`, `eval-009`, `eval-010`, `eval-011`, `eval-012`, `eval-013`, `eval-014`, `eval-015`, `eval-016`, `eval-017`, `eval-018`, `eval-019`, `eval-020`, `eval-021`, `eval-022`, `eval-023`, `eval-024`, `eval-025`, `eval-026`, `eval-027`, `eval-028`, `eval-029`, `eval-030`.

Golden: plantilla `contrato_locacion@1`, 13 marcadores (`locador_nombre`, `locatario_nombre`, `numero_dni`, `inmueble_domicilio`, `monto_alquiler`, `moneda`, `fecha_inicio`, `fecha_fin`, `fecha_firma`, `ingreso_neto`, `empleador`, `ingreso_declarado`, `fecha_emision`).

| Formato | Texto normalizado exact-match al golden (IC 95 %) | Campos/marcadores correctos (IC 95 %) | Campos faltantes (marcador/casos) | Campos con valor incorrecto (marcador/casos) | Tokens de más |
|---|---|---|---|---|---|
| DOCX | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | ninguno | `inmueble_domicilio` (1), `monto_alquiler` (1) | 2 |
| PDF | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | ninguno | `inmueble_domicilio` (1), `monto_alquiler` (1) | 2 |

Contratos generados que difieren del golden:

| Legajo | DOCX exacto | PDF exacto | DOCX faltantes | DOCX incorrectos | DOCX tokens de más | PDF faltantes | PDF incorrectos | PDF tokens de más |
|---|---|---|---|---|---|---|---|---|
| `eval-003` | no | no | ninguno | `monto_alquiler` | `966.000,00` | ninguno | `monto_alquiler` | `966.000,00` |
| `eval-007` | no | no | ninguno | `inmueble_domicilio` | `57,` | ninguno | `inmueble_domicilio` | `57,` |

## Costo y latencia

> Con ProveedorFalso/OcrFalso el uso es simbólico (tokens, costo y latencia del Proveedor = 0): no aplica costo ni latencia de modelo. Lo medido es el overhead de pared del pipeline y del arnés sobre TestClient en el host.

Método de percentil: interpolación lineal tipo 7: h = (n - 1) * p / 100 sobre valores ordenados.

### Latencia de pared por fase (overhead del pipeline y arnés, ms)

Fases medidas por el arnés alrededor de las llamadas HTTP: `recepcion` (POST /api/legajos), `procesamiento` (POST /procesar: Clasificación + Extracción + Verificación), `aprobacion` (POST /aprobar), `generacion` (POST /contrato + descargas DOCX/PDF) y `total` por legajo. No incluye latencia de red ni de modelo; es dependiente del host y no determinista.

| Fase | N | p50 (ms) | p95 (ms) | Total (ms) |
|---|---|---|---|---|
| `recepcion` | 30 | 41.7 | 71.7 | 1385.9 |
| `procesamiento` | 30 | 682.3 | 870.4 | 20939.7 |
| `aprobacion` | 2 | 87.1 | 87.9 | 174.2 |
| `generacion` | 2 | 183.4 | 189.7 | 366.8 |
| `total` | 30 | 725.3 | 1064.2 | 23085.3 |

### Latencia del Proveedor por llamada (desde `uso_proveedor`)

Cada fila de `uso_proveedor` es una llamada lógica (una Clasificación o Extracción por Documento, con sus reintentos internos agregados).

- Llamadas con latencia registrada: **233**; latencia por llamada p50 **0.0 ms**, p95 **0.0 ms**, total **0.0 ms**.

| Paso | Llamadas | p50 por llamada (ms) | p95 por llamada (ms) | Total (ms) |
|---|---|---|---|---|
| `clasificacion` | 122 | 0.0 | 0.0 | 0.0 |
| `extraccion` | 111 | 0.0 | 0.0 | 0.0 |

### Uso del Proveedor por Paso (desde `uso_proveedor` del detalle)

| Paso | Legajos | Llamadas | Tokens entrada | Tokens salida | Costo estimado USD | Latencia Proveedor total por legajo (ms) | p50 por legajo (ms) | p95 por legajo (ms) |
|---|---|---|---|---|---|---|---|---|
| `clasificacion` | 30 | 122 | 0 | 0 | 0.0000 | 0 | 0.0 | 0.0 |
| `extraccion` | 30 | 111 | 0 | 0 | 0.0000 | 0 | 0.0 | 0.0 |

### Totales y distribución por legajo

- Llamadas registradas en `uso_proveedor`: **233** (adaptador ProveedorFalso: 233; adaptador OcrFalso: 111).
- Tokens de entrada: **0**; tokens de salida: **0**; costo estimado: **USD 0.0000**; latencia informada por el Proveedor total por legajo (suma de llamadas): **0 ms**; por llamada p50/p95 **0.0/0.0 ms** (N=233 llamadas).
- Por legajo (N=30): latencia de pared total p50 **725.3 ms**, p95 **1064.2 ms**; llamadas p50 **8.0**, p95 **9.0**; tokens de entrada/salida totales **0/0**; costo total **USD 0.0000**; latencia del Proveedor p50/p95 **0.0/0.0 ms**.

Con ProveedorFalso el costo y la latencia del modelo no aplican (el adaptador informa uso simbólico: 0 tokens de entrada/salida, USD 0 y 0 ms); lo medido en la tabla de fases es el overhead propio del pipeline y del arnés.

## Análisis de fallas

Causas cruzadas con las perturbaciones sembradas del simulador (semilla y tasas en Condiciones). Todos los ids de legajo y valores mostrados son sintéticos del dataset versionado.

### Perturbaciones del simulador

| Tipo de perturbación | Cantidad |
|---|---|
| `campo_omitido` | 33 |
| `clasificacion_calidad` | 4 |
| `clasificacion_confianza_baja` | 0 |
| `clasificacion_tipo` | 2 |
| `error_ocr` | 34 |
| `valor_erroneo` | 32 |
| **Total** | **105** |

### Peores campos (menor exact-match)

| Campo | Tipo de documento | N | Aciertos | Errores | Exactitud (IC 95 %) |
|---|---|---|---|---|---|
| `fecha_vencimiento` | `dni` | 28 | 23 | 5 | 23/28 = 82.1 % (IC 95 % 64.4–92.1 %) |
| `locatario_nombre` | `contrato_alquiler` | 28 | 25 | 3 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) |
| `moneda` | `contrato_alquiler` | 28 | 25 | 3 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) |
| `monto_alquiler` | `contrato_alquiler` | 28 | 25 | 3 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) |
| `numero_dni` | `dni` | 28 | 25 | 3 | 25/28 = 89.3 % (IC 95 % 72.8–96.3 %) |
| `domicilio` | `dni` | 23 | 21 | 2 | 21/23 = 91.3 % (IC 95 % 73.2–97.6 %) |
| `fecha_nacimiento` | `dni` | 27 | 25 | 2 | 25/27 = 92.6 % (IC 95 % 76.6–97.9 %) |
| `apellidos` | `dni` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_emision` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_ingreso` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_inicio` | `contrato_alquiler` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `trabajador_nombre` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `empleador` | `recibo_sueldo` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `fecha_fin` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `fecha_firma` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `ingreso_declarado` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `ingreso_neto` | `recibo_sueldo` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `inmueble_domicilio` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `locador_nombre` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `nombres` | `dni` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `trabajador_cuil` | `recibo_sueldo` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |

### Peores reglas (menor recall / más FP)

| Regla | TP | FP | FN | Precisión (IC 95 %) | Recall (IC 95 %) |
|---|---|---|---|---|---|
| `R04_nombre_coherente` | 12 | 6 | 0 | 12/18 = 66.7 % (IC 95 % 43.7–83.7 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) |
| `C02_calidad_no_legible` | 12 | 2 | 0 | 12/14 = 85.7 % (IC 95 % 60.1–96.0 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) |
| `R03_cuil_dni_coherente` | 11 | 2 | 0 | 11/13 = 84.6 % (IC 95 % 57.8–95.7 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) |
| `R06_ingreso_minimo` | 12 | 2 | 0 | 12/14 = 85.7 % (IC 95 % 60.1–96.0 %) | 12/12 = 100.0 % (IC 95 % 75.8–100.0 %) |
| `C03_documento_fuera_de_paquete` | 10 | 1 | 0 | 10/11 = 90.9 % (IC 95 % 62.3–98.4 %) | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) |
| `R01_paquete_completo` | 6 | 1 | 0 | 6/7 = 85.7 % (IC 95 % 48.7–97.4 %) | 6/6 = 100.0 % (IC 95 % 61.0–100.0 %) |
| `R08_dni_vigente` | 9 | 1 | 0 | 9/10 = 90.0 % (IC 95 % 59.6–98.2 %) | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) |
| `R10_confianza_minima` | 0 | 25 | 0 | 0/25 = 0.0 % (IC 95 % 0.0–13.3 %) | — (N=0) |
| `R11_campo_requerido_faltante` | 0 | 2 | 0 | 0/2 = 0.0 % (IC 95 % 0.0–65.8 %) | — (N=0) |

### Falsos positivos más frecuentes

| Regla | FP |
|---|---|
| `R10_confianza_minima` | 25 |
| `R04_nombre_coherente` | 6 |
| `C02_calidad_no_legible` | 2 |
| `R03_cuil_dni_coherente` | 2 |
| `R06_ingreso_minimo` | 2 |
| `R11_campo_requerido_faltante` | 2 |
| `C03_documento_fuera_de_paquete` | 1 |
| `R01_paquete_completo` | 1 |
| `R08_dni_vigente` | 1 |

### Ejemplos de errores en campos

Mostrando 20 de 40 errores de campo.

| Legajo | Documento | Campo | Esperado (GT) | Obtenido (pipeline) | Confianza / origen / causa | Causa simulada |
|---|---|---|---|---|---|---|
| `eval-002` | `contrato` | `fecha_fin` | 2028-04-09 | 2028-04-10 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_fin: valor 2028-04-09 -> 2028-04-10 (evidencia GT conservada) |
| `eval-002` | `contrato` | `fecha_inicio` | 2026-04-10 | 2026-04-11 | baja / proveedor / discrepancia_fuentes | error_ocr: campo fecha_inicio: texto OCR 10 de abril de 2026 -> 20 de abril de 2026; valor_erroneo: campo fecha_inicio: valor 2026-04-10 -> 2026-04-11 (evidencia GT conservada) |
| `eval-002` | `dni_frente` | `numero_dni` | 29262143 | 39262143 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo numero_dni: valor 29262143 -> 39262143 (evidencia GT conservada) |
| `eval-003` | `contrato` | `monto_alquiler` | 866000.00 | 966000.00 | media / ocr / — | campo_omitido: campo monto_alquiler omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr: campo monto_alquiler: texto OCR ARS 866.000,00 -> ARS 966.000,00 |
| `eval-004` | `dni_dorso` | `domicilio` | Calle 9 de Julio 240, Santa Fe | Calle 9 de Julio 240, Santa Fe Equivocado | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo domicilio: valor Calle 9 de Julio 240, Santa Fe -> Calle 9 de Julio 240, Santa Fe Equivocado (evidencia GT conservada) |
| `eval-004` | `recibo` | `trabajador_nombre` | Ibáñez Valentina | Ibáñez Valentina Equivocado | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo trabajador_nombre: valor Ibáñez Valentina -> Ibáñez Valentina Equivocado (evidencia GT conservada) |
| `eval-005` | `contrato` | `locatario_nombre` | Ojeda Sebastián | Ojeda Sebastián Equivocado | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo locatario_nombre: valor Ojeda Sebastián -> Ojeda Sebastián Equivocado (evidencia GT conservada) |
| `eval-005` | `contrato` | `moneda` | ARS | USD | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo moneda: valor ARS -> USD (evidencia GT conservada) |
| `eval-005` | `dni_frente` | `fecha_nacimiento` | 2000-03-20 | 2000-03-21 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_nacimiento: valor 2000-03-20 -> 2000-03-21 (evidencia GT conservada) |
| `eval-006` | `contrato` | `fecha_inicio` | 2026-04-07 | 2026-04-08 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_inicio: valor 2026-04-07 -> 2026-04-08 (evidencia GT conservada) |
| `eval-006` | `recibo` | `empleador` | Alimentos Patagonia Sur S.R.L. | Alimentos Patagonia Sur S.R.L. Equivocado | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo empleador: valor Alimentos Patagonia Sur S.R.L. -> Alimentos Patagonia Sur S.R.L. Equivocado (evidencia GT conservada) |
| `eval-007` | `contrato` | `inmueble_domicilio` | Pasaje Los Álamos 47, Mendoza | Pasaje Los Álamos 57, Mendoza | media / ocr / — | campo_omitido: campo inmueble_domicilio omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr: campo inmueble_domicilio: texto OCR Pasaje Los Álamos 47, Mendoza -> Pasaje Los Álamos 57, Mendoza |
| `eval-008` | `dni_dorso` | `fecha_vencimiento` | 2030-10-17 | 2030-10-18 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_vencimiento: valor 2030-10-17 -> 2030-10-18 (evidencia GT conservada) |
| `eval-009` | `contrato` | `monto_alquiler` | 508000.00 | 508111.11 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo monto_alquiler: valor 508000.00 -> 508111.11 (evidencia GT conservada) |
| `eval-010` | `dni_frente` | `numero_dni` | 38301984 | 48301984 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo numero_dni: valor 38301984 -> 48301984 (evidencia GT conservada) |
| `eval-010` | `recibo` | `fecha_ingreso` | 2024-11-07 | 2024-11-08 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_ingreso: valor 2024-11-07 -> 2024-11-08 (evidencia GT conservada) |
| `eval-012` | `contrato` | `locatario_nombre` | Cáceres Agustina | Cáceres Agustina Equivocado | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo locatario_nombre: valor Cáceres Agustina -> Cáceres Agustina Equivocado (evidencia GT conservada) |
| `eval-014` | `dni_dorso` | `fecha_vencimiento` | 2031-11-30 | 2031-12-01 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_vencimiento: valor 2031-11-30 -> 2031-12-01 (evidencia GT conservada) |
| `eval-014` | `recibo` | `ingreso_neto` | 2265260.00 | 2265371.11 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo ingreso_neto: valor 2265260.00 -> 2265371.11 (evidencia GT conservada) |
| `eval-017` | `recibo` | `fecha_emision` | 2025-12-10 | 2025-12-11 | baja / proveedor / discrepancia_fuentes | valor_erroneo: campo fecha_emision: valor 2025-12-10 -> 2025-12-11 (evidencia GT conservada) |

### Ejemplos de errores de clasificación

| Legajo | Documento | Tipo esperado → obtenido | Calidad esperada → obtenida | Causa |
|---|---|---|---|---|
| `eval-001` | `dni_dorso` | `dni` → `dni` | `legible` → `borroso` | clasificacion_calidad: calidad legible -> borroso |
| `eval-014` | `dni_frente` | `dni` → `dni` | `legible` → `borroso` | clasificacion_calidad: calidad legible -> borroso |
| `eval-019` | `recibo` | `recibo_sueldo` → `recibo_sueldo` | `legible` → `ilegible` | clasificacion_calidad: calidad legible -> ilegible |
| `eval-025` | `dni_frente` | `dni` → `dni` | `legible` → `ilegible` | clasificacion_calidad: calidad legible -> ilegible |
| `eval-026` | `dni_dorso` | `dni` → `otro` | `legible` → `legible` | clasificacion_tipo: tipo dni -> otro |
| `eval-030` | `dni_frente` | `dni` → `recibo_sueldo` | `legible` → `legible` | clasificacion_tipo: tipo dni -> recibo_sueldo |

### Ejemplos de reglas — falsos negativos

Sin casos en esta corrida.

### Ejemplos de reglas — falsos positivos

| Legajo | Regla | Esperado | Obtenido | Causa |
|---|---|---|---|---|
| `eval-001` | `C02_calidad_no_legible` | sin Hallazgo no conforme del oráculo | Excepción abierta: Hay documentos con calidad no legible: 2 (borroso). | campo_omitido en contrato.fecha_inicio: campo fecha_inicio omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); clasificacion_calidad en dni_dorso: calidad legible -> borroso; campo_omitido en recibo.empleador: campo empleador omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-002` | `R03_cuil_dni_coherente` | sin Hallazgo no conforme del oráculo | Excepción abierta: Los 8 dígitos centrales del CUIL del recibo no coinciden con el número de DNI. | error_ocr en contrato.fecha_inicio: campo fecha_inicio: texto OCR 10 de abril de 2026 -> 20 de abril de 2026; valor_erroneo en contrato.fecha_fin: campo fecha_fin: valor 2028-04-09 -> 2028-04-10 (evidencia GT conservada); valor_erroneo en contrato.fecha_inicio: campo fecha_inicio: valor 2026-04-10 -> 2026-04-11 (evidencia GT conservada); valor_erroneo en dni_frente.numero_dni: campo numero_dni: valor 29262143 -> 39262143 (evidencia GT conservada) |
| `eval-002` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_inicio' del documento 5 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_fin' del documento 5 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'numero_dni' del documento 7 (DNI) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.fecha_inicio: campo fecha_inicio: texto OCR 10 de abril de 2026 -> 20 de abril de 2026; valor_erroneo en contrato.fecha_fin: campo fecha_fin: valor 2028-04-09 -> 2028-04-10 (evidencia GT conservada); valor_erroneo en contrato.fecha_inicio: campo fecha_inicio: valor 2026-04-10 -> 2026-04-11 (evidencia GT conservada); valor_erroneo en dni_frente.numero_dni: campo numero_dni: valor 29262143 -> 39262143 (evidencia GT conservada) |
| `eval-004` | `R04_nombre_coherente` | sin Hallazgo no conforme del oráculo | Excepción abierta: Los nombres del recibo, del DNI y del locatario del contrato no coinciden tras normalizar (se comparan sin mayúsculas, sin acentos, con espacios colapsados y sin importar el orden de las palabras). | campo_omitido en contrato.locador_nombre: campo locador_nombre omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en contrato.moneda: campo moneda omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr en contrato.locatario_nombre: campo locatario_nombre: texto OCR Ibáñez Valentina -> Xbáñez Valentina; valor_erroneo en dni_dorso.domicilio: campo domicilio: valor Calle 9 de Julio 240, Santa Fe -> Calle 9 de Julio 240, Santa Fe Equivocado (evidencia GT conservada); valor_erroneo en recibo.trabajador_nombre: campo trabajador_nombre: valor Ibáñez Valentina -> Ibáñez Valentina Equivocado (evidencia GT conservada) |
| `eval-004` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'locatario_nombre' del documento 13 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'trabajador_nombre' del documento 16 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en contrato.locador_nombre: campo locador_nombre omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en contrato.moneda: campo moneda omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr en contrato.locatario_nombre: campo locatario_nombre: texto OCR Ibáñez Valentina -> Xbáñez Valentina; valor_erroneo en dni_dorso.domicilio: campo domicilio: valor Calle 9 de Julio 240, Santa Fe -> Calle 9 de Julio 240, Santa Fe Equivocado (evidencia GT conservada); valor_erroneo en recibo.trabajador_nombre: campo trabajador_nombre: valor Ibáñez Valentina -> Ibáñez Valentina Equivocado (evidencia GT conservada) |
| `eval-005` | `R04_nombre_coherente` | sin Hallazgo no conforme del oráculo | Excepción abierta: Los nombres del recibo, del DNI y del locatario del contrato no coinciden tras normalizar (se comparan sin mayúsculas, sin acentos, con espacios colapsados y sin importar el orden de las palabras). | campo_omitido en contrato.ingreso_declarado: campo ingreso_declarado omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en contrato.locatario_nombre: campo locatario_nombre: valor Ojeda Sebastián -> Ojeda Sebastián Equivocado (evidencia GT conservada); valor_erroneo en contrato.moneda: campo moneda: valor ARS -> USD (evidencia GT conservada); error_ocr en dni_frente.numero_dni: campo numero_dni: texto OCR 35910154 -> 45910154; valor_erroneo en dni_frente.fecha_nacimiento: campo fecha_nacimiento: valor 2000-03-20 -> 2000-03-21 (evidencia GT conservada); campo_omitido en recibo.fecha_ingreso: campo fecha_ingreso omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-005` | `R06_ingreso_minimo` | sin Hallazgo no conforme del oráculo | Excepción abierta: La moneda del contrato es USD; la regla de ingreso mínimo solo aplica a ARS. | campo_omitido en contrato.ingreso_declarado: campo ingreso_declarado omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en contrato.locatario_nombre: campo locatario_nombre: valor Ojeda Sebastián -> Ojeda Sebastián Equivocado (evidencia GT conservada); valor_erroneo en contrato.moneda: campo moneda: valor ARS -> USD (evidencia GT conservada); error_ocr en dni_frente.numero_dni: campo numero_dni: texto OCR 35910154 -> 45910154; valor_erroneo en dni_frente.fecha_nacimiento: campo fecha_nacimiento: valor 2000-03-20 -> 2000-03-21 (evidencia GT conservada); campo_omitido en recibo.fecha_ingreso: campo fecha_ingreso omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-005` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'locatario_nombre' del documento 17 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'moneda' del documento 17 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'numero_dni' del documento 19 (DNI) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en contrato.ingreso_declarado: campo ingreso_declarado omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en contrato.locatario_nombre: campo locatario_nombre: valor Ojeda Sebastián -> Ojeda Sebastián Equivocado (evidencia GT conservada); valor_erroneo en contrato.moneda: campo moneda: valor ARS -> USD (evidencia GT conservada); error_ocr en dni_frente.numero_dni: campo numero_dni: texto OCR 35910154 -> 45910154; valor_erroneo en dni_frente.fecha_nacimiento: campo fecha_nacimiento: valor 2000-03-20 -> 2000-03-21 (evidencia GT conservada); campo_omitido en recibo.fecha_ingreso: campo fecha_ingreso omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-006` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_inicio' del documento 21 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'empleador' del documento 24 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en contrato.locador_nombre: campo locador_nombre omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en contrato.fecha_inicio: campo fecha_inicio: valor 2026-04-07 -> 2026-04-08 (evidencia GT conservada); valor_erroneo en recibo.empleador: campo empleador: valor Alimentos Patagonia Sur S.R.L. -> Alimentos Patagonia Sur S.R.L. Equivocado (evidencia GT conservada) |
| `eval-008` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'monto_alquiler' del documento 29 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_vencimiento' del documento 30 (DNI) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_ingreso' del documento 32 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. El campo 'ingreso_neto' del documento 32 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.monto_alquiler: campo monto_alquiler: texto OCR $ 451.000,00 -> $ 551.000,00; valor_erroneo en dni_dorso.fecha_vencimiento: campo fecha_vencimiento: valor 2030-10-17 -> 2030-10-18 (evidencia GT conservada); error_ocr en recibo.fecha_ingreso: campo fecha_ingreso: texto OCR 27/09/2022 -> 28/09/2022; error_ocr en recibo.ingreso_neto: campo ingreso_neto: texto OCR ARS 1.984.400,00 -> ARS 2.984.400,00 |
| `eval-009` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'locador_nombre' del documento 33 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'monto_alquiler' del documento 33 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_firma' del documento 33 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_vencimiento' del documento 34 (DNI) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.fecha_firma: campo fecha_firma: texto OCR 01/07/2026 -> 11/07/2026; error_ocr en contrato.locador_nombre: campo locador_nombre: texto OCR Gutiérrez Tomás -> Xutiérrez Tomás; valor_erroneo en contrato.monto_alquiler: campo monto_alquiler: valor 508000.00 -> 508111.11 (evidencia GT conservada); error_ocr en dni_dorso.domicilio: campo domicilio: texto OCR Av. Vélez Sarsfield 380, Córdoba -> Av. Vélez Sarsfield 480, Córdoba; error_ocr en dni_dorso.fecha_vencimiento: campo fecha_vencimiento: texto OCR 15/02/2032 -> 25/02/2032; campo_omitido en dni_frente.numero_dni: campo numero_dni omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en recibo.fecha_emision: campo fecha_emision omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-010` | `R03_cuil_dni_coherente` | sin Hallazgo no conforme del oráculo | Excepción abierta: Los 8 dígitos centrales del CUIL del recibo no coinciden con el número de DNI. | campo_omitido en dni_frente.fecha_nacimiento: campo fecha_nacimiento omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en dni_frente.numero_dni: campo numero_dni: valor 38301984 -> 48301984 (evidencia GT conservada); campo_omitido en recibo.empleador: campo empleador omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en recibo.fecha_ingreso: campo fecha_ingreso: valor 2024-11-07 -> 2024-11-08 (evidencia GT conservada) |
| `eval-010` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 39 (DNI) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_ingreso' del documento 40 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en dni_frente.fecha_nacimiento: campo fecha_nacimiento omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en dni_frente.numero_dni: campo numero_dni: valor 38301984 -> 48301984 (evidencia GT conservada); campo_omitido en recibo.empleador: campo empleador omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en recibo.fecha_ingreso: campo fecha_ingreso: valor 2024-11-07 -> 2024-11-08 (evidencia GT conservada) |
| `eval-011` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_firma' del documento 41 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.fecha_firma: campo fecha_firma: texto OCR 25 de noviembre de 2025 -> 26 de noviembre de 2025; campo_omitido en dni_dorso.fecha_vencimiento: campo fecha_vencimiento omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr) |
| `eval-012` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'locatario_nombre' del documento 45 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'ingreso_declarado' del documento 45 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.ingreso_declarado: campo ingreso_declarado: texto OCR ARS 2.344.320,00 -> ARS 3.344.320,00; valor_erroneo en contrato.locatario_nombre: campo locatario_nombre: valor Cáceres Agustina -> Cáceres Agustina Equivocado (evidencia GT conservada) |
| `eval-014` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_vencimiento' del documento 52 (DNI) tiene confianza baja: discrepancia entre fuentes. El campo 'ingreso_neto' del documento 54 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | valor_erroneo en dni_dorso.fecha_vencimiento: campo fecha_vencimiento: valor 2031-11-30 -> 2031-12-01 (evidencia GT conservada); clasificacion_calidad en dni_frente: calidad legible -> borroso; valor_erroneo en recibo.ingreso_neto: campo ingreso_neto: valor 2265260.00 -> 2265371.11 (evidencia GT conservada) |
| `eval-015` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'trabajador_cuil' del documento 57 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en contrato.moneda: campo moneda omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en recibo.fecha_emision: campo fecha_emision omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en recibo.fecha_ingreso: campo fecha_ingreso omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr en recibo.trabajador_cuil: campo trabajador_cuil: texto OCR 24-42347229-3 -> 34-42347229-3 |
| `eval-016` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_ingreso' del documento 60 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en recibo.trabajador_nombre: campo trabajador_nombre omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); error_ocr en recibo.fecha_ingreso: campo fecha_ingreso: texto OCR 18 de marzo de 2025 -> 28 de marzo de 2025 |
| `eval-017` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_inicio' del documento 61 (contrato de alquiler) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_vencimiento' del documento 62 (DNI) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_emision' del documento 65 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | error_ocr en contrato.fecha_inicio: campo fecha_inicio: texto OCR 11 de marzo de 2026 -> 21 de marzo de 2026; error_ocr en dni_dorso.fecha_vencimiento: campo fecha_vencimiento: texto OCR 8 de diciembre de 2028 -> 9 de diciembre de 2028; valor_erroneo en recibo.fecha_emision: campo fecha_emision: valor 2025-12-10 -> 2025-12-11 (evidencia GT conservada) |
| `eval-018` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'trabajador_cuil' del documento 70 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. El campo 'fecha_ingreso' del documento 70 (recibo de sueldo) tiene confianza baja: discrepancia entre fuentes. | campo_omitido en recibo.empleador: campo empleador omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); campo_omitido en recibo.ingreso_neto: campo ingreso_neto omitido de la extracción del Proveedor (el OCR conserva el valor salvo error_ocr); valor_erroneo en recibo.fecha_ingreso: campo fecha_ingreso: valor 2020-11-23 -> 2020-11-24 (evidencia GT conservada); valor_erroneo en recibo.trabajador_cuil: campo trabajador_cuil: valor 23459488182 -> 33459488182 (evidencia GT conservada) |

### Legajos con error_procesamiento

Sin legajos en `error_procesamiento` en esta corrida.

## Límites

- esta corrida determinista con ProveedorFalso/OcrFalso mide pipeline, reglas y arnés; no mide la calidad de un LLM; el split eval no es holdout ciego: se usó dev para desarrollo.
- N chico: 30 legajos y 122 documentos sintéticos; los intervalos de Wilson son anchos y no reemplazan una medición con más casos.
- El dataset es sintético y de demostración (plantillas, nombres y montos inventados): no representa documentos reales ni PII real; los resultados no son asesoramiento legal.
- ProveedorFalso/OcrFalso y el simulador son deterministas y simbólicos: los tokens, el costo y la latencia del Proveedor son 0 (no aplican) y las tasas de perturbación declaradas en Condiciones son parámetros de diseño del arnés, no errores medidos de un modelo.
- La latencia de pared se mide sobre TestClient en el host, incluye el overhead del arnés y no es determinista ni comparable entre máquinas.
- El PDF del contrato se genera con ConvertidorPdfFalso (reportlab), no con LibreOffice real; el OCR es OcrFalso, no Tesseract real; la corrida no usa red ni clave de OpenCode Go.
- Los parámetros de las reglas y del simulador son los declarados en Condiciones y son decisiones de demostración (ADR 0011), no reglas legales de negocio.
- La corrida no resuelve Excepciones humanas ni reintenta Pasos fallidos: los legajos que requieren revisión quedan fuera de la métrica del contrato generado.

## Corrida real — OpenCode Go

> Sección generada desde el JSON crudo `docs/eval/real-opencode.json`; no editar a mano. Dataset sintético: todos los legajos, ids y valores son ficticios y sin PII real.

Esta es la corrida real del split `eval` con `ProveedorOpenCodeGo` y `OcrFalso` derivado del Ground truth sin perturbaciones. Mide el modelo real y el pipeline completo (Recepción → Clasificación → Extracción → Verificación → Aprobación sintética → Generación); la corrida determinista de la sección anterior mide el pipeline, las reglas y el arnés con ProveedorFalso/OcrFalso y simulador.

- **Corrida completa**: legajos completados **28** de 30; costo total **USD 0.07246586** (`list_cost` **USD 0.07246586**); dataset `sintetico-v1` split `eval`, hash del manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`.

### Resumen de resultados

Todas las proporciones informan N e intervalo de confianza Wilson del 95 % (z = 1.959964). Las medias macro son promedios de proporciones y no llevan IC; se indica su N. Los valores se leen del JSON crudo versionado.

N legajos evaluados: 30. Condiciones completas en la sección siguiente.

| Métrica | Resultado (IC 95 % Wilson) | N | Condiciones / definición |
|---|---|---|---|
| Exactitud por campo (micro) | 549/582 = 94.3 % (IC 95 % 92.1–95.9 %) | 582 | todos los campos esperados del Ground truth |
| Exactitud por campo (macro) | 94.3 % (media macro de 21 campos, sin IC) | 21 | media de exactitudes por campo con N>0 |
| Precisión de tokens de texto (micro) | 686/686 = 100.0 % (IC 95 % 99.4–100.0 %) | 686 | tokens normalizados de campos de texto |
| Recall de tokens de texto (micro) | 686/730 = 94.0 % (IC 95 % 92.0–95.5 %) | 730 | tokens normalizados de campos de texto |
| F1 de tokens de texto (micro) | 0.9689 (armónico de P y R de tokens) | 219 | campos de texto evaluados |
| F1 de tokens de texto (macro) | 0.9699 (media macro de 8 campos, sin IC) | 8 | media de F1 por campo de texto |
| Exactitud de clasificación (tipo) | 122/122 = 100.0 % (IC 95 % 96.9–100.0 %) | 122 | documentos del split (4 clases) |
| Exactitud de calidad | 114/122 = 93.4 % (IC 95 % 87.6–96.6 %) | 122 | documentos del split (4 clases) |
| Precisión de detección de inconsistencias (micro) | 96/123 = 78.0 % (IC 95 % 69.9–84.5 %) | 123 | pares (legajo, regla) emitidos como Excepción abierta |
| Recall de detección de inconsistencias (micro) | 96/113 = 85.0 % (IC 95 % 77.2–90.4 %) | 113 | pares (legajo, regla) del oráculo |
| Precisión de detección (macro) | 100.0 % (media macro de 11 reglas, sin IC) | 11 | reglas con al menos un positivo del oráculo |
| Recall de detección (macro) | 85.0 % (media macro de 11 reglas, sin IC) | 11 | reglas con al menos un positivo del oráculo |
| Recall por instancia inyectada | 74/87 = 85.1 % (IC 95 % 76.1–91.1 %) | 87 | pares (legajo, regla) de inconsistencias_inyectadas |
| Tasa straight-through (listo_para_aprobacion) | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) | 30 | legajos evaluados; estado tras POST /procesar |
| Tasa de requiere_revision | 28/30 = 93.3 % (IC 95 % 78.7–98.2 %) | 30 | legajos con al menos una Excepción abierta |
| Tasa de error_procesamiento | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) | 30 | legajos con un Paso fallido |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | legajos con Hallazgos no conformes del oráculo que terminan en listo_para_aprobacion |
| Contrato generado — texto DOCX exact-match | — (N=0) | 0 | legajos en listo_para_aprobacion aprobados y generados |
| Contrato generado — texto PDF exact-match | — (N=0) | 0 | golden derivado de contrato_locacion@1 + Ground truth |
| Contrato generado — campos correctos (DOCX) | — (N=0) | 0 | marcadores correctos sobre el total evaluado |
| Contrato generado — campos correctos (PDF) | — (N=0) | 0 | marcadores correctos sobre el total evaluado |
| Costo estimado del Proveedor (total) | USD 0.0650 | 30 | legajos evaluados; costo medido en uso_proveedor (list_cost en Uso OpenCode) |
| Latencia de pared total por legajo (p50 / p95) | 21614.8 / 36067.7 ms | 30 | latencia de pared real por legajo (incluye red y modelo); no determinista |
| Latencia del Proveedor por llamada (p50 / p95) | 1995.0 / 4546.6 ms | 230 | latencia informada por el Proveedor por llamada lógica (fila uso_proveedor) |
| Costo estimado del Proveedor por legajo (p50 / p95) | USD 0.0022 / USD 0.0028 | 30 | percentil tipo 7 sobre costo por legajo (uso_proveedor) |
| Latencia del Proveedor por legajo (p50 / p95) | 17600.5 / 23140.5 ms | 30 | total por legajo (suma de llamadas); percentil entre legajos |

### Condiciones

- **Fecha de la corrida**: `2026-12-22T05:10:22Z`.
- **Commit evaluado**: `b334faf7daa3b747a94f72298959b2301bdbcb83`.
- **Tipo de corrida**: `real` (red y clave OpenCode Go; ProveedorOpenCodeGo + OcrFalso con texto del Ground truth sin perturbaciones + ConvertidorPdfFalso).
- **Proveedor**: `opencode-go` — modelos `deepseek-v4.1-flash` (clasificación) y `deepseek-v4.1-flash` (extracción).
- **Motor OCR**: `falso@1`; **convertidor PDF**: `falso-pdf`.
- **Versiones de prompts**: `clasificacion` = `clasificacion@1`, `extraccion` = `extraccion@1`.
- **Catálogo de campos**: `campos@1`.
- **Reglas**: `reglas@1` — factor de ingreso mínimo `3`, antigüedad máxima del recibo `60` días, tolerancia entre ingreso declarado y recibo `0.05`.
- **Reloj fijo de evaluación**: `2026-12-22T12:00:00Z` (fecha de emisión del contrato y de referencia usada por el pipeline en la corrida).
- **Operador sintético de evaluación**: `eval-operador`.
- **Dataset**: `data/sintetico/v1` — versión `sintetico-v1`, split `eval`, hash del manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`.
- **OCR de referencia**: OcrFalso con texto derivado del Ground truth sin perturbaciones (oráculo determinista del texto visible).
- **Sesión OpenCode (`x-opencode-session`)**: `eval-real-20261222-r2`.
- **Presupuesto**: tope de corrida `USD 1.8`, tope por legajo `USD 0.25`; costo total medido `USD 0.06499398`, `list_cost` informado por el proveedor `USD 0.07246586`, `allowance` `USD 0.08695874`.
- **Corrida parcial**: no — legajos completados **28** de 30.
- **Simulador**: no aplica en la corrida real; `OcrFalso` usa el texto derivado del Ground truth sin perturbaciones y no se aplican perturbaciones del simulador (tasas 0).
- **Entorno**: Python `3.12.16`, `Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.41`, paquete `docagent` `0.1.0`.

Perturbaciones del simulador en la corrida real: ninguna (`OcrFalso` derivado del Ground truth sin ruido).

### Composición del dataset

- Legajos: **30** (limpios 10, con inconsistencias inyectadas 20).
- Documentos: **122**; PDFs escaneados sin capa de texto: 11.
- Entradas de `inconsistencias_inyectadas`: 92; pares únicos `(legajo, regla)`: **87**.
- Campos esperados del Ground truth (todos los documentos del paquete, incluidos opcionales presentes): **582**.

Documentos por tipo y calidad:

| Tipo de documento | Documentos |
|---|---|
| `contrato_alquiler` | 28 |
| `dni` | 56 |
| `otro` | 10 |
| `recibo_sueldo` | 28 |

| Calidad | Documentos |
|---|---|
| `borroso` | 6 |
| `ilegible` | 5 |
| `legible` | 105 |
| `rotado` | 6 |

Pares inyectados únicos `(legajo, regla)` por regla:

| Regla | Pares (legajo, regla) |
|---|---|
| `C02_calidad_no_legible` | 12 |
| `C03_documento_fuera_de_paquete` | 10 |
| `R01_paquete_completo` | 6 |
| `R02_cuil_valido` | 7 |
| `R03_cuil_dni_coherente` | 7 |
| `R04_nombre_coherente` | 6 |
| `R05_ingreso_declarado_vs_recibo` | 7 |
| `R06_ingreso_minimo` | 8 |
| `R07_fechas_contrato` | 8 |
| `R08_dni_vigente` | 7 |
| `R09_recibo_vigente` | 9 |

Campos esperados por tipo de documento:

| Tipo de documento | Campos esperados |
|---|---|
| `contrato_alquiler` | 252 |
| `dni` | 162 |
| `recibo_sueldo` | 168 |

### Oráculo

Oráculo por legajo = Hallazgos no conformes (`discrepancia` o `no_verificable`) que el Verificador puro produce con `ConfigReglas()` por defecto sobre los documentos y campos del Ground truth (confianza alta, sin waivers).

- Legajos limpios sin Hallazgos no conformes del oráculo: **10** de 10.
- Pares `(legajo, regla)` del oráculo: **113** = 87 inyectados + 26 `no_verificable` derivados.
- Las `discrepancias` del oráculo igualan exactamente las `inconsistencias_inyectadas` de cada legajo: **True**.
- Los `no_verificable` derivados aparecen en legajos con `R01_paquete_completo` (falta un documento del paquete): reglas que dependen de ese documento también son no conformes y generan Excepción según la spec.

| Regla | Pares del oráculo | Discrepancias | No verificables | Inyectadas |
|---|---|---|---|---|
| `C01_clasificacion_dudosa` | 0 | 0 | 0 | 0 |
| `C02_calidad_no_legible` | 12 | 12 | 0 | 12 |
| `C03_documento_fuera_de_paquete` | 10 | 10 | 0 | 10 |
| `R01_paquete_completo` | 6 | 6 | 0 | 6 |
| `R02_cuil_valido` | 9 | 7 | 2 | 7 |
| `R03_cuil_dni_coherente` | 11 | 7 | 4 | 7 |
| `R04_nombre_coherente` | 12 | 6 | 6 | 6 |
| `R05_ingreso_declarado_vs_recibo` | 11 | 7 | 4 | 7 |
| `R06_ingreso_minimo` | 12 | 8 | 4 | 8 |
| `R07_fechas_contrato` | 10 | 8 | 2 | 8 |
| `R08_dni_vigente` | 9 | 7 | 2 | 7 |
| `R09_recibo_vigente` | 11 | 9 | 2 | 9 |
| `R10_confianza_minima` | 0 | 0 | 0 | 0 |
| `R11_campo_requerido_faltante` | 0 | 0 | 0 | 0 |

### Exactitud por campo

Definiciones: campos de valor exacto (fechas, montos, documentos, CUIL, moneda) por igualdad canónica; campos de texto (nombres, domicilios, empleador) por igualdad tras normalizar minúsculas, sin acentos y con espacios colapsados, más F1 de tokens normalizados (multiconjunto; precisión/recall de tokens). Un campo ausente o de un documento mal clasificado cuenta como error. Global micro = aciertos / campos esperados; macro = media de las exactitudes por campo con N>0.

- Exactitud global micro: **549/582 = 94.3 % (IC 95 % 92.1–95.9 %)**.
- Exactitud global macro (por campo): **94.3 % (media macro de 21 campos, sin IC)**.
- Exactitud global macro (por tipo de documento): **94.0 % (media macro de 3 tipos, sin IC)**.
- Tokens de texto: TP=686, FP=0, FN=44; precisión micro **686/686 = 100.0 % (IC 95 % 99.4–100.0 %)**; recall micro **686/730 = 94.0 % (IC 95 % 92.0–95.5 %)**; F1 micro **0.9689**; F1 macro **0.9699 (media macro de 8 campos, sin IC)**.

#### Por tipo de documento

| Tipo de documento | N | Aciertos | Exactitud (IC 95 %) | Precisión tokens (IC 95 %) | Recall tokens (IC 95 %) | F1 tokens |
|---|---|---|---|---|---|---|
| `contrato_alquiler` | 252 | 243 | 243/252 = 96.4 % (IC 95 % 93.4–98.1 %) | 303/303 = 100.0 % (IC 95 % 98.7–100.0 %) | 303/315 = 96.2 % (IC 95 % 93.5–97.8 %) | 0.9806 |
| `dni` | 162 | 150 | 150/162 = 92.6 % (IC 95 % 87.5–95.7 %) | 185/185 = 100.0 % (IC 95 % 98.0–100.0 %) | 185/202 = 91.6 % (IC 95 % 86.9–94.7 %) | 0.9561 |
| `recibo_sueldo` | 168 | 156 | 156/168 = 92.9 % (IC 95 % 87.9–95.9 %) | 198/198 = 100.0 % (IC 95 % 98.1–100.0 %) | 198/213 = 93.0 % (IC 95 % 88.7–95.7 %) | 0.9635 |

#### Por campo

| Campo | Tipo de documento | Categoría | N | Aciertos | Exactitud (IC 95 %) | F1 tokens |
|---|---|---|---|---|---|---|
| `apellidos` | `dni` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9630 |
| `domicilio` | `dni` | texto | 23 | 21 | 21/23 = 91.3 % (IC 95 % 73.2–97.6 %) | 0.9506 |
| `empleador` | `recibo_sueldo` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9622 |
| `fecha_emision` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `fecha_fin` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `fecha_firma` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `fecha_ingreso` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `fecha_inicio` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `fecha_nacimiento` | `dni` | exacto | 27 | 25 | 25/27 = 92.6 % (IC 95 % 76.6–97.9 %) | — |
| `fecha_vencimiento` | `dni` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `ingreso_declarado` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `ingreso_neto` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `inmueble_domicilio` | `contrato_alquiler` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9787 |
| `locador_nombre` | `contrato_alquiler` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9828 |
| `locatario_nombre` | `contrato_alquiler` | texto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | 0.9841 |
| `moneda` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `monto_alquiler` | `contrato_alquiler` | exacto | 28 | 27 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) | — |
| `nombres` | `dni` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9714 |
| `numero_dni` | `dni` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `trabajador_cuil` | `recibo_sueldo` | exacto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | — |
| `trabajador_nombre` | `recibo_sueldo` | texto | 28 | 26 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9667 |

#### F1 de tokens por campo de texto

| Campo | TP | FP | FN | Precisión tokens (IC 95 %) | Recall tokens (IC 95 %) | F1 |
|---|---|---|---|---|---|---|
| `apellidos` | 26 | 0 | 2 | 26/26 = 100.0 % (IC 95 % 87.1–100.0 %) | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) | 0.9630 |
| `domicilio` | 125 | 0 | 13 | 125/125 = 100.0 % (IC 95 % 97.0–100.0 %) | 125/138 = 90.6 % (IC 95 % 84.5–94.4 %) | 0.9506 |
| `empleador` | 140 | 0 | 11 | 140/140 = 100.0 % (IC 95 % 97.3–100.0 %) | 140/151 = 92.7 % (IC 95 % 87.4–95.9 %) | 0.9622 |
| `inmueble_domicilio` | 184 | 0 | 8 | 184/184 = 100.0 % (IC 95 % 98.0–100.0 %) | 184/192 = 95.8 % (IC 95 % 92.0–97.9 %) | 0.9787 |
| `locador_nombre` | 57 | 0 | 2 | 57/57 = 100.0 % (IC 95 % 93.7–100.0 %) | 57/59 = 96.6 % (IC 95 % 88.5–99.1 %) | 0.9828 |
| `locatario_nombre` | 62 | 0 | 2 | 62/62 = 100.0 % (IC 95 % 94.2–100.0 %) | 62/64 = 96.9 % (IC 95 % 89.3–99.1 %) | 0.9841 |
| `nombres` | 34 | 0 | 2 | 34/34 = 100.0 % (IC 95 % 89.8–100.0 %) | 34/36 = 94.4 % (IC 95 % 81.9–98.5 %) | 0.9714 |
| `trabajador_nombre` | 58 | 0 | 4 | 58/58 = 100.0 % (IC 95 % 93.8–100.0 %) | 58/62 = 93.5 % (IC 95 % 84.6–97.5 %) | 0.9667 |

### Clasificación y calidad

Documentos evaluados: **122**.

- Accuracy de **tipo** (4 clases): **122/122 = 100.0 % (IC 95 % 96.9–100.0 %)**.
- Accuracy de **calidad** (4 clases): **114/122 = 93.4 % (IC 95 % 87.6–96.6 %)**.

**Matriz de confusión de tipo** (filas = esperado, columnas = predicho por el pipeline):

| Esperado \ Predicho | `dni` | `recibo_sueldo` | `contrato_alquiler` | `otro` |
|---|---|---|---|---|
| `dni` | 56 | 0 | 0 | 0 |
| `recibo_sueldo` | 0 | 28 | 0 | 0 |
| `contrato_alquiler` | 0 | 0 | 28 | 0 |
| `otro` | 0 | 0 | 0 | 10 |

Documentos sin clasificar (predicho ausente): 0.

**Matriz de confusión de calidad** (filas = esperado, columnas = predicho por el pipeline):

| Esperado \ Predicho | `legible` | `rotado` | `borroso` | `ilegible` |
|---|---|---|---|---|
| `legible` | 105 | 0 | 0 | 0 |
| `rotado` | 0 | 6 | 0 | 0 |
| `borroso` | 3 | 0 | 3 | 0 |
| `ilegible` | 0 | 0 | 5 | 0 |

Documentos sin clasificar (predicho ausente): 0.

### Detección de inconsistencias

Se compara por `(legajo, regla)` el conjunto de reglas con Excepción abierta emitida por el pipeline (último intento de Verificación del detalle) contra el oráculo del Ground truth: TP, FP y FN. Recall por instancia inyectada = pares únicos `(legajo, regla)` de `inconsistencias_inyectadas` con Excepción abierta de esa regla.

- Global micro: TP=96, FP=27, FN=17; precisión **96/123 = 78.0 % (IC 95 % 69.9–84.5 %)**; recall **96/113 = 85.0 % (IC 95 % 77.2–90.4 %)**.
- Global macro precisión: **100.0 % (media macro de 11 reglas, sin IC)**; macro recall: **85.0 % (media macro de 11 reglas, sin IC)**.
- El macro se calcula solo sobre reglas con al menos un positivo del oráculo: `R01_paquete_completo`, `R02_cuil_valido`, `R03_cuil_dni_coherente`, `R04_nombre_coherente`, `R05_ingreso_declarado_vs_recibo`, `R06_ingreso_minimo`, `R07_fechas_contrato`, `R08_dni_vigente`, `R09_recibo_vigente`, `C02_calidad_no_legible`, `C03_documento_fuera_de_paquete`. En el macro, una regla con positivos del oráculo y ninguna Excepción emitida cuenta precisión 0; las reglas sin positivos del oráculo no entran en el macro (sus FP sí suman al micro y se muestran en la tabla).
- Recall por instancia inyectada: **74/87 = 85.1 % (IC 95 % 76.1–91.1 %)** (74/87 pares).

| Regla | Positivos oráculo (N) | Emitidas (N) | TP | FP | FN | Precisión (IC 95 %) | Recall (IC 95 %) | Recall instancias inyectadas (IC 95 %) | Detectadas / inyectadas |
|---|---|---|---|---|---|---|---|---|---|
| `C01_clasificacion_dudosa` | 0 | 0 | 0 | 0 | 0 | — (N=0) | — (N=0) | — (N=0) | 0/0 |
| `C02_calidad_no_legible` | 12 | 8 | 8 | 0 | 4 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/12 = 66.7 % (IC 95 % 39.1–86.2 %) | 8/12 = 66.7 % (IC 95 % 39.1–86.2 %) | 8/12 |
| `C03_documento_fuera_de_paquete` | 10 | 8 | 8 | 0 | 2 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/10 = 80.0 % (IC 95 % 49.0–94.3 %) | 8/10 = 80.0 % (IC 95 % 49.0–94.3 %) | 8/10 |
| `R01_paquete_completo` | 6 | 5 | 5 | 0 | 1 | 5/5 = 100.0 % (IC 95 % 56.6–100.0 %) | 5/6 = 83.3 % (IC 95 % 43.6–97.0 %) | 5/6 = 83.3 % (IC 95 % 43.6–97.0 %) | 5/6 |
| `R02_cuil_valido` | 9 | 7 | 7 | 0 | 2 | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/9 = 77.8 % (IC 95 % 45.3–93.7 %) | 5/7 = 71.4 % (IC 95 % 35.9–91.8 %) | 5/7 |
| `R03_cuil_dni_coherente` | 11 | 11 | 11 | 0 | 0 | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/7 |
| `R04_nombre_coherente` | 12 | 10 | 10 | 0 | 2 | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/12 = 83.3 % (IC 95 % 55.2–95.3 %) | 5/6 = 83.3 % (IC 95 % 43.6–97.0 %) | 5/6 |
| `R05_ingreso_declarado_vs_recibo` | 11 | 9 | 9 | 0 | 2 | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/11 = 81.8 % (IC 95 % 52.3–94.9 %) | 6/7 = 85.7 % (IC 95 % 48.7–97.4 %) | 6/7 |
| `R06_ingreso_minimo` | 12 | 10 | 10 | 0 | 2 | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/12 = 83.3 % (IC 95 % 55.2–95.3 %) | 7/8 = 87.5 % (IC 95 % 52.9–97.8 %) | 7/8 |
| `R07_fechas_contrato` | 10 | 9 | 9 | 0 | 1 | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/10 = 90.0 % (IC 95 % 59.6–98.2 %) | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/8 |
| `R08_dni_vigente` | 9 | 8 | 8 | 0 | 1 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/9 = 88.9 % (IC 95 % 56.5–98.0 %) | 6/7 = 85.7 % (IC 95 % 48.7–97.4 %) | 6/7 |
| `R09_recibo_vigente` | 11 | 11 | 11 | 0 | 0 | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 11/11 = 100.0 % (IC 95 % 74.1–100.0 %) | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/9 |
| `R10_confianza_minima` | 0 | 27 | 0 | 27 | 0 | 0/27 = 0.0 % (IC 95 % 0.0–12.5 %) | — (N=0) | — (N=0) | 0/0 |
| `R11_campo_requerido_faltante` | 0 | 0 | 0 | 0 | 0 | — (N=0) | — (N=0) | — (N=0) | 0/0 |

### Flujo humano: straight-through, revisión y fugas

Estados tras `POST /procesar` (antes de la aprobación sintética de evaluación):

| Estado | Legajos | Proporción (IC 95 % Wilson) |
|---|---|---|
| `listo_para_aprobacion` | 0 | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) |
| `requiere_revision` | 28 | 28/30 = 93.3 % (IC 95 % 78.7–98.2 %) |
| `error_procesamiento` | 2 | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) |

- Tasa straight-through (`listo_para_aprobacion`): **0/30 = 0.0 % (IC 95 % 0.0–11.4 %)**.
- Excepciones abiertas por legajo: media **4.100**, mediana **3.5**, máximo **12**, total **123** en 30 legajos.
- Distribución de cantidad de Excepciones abiertas por legajo: 0 excepción(es): 2 legajo(s), 1 excepción(es): 10 legajo(s), 3 excepción(es): 3 legajo(s), 4 excepción(es): 2 legajo(s), 5 excepción(es): 3 legajo(s), 6 excepción(es): 3 legajo(s), 7 excepción(es): 2 legajo(s), 9 excepción(es): 3 legajo(s), 10 excepción(es): 1 legajo(s), 12 excepción(es): 1 legajo(s).
- Proporción de inconsistencias inyectadas que llegan a Excepción: **74/87 = 85.1 % (IC 95 % 76.1–91.1 %)**.
- **Tasa de fugas** = legajos con Hallazgos no conformes del oráculo que terminan en `listo_para_aprobacion`: **0/20 = 0.0 % (IC 95 % 0.0–16.1 %)** (objetivo 0; N = legajos con Hallazgos no conformes del oráculo).
- Legajos con fuga: ninguno.

Excepciones abiertas por regla (solo reglas con al menos una):

| Regla | Legajos con Excepción | Total de Excepciones |
|---|---|---|
| `C02_calidad_no_legible` | 8 | 8 |
| `C03_documento_fuera_de_paquete` | 8 | 8 |
| `R01_paquete_completo` | 5 | 5 |
| `R02_cuil_valido` | 7 | 7 |
| `R03_cuil_dni_coherente` | 11 | 11 |
| `R04_nombre_coherente` | 10 | 10 |
| `R05_ingreso_declarado_vs_recibo` | 9 | 9 |
| `R06_ingreso_minimo` | 10 | 10 |
| `R07_fechas_contrato` | 9 | 9 |
| `R08_dni_vigente` | 8 | 8 |
| `R09_recibo_vigente` | 11 | 11 |
| `R10_confianza_minima` | 27 | 27 |

### Documento generado

Para cada legajo que termina en `listo_para_aprobacion`, el arnés invoca `POST /aprobar` y `POST /contrato` (Generación real) con el Operador sintético de evaluación y compara el texto normalizado extraído del DOCX (python-docx) y del PDF (pypdf) contra el golden derivado de la plantilla `contrato_locacion@1` y del Ground truth, con fecha de emisión `22/12/2026` (reloj fijo).

- Legajos evaluados con contrato generado: **0**.
- Legajos fuera de esta métrica: **30** (requiere_revision 28, error_procesamiento 2, otros 0). Los legajos que requieren revisión no se aprueban en la evaluación.
- Motivos y legajos fuera de la métrica:
  - `requiere_revision` (28): `eval-001`, `eval-002`, `eval-003`, `eval-004`, `eval-005`, `eval-006`, `eval-007`, `eval-008`, `eval-009`, `eval-010`, `eval-011`, `eval-012`, `eval-014`, `eval-015`, `eval-016`, `eval-017`, `eval-019`, `eval-020`, `eval-021`, `eval-022`, `eval-023`, `eval-024`, `eval-025`, `eval-026`, `eval-027`, `eval-028`, `eval-029`, `eval-030`.
  - `error_procesamiento` (2): `eval-013 (extraccion: respuesta_invalida)`, `eval-018 (extraccion: respuesta_invalida)`.

Golden: plantilla `contrato_locacion@1`, 13 marcadores (`locador_nombre`, `locatario_nombre`, `numero_dni`, `inmueble_domicilio`, `monto_alquiler`, `moneda`, `fecha_inicio`, `fecha_fin`, `fecha_firma`, `ingreso_neto`, `empleador`, `ingreso_declarado`, `fecha_emision`).

| Formato | Texto normalizado exact-match al golden (IC 95 %) | Campos/marcadores correctos (IC 95 %) | Campos faltantes (marcador/casos) | Campos con valor incorrecto (marcador/casos) | Tokens de más |
|---|---|---|---|---|---|
| DOCX | — (N=0) | — (N=0) | ninguno | ninguno | 0 |
| PDF | — (N=0) | — (N=0) | ninguno | ninguno | 0 |

Contratos generados que difieren del golden:

Sin contratos generados en esta corrida (N=0).

### Costo y latencia

> Con ProveedorOpenCodeGo se reportan el costo y la latencia medidos por el adaptador (uso_proveedor) y la latencia de pared del arnés; la latencia de pared incluye red y modelo, no es determinista y depende del host.

Método de percentil: interpolación lineal tipo 7: h = (n - 1) * p / 100 sobre valores ordenados.

#### Latencia de pared por fase (ms, incluye red y modelo)

Fases medidas por el arnés alrededor de las llamadas HTTP: `recepcion` (POST /api/legajos), `procesamiento` (POST /procesar: Clasificación + Extracción + Verificación), `aprobacion` (POST /aprobar), `generacion` (POST /contrato + descargas DOCX/PDF) y `total` por legajo. En la corrida real incluye la latencia de red y del modelo; es dependiente del host y no determinista.

| Fase | N | p50 (ms) | p95 (ms) | Total (ms) |
|---|---|---|---|---|
| `recepcion` | 30 | 102.8 | 120.0 | 3035.7 |
| `procesamiento` | 30 | 21508.6 | 35955.5 | 693004.0 |
| `aprobacion` | 0 | — | — | 0.0 |
| `generacion` | 0 | — | — | 0.0 |
| `total` | 30 | 21614.8 | 36067.7 | 696088.1 |

#### Latencia del Proveedor por llamada (desde `uso_proveedor`)

Cada fila de `uso_proveedor` es una llamada lógica (una Clasificación o Extracción por Documento, con sus reintentos internos agregados).

- Llamadas con latencia registrada: **230**; latencia por llamada p50 **1995.0 ms**, p95 **4546.6 ms**, total **532804.0 ms**.

| Paso | Llamadas | p50 por llamada (ms) | p95 por llamada (ms) | Total (ms) |
|---|---|---|---|---|
| `clasificacion` | 122 | 1483.5 | 2785.8 | 193897.0 |
| `extraccion` | 108 | 2872.5 | 5219.9 | 338907.0 |

#### Uso del Proveedor por Paso (desde `uso_proveedor` del detalle)

| Paso | Legajos con uso | Llamadas | Tokens entrada total | Tokens salida total | Costo USD total | Costo USD p50 / p95 por legajo | Latencia Proveedor total por legajo (ms) | Latencia Proveedor por legajo p50 / p95 (ms) | Tasa de error (IC 95 %) | Errores |
|---|---|---|---|---|---|---|---|---|---|---|
| `clasificacion` | 30 | 122 | 109515 | 9803 | 0.0178 | 0.000559 / 0.000788 | 193897 | 5834.5 / 9792.8 | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) | 0 |
| `extraccion` | 30 | 108 | 162428 | 59825 | 0.0472 | 0.001608 / 0.00209 | 338907 | 11653.0 / 13763.2 | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) | 2 |

#### Totales y distribución por legajo

- Llamadas registradas en `uso_proveedor`: **230** (adaptador OpenCode Go (HTTP): 237; adaptador OcrFalso: 108).
- Tokens de entrada: **271943**; tokens de salida: **69628**; costo estimado: **USD 0.0650**; latencia informada por el Proveedor total por legajo (suma de llamadas): **532804 ms**; por llamada p50/p95 **1995.0/4546.6 ms** (N=230 llamadas).
- Tasa de error_procesamiento: **2/30 = 6.7 % (IC 95 % 1.8–21.3 %)** (2 legajos con Paso fallido).
- Por legajo (N=30): latencia de pared total p50 **21614.8 ms**, p95 **36067.7 ms**; llamadas p50 **8.0**, p95 **9.0**; tokens de entrada/salida totales **271943/69628** (p50/p95 entrada **9612.0/10567.9**, salida **2290.5/3266.1**); costo total **USD 0.0650** (p50/p95 **USD 0.002176/0.002802**); latencia del Proveedor p50/p95 **17600.5/23140.5 ms**.

En la corrida real el costo y la latencia del Proveedor son valores medidos (costo `list_cost`/tabla en `uso_proveedor`; latencia informada por el adaptador); la latencia de pared incluye red y modelo.

#### Uso OpenCode por modelo (usage.opencode)

| Proveedor | Modelo | Llamadas HTTP | Tokens entrada | Tokens salida | list_cost USD | allowance USD | billing_source |
|---|---|---|---|---|---|---|---|
| `opencode-go` | `deepseek-v4.1-flash` | 237 | 278123 | 81916 | 0.07246586 | 0.08695874 | go-plus |

#### Tokens reportados en `usage.opencode.tokens`

| Modelo | Tokens usage.opencode |
|---|---|
| `deepseek-v4.1-flash` | `cache_read`=125184, `cache_write_1h`=0, `cache_write_5m`=0, `input`=152939, `output`=81916, `reasoning`=46619 |

#### Cotejo `usage.opencode` vs `uso_proveedor`

- Llamadas HTTP: **237** vs `uso_proveedor` **230** (coinciden: no).
- Tokens de entrada: **278123** vs `uso_proveedor` **271943** (coinciden: no); tokens de salida: **81916** vs `uso_proveedor` **69628** (coinciden: no).
- Costo `list_cost`: **USD 0.07246586** vs `uso_proveedor` **USD 0.06499398**; diferencia **USD 0.00747188** (coincide: no).
- Nota: Hay diferencias entre usage.opencode y uso_proveedor: llamadas HTTP 237 vs uso_proveedor 230 (intentos fallidos o reintentos de JSON no persistidos en uso_proveedor); tokens de entrada 278123 vs uso_proveedor 271943; tokens de salida 81916 vs uso_proveedor 69628; list_cost USD 0.07246586 vs uso_proveedor USD 0.06499398 (diferencia 0.00747188; llamadas cobradas en Pasos fallidos no persistidas en uso_proveedor).

#### Por legajo (costo, latencia, tokens y error)

| Legajo | Estado | Llamadas | Tokens entrada | Tokens salida | Costo USD | Latencia Proveedor (ms) | Latencia pared (ms) | Error |
|---|---|---|---|---|---|---|---|---|
| `eval-001` | `requiere_revision` | 8 | 9612 | 2304 | 0.0026 | 17214 | 20513.4 | — |
| `eval-002` | `requiere_revision` | 8 | 9612 | 2293 | 0.0022 | 17354 | 20687.7 | — |
| `eval-003` | `requiere_revision` | 8 | 9612 | 2406 | 0.0022 | 17279 | 21296.1 | — |
| `eval-004` | `requiere_revision` | 8 | 9612 | 2202 | 0.0021 | 17449 | 21461.8 | — |
| `eval-005` | `requiere_revision` | 8 | 9612 | 2728 | 0.0024 | 19083 | 22406.3 | — |
| `eval-006` | `requiere_revision` | 8 | 9612 | 2288 | 0.0022 | 16944 | 20307.4 | — |
| `eval-007` | `requiere_revision` | 8 | 9612 | 1836 | 0.0019 | 15505 | 18701.2 | — |
| `eval-008` | `requiere_revision` | 8 | 9612 | 2038 | 0.0020 | 17815 | 21984.7 | — |
| `eval-009` | `requiere_revision` | 8 | 9612 | 2587 | 0.0024 | 18817 | 22605.0 | — |
| `eval-010` | `requiere_revision` | 8 | 9612 | 2642 | 0.0024 | 18598 | 21767.7 | — |
| `eval-011` | `requiere_revision` | 7 | 7761 | 1719 | 0.0017 | 13009 | 15651.3 | — |
| `eval-012` | `requiere_revision` | 6 | 6438 | 2192 | 0.0018 | 12959 | 15044.5 | — |
| `eval-013` | `error_procesamiento` | 5 | 4672 | 769 | 0.0009 | 8470 | 38242.3 | extraccion: respuesta_invalida |
| `eval-014` | `requiere_revision` | 6 | 6266 | 1575 | 0.0014 | 14090 | 16867.4 | — |
| `eval-015` | `requiere_revision` | 5 | 7042 | 1678 | 0.0017 | 13531 | 16628.7 | — |
| `eval-016` | `requiere_revision` | 5 | 7042 | 1774 | 0.0017 | 14149 | 17086.8 | — |
| `eval-017` | `requiere_revision` | 9 | 10134 | 3353 | 0.0029 | 21557 | 24932.2 | — |
| `eval-018` | `error_procesamiento` | 7 | 7235 | 1936 | 0.0018 | 16316 | 52104.2 | extraccion: respuesta_invalida |
| `eval-019` | `requiere_revision` | 9 | 10122 | 3160 | 0.0027 | 23003 | 28281.2 | — |
| `eval-020` | `requiere_revision` | 9 | 10134 | 3114 | 0.0027 | 23253 | 26745.5 | — |
| `eval-021` | `requiere_revision` | 9 | 11158 | 4062 | 0.0033 | 30101 | 33409.9 | — |
| `eval-022` | `requiere_revision` | 8 | 9612 | 2038 | 0.0020 | 16070 | 19198.3 | — |
| `eval-023` | `requiere_revision` | 8 | 9612 | 1912 | 0.0019 | 18064 | 22237.1 | — |
| `eval-024` | `requiere_revision` | 8 | 9612 | 2540 | 0.0023 | 20349 | 24244.9 | — |
| `eval-025` | `requiere_revision` | 8 | 9612 | 2124 | 0.0021 | 18185 | 21306.5 | — |
| `eval-026` | `requiere_revision` | 8 | 9612 | 2471 | 0.0023 | 17752 | 21165.6 | — |
| `eval-027` | `requiere_revision` | 8 | 9612 | 2918 | 0.0026 | 19460 | 22795.0 | — |
| `eval-028` | `requiere_revision` | 8 | 9612 | 1792 | 0.0019 | 15500 | 19685.4 | — |
| `eval-029` | `requiere_revision` | 8 | 9612 | 2476 | 0.0023 | 19867 | 23871.1 | — |
| `eval-030` | `requiere_revision` | 9 | 10923 | 2701 | 0.0026 | 21061 | 24858.7 | — |

### Análisis de fallas

Sin perturbaciones del simulador en la corrida real: las causas se derivan de la salida del modelo y del pipeline. Todos los ids de legajo y valores mostrados son sintéticos del dataset versionado.

#### Perturbaciones del simulador

No se aplicaron perturbaciones del simulador en la corrida real (`OcrFalso` usa el texto derivado del Ground truth sin ruido).

#### Peores campos (menor exact-match)

| Campo | Tipo de documento | N | Aciertos | Errores | Exactitud (IC 95 %) |
|---|---|---|---|---|---|
| `domicilio` | `dni` | 23 | 21 | 2 | 21/23 = 91.3 % (IC 95 % 73.2–97.6 %) |
| `fecha_nacimiento` | `dni` | 27 | 25 | 2 | 25/27 = 92.6 % (IC 95 % 76.6–97.9 %) |
| `apellidos` | `dni` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `empleador` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_emision` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_ingreso` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_vencimiento` | `dni` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `ingreso_neto` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `nombres` | `dni` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `numero_dni` | `dni` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `trabajador_cuil` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `trabajador_nombre` | `recibo_sueldo` | 28 | 26 | 2 | 26/28 = 92.9 % (IC 95 % 77.4–98.0 %) |
| `fecha_fin` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `fecha_firma` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `fecha_inicio` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `ingreso_declarado` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `inmueble_domicilio` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `locador_nombre` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `locatario_nombre` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `moneda` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |
| `monto_alquiler` | `contrato_alquiler` | 28 | 27 | 1 | 27/28 = 96.4 % (IC 95 % 82.3–99.4 %) |

#### Peores reglas (menor recall / más FP)

| Regla | TP | FP | FN | Precisión (IC 95 %) | Recall (IC 95 %) |
|---|---|---|---|---|---|
| `C02_calidad_no_legible` | 8 | 0 | 4 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/12 = 66.7 % (IC 95 % 39.1–86.2 %) |
| `R02_cuil_valido` | 7 | 0 | 2 | 7/7 = 100.0 % (IC 95 % 64.6–100.0 %) | 7/9 = 77.8 % (IC 95 % 45.3–93.7 %) |
| `C03_documento_fuera_de_paquete` | 8 | 0 | 2 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/10 = 80.0 % (IC 95 % 49.0–94.3 %) |
| `R05_ingreso_declarado_vs_recibo` | 9 | 0 | 2 | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/11 = 81.8 % (IC 95 % 52.3–94.9 %) |
| `R01_paquete_completo` | 5 | 0 | 1 | 5/5 = 100.0 % (IC 95 % 56.6–100.0 %) | 5/6 = 83.3 % (IC 95 % 43.6–97.0 %) |
| `R04_nombre_coherente` | 10 | 0 | 2 | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/12 = 83.3 % (IC 95 % 55.2–95.3 %) |
| `R06_ingreso_minimo` | 10 | 0 | 2 | 10/10 = 100.0 % (IC 95 % 72.2–100.0 %) | 10/12 = 83.3 % (IC 95 % 55.2–95.3 %) |
| `R08_dni_vigente` | 8 | 0 | 1 | 8/8 = 100.0 % (IC 95 % 67.6–100.0 %) | 8/9 = 88.9 % (IC 95 % 56.5–98.0 %) |
| `R07_fechas_contrato` | 9 | 0 | 1 | 9/9 = 100.0 % (IC 95 % 70.1–100.0 %) | 9/10 = 90.0 % (IC 95 % 59.6–98.2 %) |
| `R10_confianza_minima` | 0 | 27 | 0 | 0/27 = 0.0 % (IC 95 % 0.0–12.5 %) | — (N=0) |

#### Falsos positivos más frecuentes

| Regla | FP |
|---|---|
| `R10_confianza_minima` | 27 |

#### Ejemplos de errores en campos

Mostrando 20 de 33 errores de campo.

| Legajo | Documento | Campo | Esperado (GT) | Obtenido (pipeline) | Confianza / origen / causa | Causa / origen |
|---|---|---|---|---|---|---|
| `eval-013` | `dni_dorso` | `domicilio` | Calle Belgrano 812, Rosario, Santa Fe | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_dorso` | `fecha_vencimiento` | 2025-10-24 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_frente` | `apellidos` | Espinoza | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_frente` | `fecha_nacimiento` | 1999-05-17 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_frente` | `nombres` | Micaela | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_frente` | `numero_dni` | 37051474 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `empleador` | Servicios Médicos del Litoral S.R.L. | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `fecha_emision` | 2026-05-03 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `fecha_ingreso` | 2022-11-05 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `ingreso_neto` | 3352320.00 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `trabajador_cuil` | 23370514740 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `recibo` | `trabajador_nombre` | Espinoza Micaela | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `fecha_fin` | 2029-04-06 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `fecha_firma` | 2026-02-26 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `fecha_inicio` | 2026-04-07 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `ingreso_declarado` | 2402496.00 | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `inmueble_domicilio` | Calle Sarmiento 610, Mar del Plata, Buenos Aires | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `locador_nombre` | Domínguez Federico | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `locatario_nombre` | Espinoza Micaela | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `contrato` | `moneda` | ARS | — (ausente) | — / — / — | error de extracción del modelo o del Cruce/Confianza (corrida real, sin perturbaciones simuladas) |

#### Ejemplos de errores de clasificación

| Legajo | Documento | Tipo esperado → obtenido | Calidad esperada → obtenida | Causa |
|---|---|---|---|---|
| `eval-012` | `dni_dorso` | `dni` → `dni` | `borroso` → `legible` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `dni_frente` | `dni` → `dni` | `ilegible` → `borroso` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-015` | `otro_1` | `otro` → `otro` | `borroso` → `legible` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-016` | `otro_1` | `otro` → `otro` | `ilegible` → `borroso` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `dni_frente` | `dni` → `dni` | `ilegible` → `borroso` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-019` | `dni_frente` | `dni` → `dni` | `borroso` → `legible` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-019` | `otro_1` | `otro` → `otro` | `ilegible` → `borroso` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |
| `eval-021` | `dni_frente` | `dni` → `dni` | `ilegible` → `borroso` | error de clasificación del modelo (corrida real, sin perturbaciones simuladas) |

#### Ejemplos de reglas — falsos negativos

| Legajo | Regla | Esperado | Obtenido | Causa |
|---|---|---|---|---|
| `eval-012` | `C02_calidad_no_legible` | Hallazgo no conforme del oráculo: Hay documentos con calidad no legible: 2 (borroso). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `C02_calidad_no_legible` | Hallazgo no conforme del oráculo: Hay documentos con calidad no legible: 2 (ilegible). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `C03_documento_fuera_de_paquete` | Hallazgo no conforme del oráculo: Hay documentos fuera del paquete documental (tipo 'otro'): 3. | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R01_paquete_completo` | Hallazgo no conforme del oráculo: El paquete documental está incompleto: falta al menos un documento legible de contrato de alquiler. | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R02_cuil_valido` | Hallazgo no conforme del oráculo: El CUIL del recibo tiene un dígito verificador inválido (módulo 11). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R04_nombre_coherente` | Hallazgo no conforme del oráculo: No se puede verificar la coherencia de nombres entre recibo, DNI y contrato: faltan datos (contrato_alquiler.locatario_nombre). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R05_ingreso_declarado_vs_recibo` | Hallazgo no conforme del oráculo: No se puede verificar la diferencia entre el ingreso declarado y el ingreso neto del recibo: faltan datos (contrato_alquiler.ingreso_declarado). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R06_ingreso_minimo` | Hallazgo no conforme del oráculo: No se puede verificar el ingreso mínimo requerido: faltan datos (contrato_alquiler.moneda, contrato_alquiler.monto_alquiler). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R07_fechas_contrato` | Hallazgo no conforme del oráculo: No se puede verificar las fechas del contrato: faltan datos (contrato_alquiler.fecha_inicio, contrato_alquiler.fecha_fin, contrato_alquiler.fecha_firma). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-013` | `R08_dni_vigente` | Hallazgo no conforme del oráculo: El DNI está vencido: su fecha de vencimiento es anterior a la fecha de referencia. | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-015` | `C02_calidad_no_legible` | Hallazgo no conforme del oráculo: Hay documentos con calidad no legible: 2 (borroso). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `C02_calidad_no_legible` | Hallazgo no conforme del oráculo: Hay documentos con calidad no legible: 3 (ilegible), 4 (rotado). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `C03_documento_fuera_de_paquete` | Hallazgo no conforme del oráculo: Hay documentos fuera del paquete documental (tipo 'otro'): 4. | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `R02_cuil_valido` | Hallazgo no conforme del oráculo: El CUIL del recibo tiene un dígito verificador inválido (módulo 11). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `R04_nombre_coherente` | Hallazgo no conforme del oráculo: Los nombres del recibo, del DNI y del locatario del contrato no coinciden tras normalizar (se comparan sin mayúsculas, sin acentos, con espacios colapsados y sin importar el orden de las palabras). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `R05_ingreso_declarado_vs_recibo` | Hallazgo no conforme del oráculo: La diferencia entre el ingreso declarado en el contrato y el ingreso neto del recibo supera la tolerancia configurada (5 %). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `R06_ingreso_minimo` | Hallazgo no conforme del oráculo: El ingreso neto del recibo no alcanza el mínimo requerido (3 veces el monto del alquiler). | sin Excepción abierta en el pipeline | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |

#### Ejemplos de reglas — falsos positivos

| Legajo | Regla | Esperado | Obtenido | Causa |
|---|---|---|---|---|
| `eval-001` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 2 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-002` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 6 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 6 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 7 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 7 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 7 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-003` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 10 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 11 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 11 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 11 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-004` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 14 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 14 (DNI) tiene confianza baja: evidencia no verificable. El campo 'empleador' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_nombre' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_cuil' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_ingreso' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_emision' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'ingreso_neto' del documento 16 (recibo de sueldo) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-005` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 18 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-006` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 22 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-007` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 26 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 26 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 27 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 27 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 27 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-008` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 30 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 31 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 31 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 31 (DNI) tiene confianza baja: evidencia no verificable. El campo 'empleador' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_nombre' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_cuil' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_ingreso' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_emision' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'ingreso_neto' del documento 32 (recibo de sueldo) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-009` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 34 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-010` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 38 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 38 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-011` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 42 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-012` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 46 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 46 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-014` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 52 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 52 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-016` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'locador_nombre' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'locatario_nombre' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'inmueble_domicilio' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'monto_alquiler' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'moneda' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'fecha_inicio' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'fecha_fin' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'fecha_firma' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'ingreso_declarado' del documento 58 (contrato de alquiler) tiene confianza baja: evidencia no verificable. El campo 'empleador' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_nombre' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'trabajador_cuil' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_ingreso' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'fecha_emision' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. El campo 'ingreso_neto' del documento 60 (recibo de sueldo) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-017` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 62 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-019` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 72 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 72 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 73 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 73 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 73 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-020` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 77 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 78 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 78 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 78 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-021` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'fecha_vencimiento' del documento 82 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-022` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 87 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 88 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 88 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 88 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-023` | `R10_confianza_minima` | sin Hallazgo no conforme del oráculo | Excepción abierta: El campo 'numero_dni' del documento 91 (DNI) tiene confianza baja: evidencia no verificable. El campo 'fecha_vencimiento' del documento 91 (DNI) tiene confianza baja: evidencia no verificable. El campo 'numero_dni' del documento 92 (DNI) tiene confianza baja: evidencia no verificable. El campo 'apellidos' del documento 92 (DNI) tiene confianza baja: evidencia no verificable. El campo 'nombres' del documento 92 (DNI) tiene confianza baja: evidencia no verificable. | salida del modelo y reglas del pipeline (corrida real, sin perturbaciones simuladas) |

#### Legajos con error_procesamiento

| Legajo | Paso fallido | Código | Causa |
|---|---|---|---|
| `eval-013` | `extraccion` | `respuesta_invalida` | error del Proveedor o del pipeline (corrida real, sin perturbaciones simuladas) |
| `eval-018` | `extraccion` | `respuesta_invalida` | error del Proveedor o del pipeline (corrida real, sin perturbaciones simuladas) |

### Límites

- esta corrida real con OpenCode Go mide el modelo y el pipeline completo sobre el split `eval` congelado con N=30; no es producción ni un benchmark independiente.
- N chico: 30 legajos y 122 documentos sintéticos; los intervalos de Wilson son anchos y no reemplazan una medición con más casos.
- El dataset es sintético y de demostración (plantillas, nombres y montos inventados): no representa documentos reales ni PII real; los resultados no son asesoramiento legal.
- No es holdout ciego: se usó `dev` para desarrollo y ajuste de prompts; el split `eval` se usó para medir en esta corrida.
- Una sola corrida, un solo modelo (`deepseek-v4.1-flash` / `deepseek-v4.1-flash`) y una sola fecha UTC; no mide variabilidad entre corridas, proveedores ni modelos alternativos.
- El OCR de referencia es `OcrFalso` con el texto derivado del Ground truth sin perturbaciones (sin ruido): mide el modelo sobre texto visible perfecto y no mide OCR real (Tesseract) ni documentos reales.
- El costo (`list_cost`/`allowance` informados por OpenCode Go) y la latencia dependen del proveedor, del plan, de los precios de lista y de la red/host; no son una factura propia ni una latencia garantizada.
- El PDF del contrato se genera con ConvertidorPdfFalso (reportlab), no con LibreOffice real; no se resuelven Excepciones humanas ni se reintentan Pasos fallidos: los legajos con error o revisión quedan fuera de la métrica del contrato generado.
- Los parámetros de las reglas son los declarados en Condiciones y son decisiones de demostración (ADR 0011), no reglas legales de negocio.
