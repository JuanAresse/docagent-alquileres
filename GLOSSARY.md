# DocAgent — Alquileres

Contexto único del pipeline de ingreso documental para alquileres: convierte
una carpeta de documentos sintéticos de un postulante en un **Legajo**
verificado y un **Contrato generado** listo para revisión humana.

## Language

### Legajo y paquete

**Legajo**:
Expediente de una solicitud de alquiler. Reúne el **Paquete documental**, los
**Campos extraídos**, los **Hallazgos**, las **Resoluciones humanas**, el
**Snapshot aprobado** y el **Contrato generado**.
_Avoid_: caso, solicitud, expediente, aplicación

**Paquete documental**:
Conjunto mínimo de documentos que debe contener un **Legajo** en la v1: un
**DNI**, un **Recibo de sueldo** y un **Contrato de alquiler**.
_Avoid_: carpeta, kit, bundle

**Documento**:
Archivo original recibido dentro de un **Legajo** (PDF o imagen), identificado
por su hash SHA-256. Su **Tipo de documento** y su **Calidad** se determinan en
la **Clasificación**.
_Avoid_: archivo, adjunto, ficha

**Tipo de documento**:
Categoría de un **Documento**: DNI, recibo de sueldo, contrato de alquiler u
otro. Solo los tres primeros pertenecen al **Paquete documental**.
_Avoid_: clase, categoría

**Calidad**:
Estado de legibilidad de un **Documento**: legible, rotado, borroso o
ilegible.
_Avoid_: estado, condición

**Procedencia**:
Registro del origen de un **Documento**: nombre original, tamaño, hash
SHA-256, fecha y hora de recepción y **Operador** que lo cargó.
_Avoid_: metadata, origen

**Duplicado**:
**Documento** cuyo hash SHA-256 ya existe en el mismo **Legajo**. Se registra
una sola vez y no cuenta dos veces para el **Paquete documental**.
_Avoid_: repetido, copia

**Fecha de referencia**:
Fecha contra la que se evalúan las vigencias de un **Legajo**: por defecto la
fecha de recepción, o una fecha explícita informada al recibirlo.
_Avoid_: fecha actual, hoy

### Pipeline

**Recepción**:
Primer **Paso** del pipeline: valida, almacena y registra la **Procedencia** de
los **Documentos** de un **Legajo** y detecta **Duplicados**.
_Avoid_: intake, ingesta, carga

**Clasificación**:
**Paso** que asigna a cada **Documento** su **Tipo de documento** y su
**Calidad**.
_Avoid_: categorización

**Extracción**:
**Paso** que obtiene los **Campos extraídos** de cada **Documento** del
**Paquete documental**, con su **Evidencia** y su **Confianza**.
_Avoid_: parsing, OCR (el OCR es solo una fuente de la Extracción)

**Verificación**:
**Paso** determinístico que aplica las **Reglas de verificación** sobre los
**Campos extraídos** y produce **Hallazgos**.
_Avoid_: validación, chequeo

**Generación**:
**Paso** que produce el **Contrato generado** a partir del **Snapshot
aprobado** y de una plantilla versionada.
_Avoid_: emisión, render

**Paso**:
Etapa ejecutable del pipeline (**Recepción**, **Clasificación**, **Extracción**,
**Verificación**, **Generación**). Cada **Paso** persiste su estado, versión y
resultado, y es idempotente: repetirlo con las mismas entradas no repite
efectos ni llamadas al **Proveedor**.
_Avoid_: etapa, job, tarea, step

**Estado del legajo**:
Situación persistida de un **Legajo**: ingresado, en procesamiento, requiere
revisión, listo para aprobación, error de procesamiento, aprobado, contrato
generado o rechazado.
_Avoid_: status

### Extracción y verificación

**Campo extraído**:
Dato obtenido de un **Documento** (por ejemplo, ingreso neto, monto del
alquiler o fecha de inicio) con su valor canónico, su **Evidencia** y su
**Confianza**.
_Avoid_: dato, atributo, campo

**Evidencia**:
Sustento de un **Campo extraído** en el **Documento** original: documento,
página, fragmento de texto y, cuando está disponible, coordenadas (bbox) del
fragmento en la página.
_Avoid_: cita, fuente

**Confianza**:
Grado de certeza de un **Campo extraído**: alta, media o baja. Se deriva del
acuerdo entre el **Proveedor** y el **Cruce OCR** y de que la **Evidencia** se
encuentre en la página; no es la confianza autodeclarada por el modelo.
_Avoid_: score, probabilidad

