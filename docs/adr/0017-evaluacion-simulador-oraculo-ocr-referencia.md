# 0017 — Evaluación reproducible: simulador sembrado, oráculo sobre Ground truth y OCR de referencia sin ruido

**Estado:** aceptado en Fase B (22/12/2026) como decisión de P3 (tickets 11 y 12). Implementado en `docagent.evals` y versificado en `docs/evaluacion-docagent.md` + `docs/eval/*.json`.

## Contexto

La v1 necesitaba separar dos preguntas que suelen confundirse: si el pipeline,
las reglas y el arnés funcionan de forma reproducible, y qué mide un modelo
real sobre el split `eval` congelado. Sin una corrida determinista no se puede
distinguir un error del pipeline de un error del modelo; sin una corrida real,
un `ProveedorFalso` podría presentarse como si midiera calidad de un LLM. El
presupuesto de Fase B es acotado (sin claves pagas nuevas) y el dataset es
sintético, con Ground truth e inconsistencias inyectadas.

## Decisión

1. **Corrida determinista con `ProveedorFalso` + `OcrFalso` + simulador.** El
   simulador versionado `simulador@1` (semilla `20261222`; tasas declaradas de
   5 % para campo omitido, error de clasificación, valor erróneo y error OCR)
   deriva respuestas del Ground truth del split `eval` (30 Legajos, 122
   Documentos, 582 campos esperados). Se ejecuta el pipeline real con
   `ConvertidorPdfFalso`, base y directorio temporales, sin red ni clave, y se
   reportan tokens/costo/latencia simbólicos (0) más el overhead de pared del
   pipeline y del arnés. Sus números son reproducibles con `make eval` /
   `docagent eval --proveedor falso`.
2. **Oráculo sobre Ground truth, no sobre la salida del Proveedor.** El oráculo
   de cada Legajo son los Hallazgos no conformes (`discrepancia` o
   `no_verificable`) que el Verificador puro produce con `ConfigReglas()` por
   defecto sobre los Documentos y campos del Ground truth (confianza alta, sin
   waivers). La detección de inconsistencias compara `(legajo, regla)` con
   Excepción abierta del pipeline contra ese oráculo; las `discrepancias`
   deben igualar las `inconsistencias_inyectadas` y los Legajos limpios no
   deben producir Hallazgos no conformes. Los `no_verificable` derivados de
   paquetes incompletos (`R01_paquete_completo`) forman parte del oráculo y se
   reportan aparte.
3. **Corrida real con OpenCode Go y OCR de referencia sin ruido.** La corrida
   real usa `ProveedorOpenCodeGo` (modelo configurable; por defecto y en la
   corrida versionada `deepseek-v4.1-flash`) con `OcrFalso` alimentado por el
   texto derivado del Ground truth **sin perturbaciones** del simulador, reloj
   fijo `2026-12-22T12:00:00Z` y presupuesto acotado (USD 2,00 por corrida y
   USD 0,25 por Legajo en la corrida versionada). Se reporta solo lo medido en
   `docs/eval/real-opencode.json`: extracción, clasificación, detección,
   straight-through/fugas, contrato generado (N=0 si ningún Legajo llega a
   `listo_para_aprobacion`), costo real (`list_cost`/`allowance`), tokens,
   `usage.opencode` cotejado con `uso_proveedor` y latencia p50/p95.
4. **Dos secciones separadas y regenerables desde JSON crudo.** El reporte
   `docs/evaluacion-docagent.md` se genera desde `docs/eval/determinista.json`
   y `docs/eval/real-opencode.json` (sin editar a mano), conserva la sección
   determinista y la real por separado, y declara condiciones, N, IC 95 % de
   Wilson para proporciones, semilla, commit evaluado y límites. Si no hubiera
   corrida real versionada, la sección real queda «pendiente de clave OpenCode
   Go» sin números simulados.
5. **Límites explícitos.** N=30 Legajos sintéticos; una sola corrida y un solo
   modelo en la real; `OcrFalso` sin ruido no mide Tesseract ni documentos
   reales; el split `eval` no es holdout ciego (se usó `dev` para desarrollo);
   no es producción ni benchmark independiente; las tasas del simulador son
   parámetros de diseño, no errores medidos de un LLM; los Legajos que
   requieren revisión no se aprueban en la evaluación.

## Alternativas consideradas

- **Una sola corrida con `ProveedorFalso`:** barata, pero no mide el modelo
  real y podría venderse como si lo hiciera.
- **Solo corrida real:** el costo y la no determinación impiden reproducir el
  pipeline y aislar errores de reglas/arnés.
- **Oráculo a partir del ProveedorFalso:** confundiría el error del simulador
  con la verdad esperada; el Verificador sobre el Ground truth es una fuente
  independiente y determinística.
- **OCR real (Tesseract) en la corrida real:** habría mezclado errores de OCR
  con errores del modelo y sumado una fuente de variabilidad no controlada; se
  documenta como límite y queda para una evaluación posterior.
- **Publicar solo el número agregado:** oculta qué campo/regla falla; el
  reporte conserva análisis de fallas con ejemplos sintéticos y peores casos.

## Consecuencias

- `make eval` regenera `docs/eval/determinista.json` y el reporte sin red ni
  clave; `make eval-real` requiere `OPENCODE_API_KEY` y presupuesto acotado.
- Toda corrida registra fecha, commit, hash del manifiesto, versión de reglas,
  prompts, proveedor, modelos, semilla y presupuestos en el JSON crudo.
- Las decisiones de metodología quedan separadas de las de dominio (ADRs
  0001–0011) y de las preparaciones de P6 (ADRs 0012–0016).
- Cualquier cambio posterior de prompts, reglas o configuración debe reportar
  una nueva corrida sin sobrescribir la anterior; los resultados reales
  negativos (0 contratos evaluados) se publican como tales.
