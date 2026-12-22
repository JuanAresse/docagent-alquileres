# Evaluación de DocAgent — corrida determinista

> Archivo generado por `docagent eval` (o `make eval`) desde el JSON crudo `docs/eval/determinista.json`; no editar a mano. Dataset sintético: todos los legajos, ids y valores son ficticios y sin PII real.

Esta es la corrida determinista del split `eval` con ProveedorFalso, OcrFalso y ConvertidorPdfFalso, sin red ni clave. Mide el pipeline real (Recepción → Clasificación → Extracción → Verificación → Aprobación sintética → Generación) sobre el dataset versionado; la corrida real con OpenCode Go queda pendiente para el ticket 12 (ver la última sección).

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
| Latencia de pared total por legajo (p50 / p95) | 697.1 / 1010.8 ms | 30 | overhead propio del pipeline y arnés; no determinista |

## Condiciones

- **Fecha de la corrida**: `2026-12-22T02:32:44Z`.
- **Commit evaluado**: `df138c294f776b79a8ad60181b7793380a6002ae`.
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
| `recepcion` | 30 | 44.2 | 64.6 | 1416.4 |
| `procesamiento` | 30 | 647.8 | 867.8 | 20404.1 |
| `aprobacion` | 2 | 97.2 | 100.8 | 194.4 |
| `generacion` | 2 | 194.7 | 199.6 | 389.5 |
| `total` | 30 | 697.1 | 1010.8 | 22624.7 |

### Uso del Proveedor por Paso (desde `uso_proveedor` del detalle)

| Paso | Legajos | Llamadas | Tokens entrada | Tokens salida | Costo estimado USD | Latencia Proveedor total (ms) | p50 por legajo (ms) | p95 por legajo (ms) |
|---|---|---|---|---|---|---|---|---|
| `clasificacion` | 30 | 122 | 0 | 0 | 0.0000 | 0 | 0.0 | 0.0 |
| `extraccion` | 30 | 111 | 0 | 0 | 0.0000 | 0 | 0.0 | 0.0 |

### Totales y distribución por legajo

- Llamadas registradas en `uso_proveedor`: **233** (adaptador ProveedorFalso: 233; adaptador OcrFalso: 111).
- Tokens de entrada: **0**; tokens de salida: **0**; costo estimado: **USD 0.0000**; latencia informada por el Proveedor: **0 ms**.
- Por legajo (N=30): latencia de pared total p50 **697.1 ms**, p95 **1010.8 ms**; llamadas p50 **8.0**, p95 **9.0**; tokens de entrada/salida totales **0/0**; costo total **USD 0.0000**; latencia del Proveedor p50/p95 **0.0/0.0 ms**.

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

## Corrida real — pendiente de clave OpenCode Go (ticket 12)

La corrida real con OpenCode Go sobre el split `eval` congelado no se ejecutó en este ticket: queda **pendiente de clave OpenCode Go** y se habilita en el ticket 12. Esta sección no reporta números reales ni simulados como reales.

Comando previsto (requiere `OPENCODE_API_KEY` en el entorno o `.env.local` y presupuesto acotado):

```bash
make eval-real
docagent eval --proveedor opencode-go --split eval
```