**Cruce OCR**:
Comparación entre lo extraído por el **Proveedor** y lo obtenido por el motor
OCR (Tesseract) sobre el mismo **Documento**. Una discrepancia baja la
**Confianza** y produce un **Hallazgo**.
_Avoid_: doble OCR, validación cruzada

**Regla de verificación**:
Regla determinística y versionada que compara **Campos extraídos** entre sí o
contra parámetros configurados (por ejemplo, ingreso neto ≥ 3 × monto del
alquiler). Devuelve conforme, discrepancia o no verificable.
_Avoid_: validación, check, regla de negocio

**Hallazgo**:
Resultado de una **Regla de verificación** o de la **Clasificación** sobre un
**Legajo**: conforme, discrepancia o no verificable, con la regla que lo
produjo y su explicación.
_Avoid_: error, alerta, observación

**Excepción**:
**Hallazgo** no conforme que requiere una **Resolución humana** en la
**Bandeja de excepciones**. Mientras está abierta impide aprobar el **Legajo**.
_Avoid_: incidencia, pendiente

**Legajo sin excepciones**:
**Legajo** procesado que no tiene **Excepciones** abiertas. Puede aprobarse con
una sola acción humana, pero nunca se aprueba automáticamente. La proporción
de legajos en este estado se reporta como **Tasa straight-through**.
_Avoid_: aprobación automática, auto-aprobado

### Revisión humana y salida

**Operador**:
Persona humana identificada que carga **Legajos**, resuelve **Excepciones**,
aprueba o rechaza y genera el **Contrato generado**. Toda acción suya queda en
la **Auditoría**.
_Avoid_: usuario, revisor, analista

**Bandeja de excepciones**:
Vista de trabajo del **Operador** donde se listan los **Legajos** con
**Excepciones** abiertas y se muestran con su **Evidencia** para resolverlas.
_Avoid_: cola, inbox, panel

**Resolución humana**:
Decisión del **Operador** sobre una **Excepción**: asignar un valor (elegir
entre candidatos o corregir), aceptarla con justificación o rechazar el
**Legajo**. Siempre requiere motivo y queda auditada.
_Avoid_: corrección, override, aprobación

**Snapshot aprobado**:
Versión inmutable y con hash de los datos canónicos de un **Legajo** en el
momento en que el **Operador** lo aprueba. Es la única fuente de datos del
**Contrato generado**.
_Avoid_: datos finales, versión aprobada

**Contrato generado**:
Documento DOCX y su PDF, producidos a partir de una plantilla versionada y del
**Snapshot aprobado**, con versión, hash y registro de quién aprobó.
_Avoid_: contrato final, salida

**Rechazo**:
Decisión humana que cierra un **Legajo** como rechazado; el **Legajo**
rechazado no se procesa, aprueba ni genera contrato.
_Avoid_: descarte, anulación

**Auditoría**:
Registro append-only de eventos de un **Legajo** (pasos, proveedor y modelo,
confianza, resoluciones humanas, aprobaciones, generación) con actor,
fecha/hora y cadena de hashes que permite detectar alteraciones.
_Avoid_: log, historial, trazabilidad

### Plataforma

**Proveedor**:
Adaptador compatible con la API de OpenAI que clasifica documentos y extrae
campos. En este repo hay dos: el proveedor real (OpenCode Go) y el
**ProveedorFalso**.
_Avoid_: LLM, modelo (el modelo es configuración del Proveedor)

**ProveedorFalso**:
Adaptador determinista que responde desde fixtures o desde el **Ground truth**
con perturbaciones sembradas; permite tests y evals sin red ni clave.
_Avoid_: mock, stub

**Ground truth**:
Respuesta esperada de un **Legajo** del **Dataset sintético**: tipos y
calidades de sus **Documentos**, **Campos extraídos** canónicos, evidencias e
**Inconsistencias inyectadas**.
_Avoid_: golden, etiqueta

**Dataset sintético**:
Conjunto versionado de **Legajos** ficticios (documentos, ground truth y
manifiesto con hash) producido por el generador abierto del repo. Cero PII
real.
_Avoid_: corpus, datos de prueba

**Inconsistencia inyectada**:
Error conocido que el generador del **Dataset sintético** introduce a propósito
en un **Legajo** (por ejemplo, un CUIL que no coincide con el DNI) y que una
**Regla de verificación** debería detectar.
_Avoid_: error artificial, defecto

**Evaluación**:
Medición reproducible sobre el split de evaluación del **Dataset sintético**
con un **Proveedor** dado (determinista con **ProveedorFalso** o real con
OpenCode Go), con métricas, N, intervalos de confianza y condiciones
registradas.
_Avoid_: benchmark, test (los tests verifican comportamiento; la Evaluación
mide calidad)
