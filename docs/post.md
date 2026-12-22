# De legajos en papel a un pipeline agéntico con revisión humana: qué delegué y qué no

> **Estado:** Borrador — publicar requiere OK del owner (ADR 0004 del hub); no publicado.

## El problema

Trabajé años en automatización documental inmobiliaria con OCR, generación de DOCX/PDF y formularios que se transcribían a mano. Un Legajo de alquiler llega desordenado —DNI, recibo de sueldo, contrato, a veces un certificado o garantía—; cada Documento tiene su formato y calidad, el OCR solo no alcanza y la revisión humana queda lenta. DocAgent es mi respuesta para inmobiliarias, gestorías y equipos documentales: una v1 abierta, sintética, con Evaluaciones reproducibles y límites explícitos, no un producto en producción.

## Qué construí

DocAgent convierte un Paquete documental sintético (DNI, recibo de sueldo, contrato y `otro`) en un **Legajo** verificado y un **Contrato generado**. El pipeline persiste estado por **Paso** (Recepción, Clasificación, Extracción, Verificación, Generación), con clave de idempotencia y caché por Documento, en SQLite WAL.

La **Extracción** la hace un Proveedor multimodal real (OpenCode Go, `deepseek-v4.1-flash`): Campos extraídos con Evidencia (documento, página, fragmento, bbox) bajo contrato Pydantic estricto. Tesseract (`OcrFalso` en demo y Evaluación) entra en el **Cruce OCR** y la verificación de Evidencia. La **Confianza** no es la del modelo: se deriva del acuerdo Proveedor/OCR y de la Evidencia en la página citada (ADR 0003); si falta, abre una Excepción.

La **Verificación** es pura y determinística (`reglas@1`, R01–R11 y C01–C03); cada Hallazgo no conforme abre una **Excepción** en la **Bandeja de excepciones**.

Ningún camino de código aprueba un Legajo: sin Excepciones queda `listo_para_aprobacion` y solo la acción explícita de un **Operador** crea el **Snapshot aprobado** inmutable (ADR 0002). El Operador resuelve cada Excepción con motivo; puede aceptar reglas de política y clasificación con justificación (waiver), pero no `R01_paquete_completo`, `R10_confianza_minima` ni `R11_campo_requerido_faltante`, que exigen rechazar o fijar el valor canónico para que ningún waiver deje el Snapshot sin los Campos extraídos que la plantilla exige.

El **Contrato generado** (DOCX/PDF, `contrato_locacion@1`) sale solo del Snapshot aprobado (ADR 0010). La **Auditoría** es append-only: cadena de hashes SHA-256 por Legajo, ancla en la misma transacción, triggers anti `UPDATE`/`DELETE` y verificación de integridad (ADR 0008). Es una demostración sin validez legal.

## Cómo lo medí

El **Dataset sintético** `sintetico-v1` tiene 50 Legajos (20 `dev`, 30 `eval`), generador abierto y determinista, 122 Documentos y 582 Campos extraídos esperados en `eval`, con leyenda «MUESTRA SINTÉTICA — SIN VALIDEZ» y sin PII real (ADR 0005). El [reporte de evaluación](evaluacion-docagent.md) separa dos corridas del 22/12/2026:

- **Determinista** (`ProveedorFalso` + `OcrFalso` + `simulador@1`, semilla `20261222`, tasas del 5 %, sin red ni clave; mide pipeline, reglas y arnés, no un modelo): Campo extraído 542/582 = 93.1 % (IC 95 % 90.8–94.9 %); Tasa straight-through 2/30 = 6.7 % (IC 95 % 1.8–21.3 %); costo USD 0.00.
- **Real** (OpenCode Go, `deepseek-v4.1-flash`, r2: 28/30 Legajos completados y 2 en `error_procesamiento` por `respuesta_invalida` en Extracción, `OcrFalso` sin perturbaciones): Campo extraído 549/582 = 94.3 % (IC 95 % 92.1–95.9 %); tipo 122/122 = 100.0 % (IC 95 % 96.9–100.0 %); calidad 114/122 = 93.4 % (IC 95 % 87.6–96.6 %); detección precisión 96/123 = 78.0 % (IC 95 % 69.9–84.5 %) y recall 96/113 = 85.0 % (IC 95 % 77.2–90.4 %); straight-through 0/30 = 0.0 % (IC 95 % 0.0–11.4 %), 28/30 en `requiere_revision`, 2/30 en `error_procesamiento`, 123 Excepciones abiertas (media 4.1, mediana 3.5, máximo 12) y 0 Contratos evaluados (N=0); fugas 0/20 = 0.0 % (IC 95 % 0.0–16.1 %); costo `list_cost` USD 0.07246586 (`uso_proveedor` 0.06499398).

Las proporciones llevan N e IC 95 % Wilson; condiciones y detalle, en el reporte.

## El hallazgo incómodo: el cuello de botella no es la Extracción

La Extracción parece resuelta: 94.3 % de Campos correctos y 100.0 % de tipos. Pero ningún Legajo llegó a `listo_para_aprobacion`: 28 requirieron revisión y 2 fallaron en Extracción (`respuesta_invalida`), y las 123 Excepciones no son solo errores de Extracción. Los 27 falsos positivos son todos de `R10_confianza_minima`; la precisión de 78.0 % está traccionada por ellos, con recall 85.0 % y fugas 0/20.

