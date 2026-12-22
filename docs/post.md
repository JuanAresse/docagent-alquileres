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
- **Real** (OpenCode Go, `deepseek-v4.1-flash`, una corrida, `OcrFalso` derivado del Ground truth sin perturbaciones): Campo extraído 579/582 = 99.5 % (IC 95 % 98.5–99.8 %); tipo 122/122 = 100.0 % (IC 95 % 96.9–100.0 %); calidad 115/122 = 94.3 % (IC 95 % 88.6–97.2 %); detección precisión 112/141 = 79.4 % (IC 95 % 72.0–85.3 %) y recall 112/113 = 99.1 % (IC 95 % 95.2–99.8 %); Tasa straight-through 0/30 = 0.0 % (IC 95 % 0.0–11.4 %), con 30/30 Legajos en `requiere_revision`, 141 Excepciones abiertas (media 4.7, mediana 4.5, máximo 12) y 0 Contratos generados evaluados (N=0); Tasa de fugas 0/20 = 0.0 % (IC 95 % 0.0–16.1 %); costo USD 0.1477 (0.14770694 medido).

Las proporciones llevan N e IC 95 % Wilson; condiciones y detalle, en el reporte.

## El hallazgo incómodo: el cuello de botella no es la Extracción

La Extracción parece resolverse: el modelo real logró 99.5 % de Campos extraídos correctos y 100.0 % de tipos. Pero ningún Legajo llegó a `listo_para_aprobacion` y las 141 Excepciones no son errores de Extracción. Los 29 falsos positivos reales son todos de `R10_confianza_minima`; la precisión de 79.4 % está traccionada por ellos, mientras el recall es 99.1 % y las fugas quedan en 0/20.

`R10` no mide acuerdo con el Ground truth: marca Campos extraídos con Confianza baja; 29 Legajos tuvieron al menos un campo con Evidencia no verificable o discrepancia Proveedor/OCR. El oráculo asume Confianza alta sobre el Ground truth, así que `R10` no tiene positivos por construcción y cada Excepción suya cuenta como falso positivo. Además, la calidad de 94.3 % muestra errores del modelo en calidad (`ilegible`→`borroso` y `borroso`→`legible`), incluido el que produjo el único falso negativo (`C02_calidad_no_legible`, recall 11/12 = 91.7 %, IC 95 % 64.6–98.5 %).

La consecuencia: la Confianza derivada y la revisión humana son el cuello de botella, no la Extracción. Preferí falsos positivos de revisión antes que fugas, pero no medí cuánto tarda un Operador en resolver esas 4.7 Excepciones promedio. Antes de «mejorar el prompt para bajar el número», separaría las Excepciones por causa y mediría el trabajo humano.

## Decisiones difíciles y trade-offs

- **No auto-aprobar.** Un umbral sobre Confianza sería una falsa garantía: es derivada y no está calibrada; un falso negativo de la Verificación llegaría al Contrato generado sin que nadie lo mire. Por eso 0/30 straight-through es aceptable en v1 (ADR 0002).
- **Waiver acotado.** Permitir waivers en `R01`, `R10` o `R11` dejaría un Snapshot sin los Campos extraídos que la plantilla exige; el Operador debe rechazar o fijar el valor.
- **Presupuesto sin reservas en v1.** Las llamadas son secuenciales y el tope se evalúa antes de cada una; una en curso puede excederlo como máximo en su propio costo. Con USD 2 de tope de corrida y USD 0.25 por Legajo, la corrida real gastó USD 0.1477, pero el mecanismo no sirve para workers concurrentes ni crashes entre llamada y registro. Reservas atómicas, PostgreSQL, cola durable, fencing y OTel son P6 (ADRs 0012–0016), aceptados y no implementados.
- **`OcrFalso` derivado del Ground truth.** El OCR de referencia fue texto perfecto del Ground truth, sin ruido: aísla al modelo, pero no mide Tesseract real, layouts ni Documentos reales; el PDF usó `ConvertidorPdfFalso`. No presento estos números como el sistema completo.

## Límites honestos y qué haría distinto

N=30 Legajos sintéticos, 122 Documentos, una corrida y un modelo; `eval` no es holdout ciego porque usé `dev` para desarrollar; los IC de Wilson son anchos; no hay pilotos, deploy público, uso en producción ni autenticación real, y la demo corre local con Docker. La corrida determinista no mide la calidad de un modelo y la real no mide OCR real.

Haría distinto: medir temprano el costo humano de la revisión; probar Tesseract real con ruido antes de concluir sobre Confianza y `R10`, separando sus falsos positivos en el reporte; y buscar antes de P6 un piloto acotado con Documentos reales autorizados (privacidad, retención, roles). P6 (PostgreSQL, cola durable, reservas de presupuesto, OTel) solo se justifica si ese uso existe; el repo hoy se reproduce local con `docker compose up`, `seed` y `make eval` sin clave.

## Notas de publicación

**Estado:** Borrador — publicar requiere OK del owner (ADR 0004 del hub); no publicado. Este texto y `docs/post.en.md` son borradores; nada se anunció.

**Títulos alternativos:**

- De OCR + formularios a un pipeline agéntico con verificación y revisión humana
- Lo que medí cuando el modelo acertó 99.5 % y ningún Legajo se aprobó solo
- Confianza derivada, reglas determinísticas y HITL: qué delegar a un modelo documental (y qué no)

**Resumen / excerpt:** Un Legajo de alquiler no falla por el OCR: falla porque nadie sabe qué hacer con la discrepancia. DocAgent separa Extracción, Confianza por Cruce OCR y Verificación `reglas@1`; el modelo real acertó 579/582 = 99.5 % de Campos extraídos, pero la Tasa straight-through fue 0/30 y todos los falsos positivos fueron de `R10_confianza_minima`.

**Canales propuestos (no ejecutados):** LinkedIn (post corto con enlaces) y Dev.to (post técnico en español, con el resumen en inglés). Opcionalmente, un boletín técnico; no hay demo pública.

**Imágenes y diagramas sugeridos (sin generar):**

- Diagrama de arquitectura del README en PNG 1200×630.
- Captura de la Bandeja de excepciones con `demo-discrepancia` (candidatos `proveedor`/`ocr` y Evidencia), con leyenda «datos sintéticos».
- Tarjeta con resultados reales/deterministas o barras con IC 95 %.

**Enlaces internos:** [README](../README.md) · [Evaluación](evaluacion-docagent.md) · [Dataset](../data/sintetico/v1/README.md) · [Resumen EN](post.en.md) · ADRs [0002](adr/0002-sin-aprobacion-automatica.md), [0003](adr/0003-confianza-por-cruce-llm-ocr.md), [0005](adr/0005-datos-sinteticos-y-redaccion-de-pii.md), [0008](adr/0008-auditoria-append-only-cadena-de-hashes.md), [0009](adr/0009-proveedor-compatible-openai-intercambiable.md), [0010](adr/0010-generacion-solo-desde-snapshot-aprobado.md), [0011](adr/0011-reglas-negocio-configurables-defaults-demo.md), [0017](adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md) y [0012–0016](adr/) (P6 no implementado).