`R10` no mide acuerdo con el Ground truth: marca Campos con Confianza baja; 27 Legajos tuvieron al menos uno con Evidencia no verificable o discrepancia Proveedor/OCR. El oráculo asume Confianza alta, así que `R10` no tiene positivos por construcción y cada Excepción suya es falso positivo. La calidad de 93.4 % muestra errores en `borroso`/`ilegible`, y los dos Legajos sin Extracción explican parte de los 17 falsos negativos; peor caso `C02_calidad_no_legible`, recall 8/12 = 66.7 % (IC 95 % 39.1–86.2 %).

La consecuencia: la Confianza derivada y la revisión humana son el cuello de botella, no la Extracción. Preferí falsos positivos antes que fugas, pero no medí cuánto tarda un Operador en resolver esas 4.1 Excepciones promedio; antes de mejorar el prompt, separaría las Excepciones por causa y mediría el trabajo humano.

## Decisiones difíciles y trade-offs

- **No auto-aprobar.** Un umbral sobre Confianza sería una falsa garantía: es derivada y no está calibrada; un falso negativo de la Verificación llegaría al Contrato generado sin que nadie lo mire. Por eso 0/30 straight-through es aceptable en v1 (ADR 0002).
- **Waiver acotado.** Permitir waivers en `R01`, `R10` o `R11` dejaría un Snapshot sin los Campos extraídos que la plantilla exige; el Operador debe rechazar o fijar el valor.
- **Presupuesto sin reservas en v1.** Las llamadas son secuenciales y el tope se evalúa antes de cada una; una en curso puede excederlo como máximo en su propio costo. Con USD 1.8 de tope de corrida y USD 0.25 por Legajo, la corrida real gastó USD 0.07246586 de `list_cost` (USD 0.0650 en `uso_proveedor`), pero el mecanismo no sirve para workers concurrentes ni crashes entre llamada y registro. Reservas atómicas, PostgreSQL, cola durable, fencing y OTel son P6 (ADRs 0012–0016), aceptados y no implementados.
- **`OcrFalso` derivado del Ground truth.** El OCR de referencia fue texto perfecto del Ground truth, sin ruido: aísla al modelo, pero no mide Tesseract real, layouts ni Documentos reales; el PDF usó `ConvertidorPdfFalso`. No presento esto como el sistema completo.

## Límites honestos y qué haría distinto

N=30 Legajos sintéticos, 122 Documentos, una corrida versionada y un modelo; 2/30 Legajos quedaron en `error_procesamiento` por `respuesta_invalida` en Extracción y quedan fuera de la métrica de contrato; `eval` no es holdout ciego porque usé `dev` para desarrollar; los IC de Wilson son anchos; no hay pilotos, deploy público, uso en producción ni autenticación real, y la demo corre local con Docker. La corrida determinista no mide la calidad de un modelo y la real no mide OCR real.

Haría distinto: medir temprano el costo humano de la revisión; probar Tesseract real con ruido antes de concluir sobre Confianza y `R10`, separando sus falsos positivos; y buscar antes de P6 un piloto acotado con Documentos reales autorizados (privacidad, retención, roles). P6 (PostgreSQL, cola durable, reservas, OTel) solo se justifica si ese uso existe; el repo se reproduce local con `docker compose up`, `seed` y `make eval` sin clave.

## Notas de publicación

**Estado:** Borrador — publicar requiere OK del owner (ADR 0004 del hub); no publicado. Este texto y `docs/post.en.md` son borradores; nada se anunció.

**Títulos alternativos:**

- De OCR + formularios a un pipeline agéntico con verificación y revisión humana
- Lo que medí cuando el modelo acertó 94.3 % y ningún Legajo se aprobó solo
- Confianza derivada, reglas determinísticas y HITL: qué delegar a un modelo documental (y qué no)

**Resumen / excerpt:** Un Legajo de alquiler no falla por el OCR: falla porque nadie sabe qué hacer con la discrepancia. DocAgent separa Extracción, Confianza por Cruce OCR y Verificación `reglas@1`; el modelo real acertó 549/582 = 94.3 % de Campos extraídos, pero la Tasa straight-through fue 0/30 y los 27 falsos positivos fueron de `R10_confianza_minima`.

**Canales propuestos (no ejecutados):** LinkedIn (post corto con enlaces) y Dev.to (post técnico en español, con el resumen en inglés). Opcionalmente, un boletín técnico; no hay demo pública.

**Imágenes y diagramas sugeridos (sin generar):**

- Diagrama de arquitectura del README en PNG 1200×630.
- Captura de la Bandeja de excepciones con `demo-discrepancia` (candidatos `proveedor`/`ocr` y Evidencia), con leyenda «datos sintéticos».
- Tarjeta con resultados reales/deterministas o barras con IC 95 %.

**Enlaces internos:** [README](../README.md) · [Evaluación](evaluacion-docagent.md) · [Dataset](../data/sintetico/v1/README.md) · [Resumen EN](post.en.md) · ADRs [0002](adr/0002-sin-aprobacion-automatica.md), [0003](adr/0003-confianza-por-cruce-llm-ocr.md), [0005](adr/0005-datos-sinteticos-y-redaccion-de-pii.md), [0008](adr/0008-auditoria-append-only-cadena-de-hashes.md), [0009](adr/0009-proveedor-compatible-openai-intercambiable.md), [0010](adr/0010-generacion-solo-desde-snapshot-aprobado.md), [0011](adr/0011-reglas-negocio-configurables-defaults-demo.md), [0017](adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md) y [0012–0016](adr/) (P6 no implementado).
