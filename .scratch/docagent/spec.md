Status: ready-for-agent

# DocAgent — Especificación v1 (ingreso documental agéntico para alquileres)

## Problem Statement

En una inmobiliaria o gestoría, el legajo de un postulante a alquiler llega
como una carpeta de documentos heterogéneos: DNI, recibo de sueldo y contrato
de alquiler. El circuito habitual —OCR, formularios, carga manual y revisión a
ojo— es lento, propenso a errores y deja poca trazabilidad de quién decidió
qué. Los errores caros no son solo los de lectura: un nombre que no coincide,
un ingreso declarado que no está respaldado por el recibo o un contrato con
fechas imposibles pueden pasar inadvertidos y terminar en un contrato firmado.

Para quien construye y evalúa el sistema (y para un agente de código que lo
implementa) hoy no existe nada: ni repositorio, ni especificación, ni corpus
sintético reproducible, ni forma de medir si el pipeline mejora o empeora. Y
cualquier solución que se apoye solo en un LLM sin verificación determinística,
sin evidencia y sin revisión humana no es confiable: el modelo puede leer mal,
inventar un campo o estar de acuerdo consigo mismo.

## Solution

**DocAgent** es un pipeline con estado que convierte una carpeta de documentos
(PDF o imágenes, sueltos o en ZIP) en un **Legajo** verificado y un **Contrato
generado** listo para revisión, con supervisión humana en cada decisión
irreversible:

- **Recepción**: valida y almacena los **Documentos** con su **Procedencia**
  (hash SHA-256, nombre, tamaño, fecha/hora, **Operador**), detecta
  **Duplicados** y fija la **Fecha de referencia**.
- **Clasificación** y **Calidad**: cada documento se clasifica como DNI, recibo
  de sueldo, contrato de alquiler u `otro`, y como legible, rotado, borroso o
  ilegible.
- **Extracción** estructurada con **Evidencia** (documento, página, fragmento y
  bbox cuando existe) usando un **Proveedor** multimodal/PDF (OpenCode Go) y
  **Cruce OCR** con Tesseract; la **Confianza** (alta, media, baja) se deriva
  del acuerdo entre fuentes y de la evidencia, no de lo que declare el modelo.
- **Verificación** determinística y versionada: paquete completo, CUIL válido y
  coherente con el DNI, nombres coherentes entre documentos, ingreso declarado
  vs. recibo, regla ingreso ≥ 3 × alquiler, fechas del contrato, vigencia de DNI
  y recibo, confianza mínima y campos requeridos.
- **Bandeja de excepciones (HITL)**: cada **Hallazgo** no conforme es una
  **Excepción** abierta que el **Operador** ve con su evidencia y resuelve
  (asignar valor, aceptar con justificación o rechazar el legajo). No existe
  aprobación automática: un legajo sin excepciones queda `listo_para_aprobacion`
  y solo pasa a `aprobado` con una acción humana explícita que crea un
  **Snapshot aprobado** inmutable y con hash.
- **Generación**: DOCX y PDF desde una plantilla versionada, únicamente con los
  datos del **Snapshot aprobado**, con versión, hashes y registro de quién
  aprobó.
- **Auditoría** append-only con cadena de hashes por legajo que registra pasos,
  proveedor/modelo/prompt, confianza, resoluciones humanas y generación.
- **Evaluación** reproducible sobre un **Dataset sintético** abierto de 50
  legajos (20 dev, 30 eval) con ground truth e inconsistencias inyectadas, con
  evaluación determinista (**ProveedorFalso**) y corrida real (OpenCode Go,
  sujeta a `OPENCODE_API_KEY`). Cero PII real.

Todo corre con `docker compose up` (FastAPI + UI Jinja2 + SQLite + Tesseract +
LibreOffice) y sin clave mediante **ProveedorFalso**; el diseño deja el estado
persistido por **Paso** y la idempotencia listos para que la extensión
long-running (P6) agregue cola, reintentos, presupuesto y trazas sin reescribir
el dominio.

## User Stories

### Carga y recepción

1. Como Operador, quiero subir una carpeta de documentos como archivos sueltos o como ZIP, para iniciar un Legajo sin pasos manuales previos.
2. Como Operador, quiero que la página inicial me permita elegir archivos o un ZIP y ver el Legajo creado con su Estado del legajo, para saber que la carga se completó.
3. Como Operador, quiero que el sistema admita PDF, PNG y JPG hasta un tamaño máximo configurable, para no depender de un formato único.
4. Como Operador, quiero un mensaje claro cuando un archivo no es admitido (extensión o contenido inválido), para corregir la carga sin adivinar.
5. Como Operador, quiero que al subir un ZIP se ignoren los archivos no admitidos y se me informe cuáles fueron, para no perder el resto de la carpeta.
6. Como Operador, quiero que cada Documento quede registrado con su Procedencia (nombre original, tamaño, hash SHA-256, fecha/hora y Operador), para poder rastrear de dónde salió cada prueba.
7. Como Auditor, quiero que dos archivos idénticos dentro del mismo Legajo se registren una sola vez como Duplicado, para que no cuenten dos veces para el Paquete documental ni dupliquen costo.
8. Como Desarrollador, quiero que los originales se guarden una sola vez por hash, para que el almacenamiento sea direccionado por contenido y verificable.
9. Como Operador, quiero poder indicar la Fecha de referencia al recibir un Legajo (o que se use la fecha de recepción por defecto), para que las vigencias sean reproducibles en pruebas.
10. Como Auditor, quiero un evento de Auditoría por la recepción, cada Documento registrado y cada Duplicado descartado, para reconstruir la carga.

### Clasificación y calidad

11. Como Operador, quiero que cada Documento se clasifique como DNI, recibo de sueldo, contrato de alquiler u otro, para saber con qué estoy trabajando.
12. Como Operador, quiero que la Clasificación tenga confianza y que una clasificación dudosa genere una Excepción, para revisar los casos ambiguos.
13. Como Operador, quiero que cada Documento tenga una Calidad (legible, rotado, borroso o ilegible), para que los problemas de imagen no pasen desapercibidos.
14. Como Operador, quiero que un documento rotado, borroso o ilegible genere una Excepción con la Calidad detectada, para decidir si lo acepto con justificación o rechazo el Legajo.
15. Como Operador, quiero que los documentos clasificados como otro no se procesen como parte del Paquete documental y generen una Excepción, para no extraer campos de archivos que no corresponden.
16. Como Auditor, quiero que la Clasificación quede en la Auditoría con tipo, calidad, confianza, proveedor, modelo y versión de prompt, para explicar después por qué se tomó una decisión.

### Extracción, evidencia y confianza

17. Como Operador, quiero ver cada Campo extraído con su valor canónico, para revisar los datos del Legajo sin leer los PDFs enteros.
18. Como Operador, quiero que cada Campo extraído tenga Evidencia (documento, página, fragmento y bbox cuando existe), para poder comprobar el dato contra el documento original.
19. Como Operador, quiero que un campo sin Evidencia verificable en la página genere Confianza baja y una Excepción, para que ningún dato quede sin respaldo.
20. Como Operador, quiero que del DNI se extraigan número, apellidos, nombres, fecha de vencimiento, fecha de nacimiento y domicilio cuando existan, para verificar identidad y vigencia.
21. Como Operador, quiero que del recibo de sueldo se extraigan empleador, nombre del trabajador, CUIL, fecha de ingreso, fecha de emisión e ingreso neto, para verificar identidad e ingresos.
22. Como Operador, quiero que del contrato se extraigan locador, locatario, domicilio del inmueble, monto del alquiler, moneda, fechas de inicio, fin y firma, e ingreso declarado, para verificar la relación de ingresos y las fechas.
23. Como Operador, quiero ver la Confianza de cada campo (alta, media o baja), para priorizar mi revisión.
24. Como Desarrollador, quiero que la Confianza se derive del Cruce OCR y de la verificación de la Evidencia, no de lo que declare el modelo, para que sea determinística y testeable.
25. Como Desarrollador, quiero que una discrepancia entre el Proveedor y el Cruce OCR baje la Confianza a baja y cree una Excepción con ambos valores candidatos, para que el Operador elija con evidencia.
26. Como Operador, quiero que los importes se normalicen a decimal y las fechas a fecha ISO, para que las comparaciones no dependan de puntos, comas ni formatos.
27. Como Operador, quiero que el sistema no invente valores ausentes: un campo requerido que no se pudo extraer queda como campo faltante con una Excepción, para no completar datos por inferencia.
28. Como Desarrollador, quiero que la Extracción reutilice el resultado ya obtenido para el mismo Documento (hash, tipo, proveedor/modelo y versión de prompt), para no pagar dos veces la misma extracción tras un reintento o en otro Legajo.
29. Como Auditor, quiero que cada llamada al Proveedor registre modelo, versión de prompt, tokens de entrada y salida, costo estimado y latencia (sin el contenido del documento), para medir costo y latencia por Legajo.
30. Como Evaluador, quiero poder cambiar de Proveedor por configuración sin tocar reglas ni pipeline, para comparar ProveedorFalso con OpenCode Go.

### Verificación determinística

31. Como Operador, quiero que se verifique que el Paquete documental está completo (al menos un documento legible de DNI, recibo y contrato), para no aprobar legajos incompletos.
32. Como Operador, quiero que se verifique que el CUIL tiene 11 dígitos y dígito verificador válido y que sus 8 dígitos centrales coinciden con el número de DNI, para detectar errores de tipeo o suplantaciones.
33. Como Operador, quiero que se compare el nombre del trabajador del recibo con apellidos y nombres del DNI y con el locatario del contrato (normalizando mayúsculas, acentos y orden de tokens), para detectar identidades que no coinciden.
34. Como Operador, quiero que se compare el ingreso declarado en el contrato contra el ingreso neto del recibo con una tolerancia configurable, para detectar declaraciones infladas.
35. Como Operador, quiero que se verifique que el ingreso neto del recibo es al menos 3 veces el monto del alquiler (factor configurable), para aplicar la regla de negocio de demo.
36. Como Operador, quiero que se verifiquen las fechas del contrato (inicio anterior a fin, firma no posterior al inicio, fin posterior a la Fecha de referencia), para detectar contratos incoherentes o vencidos.
37. Como Operador, quiero que se verifique la vigencia del DNI (vencimiento posterior o igual a la Fecha de referencia), para no aceptar documentación vencida.
38. Como Operador, quiero que se verifique que el recibo es reciente (emisión no posterior a la Fecha de referencia y no más antigua que la antigüedad máxima configurable, 60 días por defecto) y que la fecha de ingreso no es posterior a la emisión, para no aceptar recibos viejos o imposibles.
39. Como Operador, quiero que una regla que no puede evaluarse por falta de datos devuelva no verificable y genere una Excepción, para no confundir «no sé» con «está bien».
40. Como Operador, quiero que cada Hallazgo tenga la regla que lo produjo, su versión, los valores comparados y una explicación legible, para entenderlo sin leer código.
41. Como Desarrollador, quiero que la Verificación sea una función pura y determinística sobre los campos, documentos y la configuración, para poder testearla sin base, red ni proveedor.
42. Como Desarrollador, quiero que las reglas y sus parámetros estén versionados y se registre la versión en cada corrida, para comparar evaluaciones válidamente.
43. Como Operador, quiero que un Legajo sin Excepciones abiertas quede en listo para aprobación y uno con Excepciones abiertas en requiere revisión, para saber qué hacer con cada uno.
44. Como Operador, quiero que un fallo del Proveedor deje el Legajo en error de procesamiento y que al reintentar se retome desde el Paso incompleto, para no perder trabajo ni duplicar llamadas.
45. Como Auditor, quiero que cada Paso registre su estado, versión, hash de entradas, resultado y errores, para poder reconstruir la ejecución.

### Revisión humana (HITL)

46. Como Operador, quiero una Bandeja de excepciones que liste los Legajos que requieren revisión con su cantidad de Excepciones abiertas, para empezar por lo que necesita atención.
47. Como Operador, quiero ver en una sola página el detalle del Legajo: documentos, campos con su Evidencia y Confianza, y Hallazgos con su explicación, para revisar sin abrir cada PDF por separado.
48. Como Operador, quiero resolver una Excepción de campo eligiendo entre los valores candidatos (Proveedor u OCR) o corrigiendo el valor, con motivo obligatorio, para dejar el dato correcto con trazabilidad.
49. Como Operador, quiero aceptar con justificación una Excepción de regla (por ejemplo, ingreso mínimo no cumplido, calidad no legible o documento `otro`) cuando decido asumir el riesgo, para que las reglas sean política y no verdad absoluta.
50. Como Operador, quiero rechazar un Legajo con motivo desde la revisión, para cerrar los casos inviables.
51. Como Operador, quiero que al resolver una Excepción el sistema vuelva a verificar de forma determinística, para que la corrección de un campo no deje otra regla rota sin avisar.
52. Como Operador, quiero que ninguna acción de revisión pase un Legajo a aprobado, salvo la aprobación explícita, para que no exista aprobación automática.
53. Como Operador, quiero que las acciones inválidas para el Estado del legajo (resolver una excepción cerrada, aprobar con excepciones abiertas) se rechacen con un mensaje claro, para no romper la máquina de estados.
54. Como Auditor, quiero que cada Resolución humana registre Operador, fecha/hora, valor anterior, valor nuevo y motivo, para saber quién decidió qué.
55. Como Operador, quiero que un Legajo sin Excepciones quede listo para aprobación y se apruebe con una sola acción, para que los casos limpios sean rápidos sin dejar de ser humanos.
56. Como Desarrollador, quiero que la Bandeja de excepciones sea una interfaz web servida por la misma app (sin build de frontend), para que la demo y la revisión corran con un solo servicio.

### Aprobación y snapshot

57. Como Operador, quiero aprobar un Legajo en listo para aprobación, para crear el Snapshot aprobado.
58. Como Operador, quiero que aprobar cree un Snapshot aprobado inmutable y con hash que incluye valores extraídos y correcciones humanas, para que el contrato tenga una fuente única y verificable.
59. Como Auditor, quiero ver quién aprobó, cuándo y con qué hash, para responder por la aprobación.
60. Como Operador, quiero que no se pueda aprobar con Excepciones abiertas o Pasos incompletos, para que el estado aprobado signifique algo.
61. Como Operador, quiero que un Legajo rechazado no pueda volver a procesarse, aprobarse ni generar contrato, para que el rechazo sea terminal.

### Generación, versión y auditoría

62. Como Operador, quiero generar el Contrato generado (DOCX y PDF) solo cuando el Legajo está aprobado, para que nunca se emita con datos sin aprobar.
63. Como Operador, quiero que el contrato use únicamente los datos del Snapshot aprobado y una plantilla versionada, para que dos aprobaciones distintas no se mezclen.
64. Como Operador, quiero descargar el DOCX y el PDF y ver la versión, la plantilla, quién aprobó y cuándo, para revisar el resultado antes de usarlo.
65. Como Evaluador, quiero comparar el texto normalizado del contrato generado contra un golden, para medir exactitud de generación de forma determinística.
66. Como Auditor, quiero que la Generación registre hashes de DOCX y PDF, versión de plantilla y del snapshot, Operador y fecha, para que el contrato sea reproducible y trazable.
67. Como Desarrollador, quiero que la Generación sea idempotente para el mismo snapshot y plantilla, para no crear versiones duplicadas.
68. Como Auditor, quiero que la Auditoría sea append-only con cadena de hashes por Legajo y una función que verifique su integridad, para detectar alteraciones o borrados.
69. Como Auditor, quiero consultar la línea de tiempo de Auditoría de un Legajo por API, para reconstruir todo lo ocurrido.

### Evaluación y reproducibilidad

70. Como Evaluador, quiero un Dataset sintético abierto y reproducible de 50 Legajos (20 dev, 30 eval) con Ground truth, manifiesto y hash, para medir el pipeline con N declarado.
71. Como Evaluador, quiero que el dataset inyecte Inconsistencias inyectadas conocidas y tenga legajos limpios, con variaciones de Calidad, layouts y documentos `otro`, para medir detección con precisión y recall.
72. Como Evaluador, quiero medir exactitud por campo (exact-match y F1) por campo y por tipo de documento, para saber dónde falla la Extracción.
73. Como Evaluador, quiero medir la Clasificación con accuracy y matriz de confusión, para ver qué tipos se confunden.
74. Como Evaluador, quiero medir precisión y recall de Inconsistencias inyectadas por tipo y global, para saber cuántas detecta y cuántas inventa.
75. Como Evaluador, quiero medir la Tasa straight-through, la proporción de Legajos que requieren revisión y cuántas inconsistencias llegan a una Excepción, para entender el costo humano real.
76. Como Evaluador, quiero medir exactitud del documento generado y costo y latencia por Legajo (p50/p95, tokens, costo), para reportar trade-offs con condiciones.
77. Como Evaluador, quiero un análisis de fallas por campo, documento y regla con ejemplos concretos, para priorizar mejoras.
78. Como Evaluador, quiero que todas las métricas de proporción reporten N e intervalo de confianza Wilson del 95 %, para no vender ruido como señal.
79. Como Evaluador, quiero una corrida determinista con ProveedorFalso y una corrida real con OpenCode Go (o «pendiente de clave OpenCode Go» documentada), para separar lo reproducible de lo medido al modelo.
80. Como Evaluador, quiero que el reporte declare fecha, commit, dataset y su hash, proveedor, modelo, versiones de prompts y reglas, y límites, para que cualquiera pueda reproducirlo.
81. Como Desarrollador, quiero `make eval` sin red ni clave que regenere el reporte determinista, y `make eval-real` que ejecute la corrida real con presupuesto acotado, para tener un comando por tipo de evidencia.

### Demo, despliegue y privacidad

82. Como Desarrollador, quiero `docker compose up` con un conjunto semilla de Legajos sintéticos y ProveedorFalso, para recorrer el flujo completo sin clave y sin instalar nada más.
83. Como Operador, quiero que la imagen Docker incluya Tesseract y LibreOffice, para que el OCR y la conversión a PDF funcionen dentro del contenedor.
84. Como Operador, quiero que la UI y el README adviertan que solo se usan datos sintéticos y que no se carguen documentos reales, para evitar PII real en la demo.
85. Como Auditor, quiero que los logs, errores y la Auditoría no contengan valores de campos personales ni la clave del Proveedor, para que la trazabilidad no filtre datos.
86. Como Desarrollador, quiero un runbook de despliegue deploy-ready (variables, volúmenes, healthchecks, backup, activación) sin activar nada, para que la activación sea un paso humano posterior.
87. Como Desarrollador, quiero que la v1 no requiera autenticación real (modo demo de un solo Operador configurado), con esa limitación documentada, para no invertir en auth antes de tener usuarios.
88. Como Mantenedor, quiero que cada Paso y cada decisión humana sobreviva a un reinicio del proceso y que el diseño deje los puntos de extensión para P6 (cola durable, reintentos, presupuesto, OTel), para que la extensión long-running se sume sin reescribir el dominio.

## Implementation Decisions

### Arquitectura y módulos

Stack: Python ≥ 3.12, FastAPI, Pydantic v2 (`pydantic-settings`),
SQLite (modo WAL) detrás de un módulo de repositorio, plantillas Jinja2
servidas por la misma app (sin build de frontend), Tesseract para OCR,
LibreOffice headless para DOCX→PDF, Docker Compose y GitHub Actions. La
persistencia no usa ORM pesado: SQL portable y migraciones simples.

Módulos profundos (interfaz chica, implementación oculta):

- **Ingreso** — `recibir_legajo(archivos, fecha_referencia?, operador) → Legajo`.
  Valida formatos y magic bytes, expande ZIP, almacena originales por hash
  SHA-256, registra Procedencia, colapsa Duplicados del mismo legajo, fija la
  Fecha de referencia (por defecto la fecha de recepción) y deja el Legajo en
  `ingresado` con la Recepción como Paso completado. Los archivos no admitidos
  de un ZIP se informan como `ignorados`; en subida directa producen 422.
- **Procesador de legajo** — `procesar(legajo_id) → EstadoLegajo` y
  `pasos(legajo_id)`. Ejecuta o reanuda los Pasos en orden (Clasificación →
  Extracción → Verificación) usando el registro de Pasos; no re-ejecuta un Paso
  `completado` cuya clave de idempotencia (legajo, paso, hash de entradas,
  versión del paso) no cambió. Un fallo deja el Paso `fallido` y el Legajo en
  `error_procesamiento`; volver a procesar retoma desde el primer Paso no
  completado. En la v1 corre dentro del proceso de la app.
- **Proveedor** (interfaz) —
  `clasificar(documento) → Resultado[PropuestaClasificacion]` y
  `extraer(documento, tipo) → Resultado[PropuestaExtraccion]`; el `Resultado`
  incluye uso (tokens de entrada/salida, costo estimado, latencia) y la
  propuesta incluye campos, evidencia (página, fragmento, bbox opcional) y
  confianza de clasificación. Adaptadores: **OpenCode Go** (API compatible
  OpenAI; `OPENCODE_GO_BASE_URL` por defecto
  `https://opencode.ai/inference/go/openai/v1`; `OPENCODE_API_KEY` desde
  entorno o `.env.local`; modelos configurables, por defecto
  `deepseek-v4.1-flash`; alternativas multimodales/PDF `claude-haiku-5-5`,
  `gpt-5.6-luna`, `glm-5.4`) y **ProveedorFalso** (fixtures en tests; en
  evaluación, respuestas derivadas del Ground truth con perturbaciones
  sembradas y declaradas).
- **Motor OCR** (interfaz) — `ocr(documento) → TextoPorPagina` (texto y cajas
  por página). Adaptadores: **Tesseract** (en la imagen Docker) y **OcrFalso**
  (texto de fixture/ground truth con perturbación sembrada opcional).
- **Auditoría** — `registrar(legajo_id, tipo_evento, actor, payload)` (solo
  inserción; encadena hashes y actualiza en la misma transacción el ancla del
  Legajo: hash del último evento y cantidad de eventos), `eventos(legajo_id)`,
  `verificar_integridad(legajo_id)` (recalcula la cadena y la compara contra el
  ancla). Todos los módulos escriben a través de esta interfaz.
- **Caché de Extracción por Documento** — la propuesta de Extracción (con su
  uso) y el texto OCR se persisten por (hash del documento, tipo, proveedor,
  modelo, versión de prompt/OCR). Un reintento del Paso Extracción, o el mismo
  documento en otro Legajo, reutiliza el resultado sin nueva llamada al
  Proveedor ni al OCR; el Paso conserva además su idempotencia por clave.
- **Cruce y confianza** (funciones puras) — normalización de valores por tipo
  de campo; `derivar_confianza(...) → (Confianza, candidatos, causa)` con las
  reglas del ADR 0003; verificación de Evidencia (el fragmento normalizado
  aparece en el texto OCR de la página citada; si hay bbox, cae dentro de la
  página).
- **Verificador** (función pura) —
  `verificar(hechos, config_reglas, fecha_referencia, waivers) → [Hallazgo]`.
  Recibe documentos (tipo, calidad, confianza de clasificación), campos
  canónicos con confianza y evidencia verificada, y devuelve un resultado por
  regla (`conforme`, `discrepancia`, `no_verificable`) con explicación y valores
  comparados. Sin base, sin red, sin reloj propio.
- **Revisor** (HITL) — `resolver_excepcion(legajo_id, excepcion_id, accion,
  valor?, motivo)`, `aprobar(legajo_id)`, `rechazar(legajo_id, motivo)`.
  Valida estado y acción, registra la Resolución humana, re-ejecuta la
  Verificación cuando corresponde, emite eventos de Auditoría y crea el
  Snapshot aprobado. Impone «sin aprobación automática».
- **Generador de contrato** — `generar(legajo_id) → ContratoGenerado` y
  `descargar(legajo_id, version, formato) → bytes`. Se genera desde `aprobado`;
  en `contrato_generado`, pedirla de nuevo devuelve el contrato existente.
  Plantilla `contrato_locacion@1`; idempotente por (snapshot, plantilla);
  DOCX con python-docx y PDF por LibreOffice headless.
- **Evaluador** — `evaluar(dataset, proveedor, config) → ResultadoEvaluacion` y
  `generar_reporte(resultado) → markdown`; funciones de métricas puras.
- **Generador de dataset** — `generar(version, semillas, directorio) →
  Manifiesto`; produce documentos, Ground truth y manifiesto con hashes.
- **API + UI** — routers FastAPI y páginas Jinja2; **CLI** `docagent` con
  `serve`, `dataset`, `eval`, `seed` y `Makefile` con `test`, `lint`, `eval`,
  `eval-real`, `dataset`, `seed`, `up`.

### Máquina de estados del Legajo

| Estado | Significado | Transiciones permitidas |
|---|---|---|
| `ingresado` | Recepción completada; Documentos registrados. | `procesar` → `en_procesamiento` |
| `en_procesamiento` | Pipeline en ejecución o interrumpido a mitad de un Paso. | al completar Verificación: `requiere_revision` (≥1 Excepción abierta) o `listo_para_aprobacion` (0); si un Paso falla: `error_procesamiento`; `procesar` reanuda si quedó interrumpido |
| `error_procesamiento` | Un Paso falló; hay un error registrado. | `procesar` → `en_procesamiento` (retoma desde el Paso fallido) |
| `requiere_revision` | Verificación terminada con ≥1 Excepción abierta. | resolver la última Excepción y re-verificar sin excepciones abiertas → `listo_para_aprobacion`; `rechazar` → `rechazado` |
| `listo_para_aprobacion` | Verificación terminada sin Excepciones abiertas. | `aprobar` → `aprobado`; `rechazar` → `rechazado` |
| `aprobado` | Snapshot aprobado creado; datos inmutables. | `generar contrato` → `contrato_generado` |
| `contrato_generado` | Contrato generado registrado. | terminal |
| `rechazado` | Rechazo humano con motivo. | terminal |

Cualquier acción no listada para el estado actual responde 409 con un código
estable y no modifica nada. En `contrato_generado`, pedir la generación otra vez
devuelve el contrato existente (idempotencia, sin transición de estado).

### Datos y contratos

Entidades persistidas: `Legajo`, `Documento`, `Paso`, `CampoExtraido`,
`Hallazgo`/`Excepcion`, `ResolucionHumana` (incluye aceptaciones justificadas
como *waivers* por regla y referencias), `SnapshotAprobado`,
`ContratoGenerado`, `EventoAuditoria`, `UsoProveedor`. Los JSON persistidos de
resultados, snapshot y contrato usan serialización canónica (claves ordenadas,
sin espacios) para que su SHA-256 sea estable.

**Estados de un Paso**: `pendiente`, `en_curso`, `completado`, `fallido`; cada
registro guarda versión del paso, hash de entradas, intento, fechas, error y
referencia al resultado. Clave de idempotencia: (legajo, paso, hash de
entradas, versión del paso). La Generación es también un Paso con la misma
disciplina.

**Catálogo de campos v1** (nombres canónicos; tipos estrictos del ADR 0004):

| Documento | Campo | Tipo | Requerido |
|---|---|---|---|
| DNI | `numero_dni` | 8 dígitos (texto) | sí |
| DNI | `apellidos` | texto | sí |
| DNI | `nombres` | texto | sí |
| DNI | `fecha_nacimiento` | fecha ISO | no |
| DNI | `fecha_vencimiento` | fecha ISO | sí |
| DNI | `domicilio` | texto | no |
| Recibo de sueldo | `empleador` | texto | sí |
| Recibo de sueldo | `trabajador_nombre` | texto | sí |
| Recibo de sueldo | `trabajador_cuil` | 11 dígitos (texto) | sí |
| Recibo de sueldo | `fecha_ingreso` | fecha ISO | sí |
| Recibo de sueldo | `fecha_emision` | fecha ISO | sí |
| Recibo de sueldo | `ingreso_neto` | decimal (ARS) | sí |
| Contrato de alquiler | `locador_nombre` | texto | sí |
| Contrato de alquiler | `locatario_nombre` | texto | sí |
| Contrato de alquiler | `inmueble_domicilio` | texto | sí |
| Contrato de alquiler | `monto_alquiler` | decimal | sí |
| Contrato de alquiler | `moneda` | código ISO de 3 letras (v1: ARS) | sí |
| Contrato de alquiler | `fecha_inicio` | fecha ISO | sí |
| Contrato de alquiler | `fecha_fin` | fecha ISO | sí |
| Contrato de alquiler | `fecha_firma` | fecha ISO | sí |
| Contrato de alquiler | `ingreso_declarado` | decimal (ARS) | sí |

Campos extraídos guardan: valor canónico, evidencia, confianza, origen del
valor (`proveedor`, `ocr`, `correccion_humana`), candidatos en conflicto cuando
existen y causa si la confianza es baja (`discrepancia_fuentes`,
`evidencia_no_verificable`, `campo_ausente`).

**Catálogo de reglas `reglas@1`** (todas no conformes bloquean la aprobación y
generan una Excepción; severidad única):

| Id | Origen | Condición conforme |
|---|---|---|
| `R01_paquete_completo` | verificación | Existe al menos un Documento legible de cada tipo del Paquete documental (los Duplicados no cuentan dos veces). |
| `R02_cuil_valido` | verificación | `trabajador_cuil` tiene 11 dígitos y dígito verificador válido (algoritmo estándar de CUIL, módulo 11). |
| `R03_cuil_dni_coherente` | verificación | Los 8 dígitos centrales de `trabajador_cuil` coinciden con `numero_dni`. |
| `R04_nombre_coherente` | verificación | Normalizados (mayúsculas, sin acentos, espacios colapsados, comparación por conjunto de tokens), `trabajador_nombre` = `apellidos` + `nombres` = `locatario_nombre`. |
| `R05_ingreso_declarado_vs_recibo` | verificación | \|`ingreso_declarado` − `ingreso_neto`\| / `ingreso_neto` ≤ tolerancia (5 % por defecto; si `ingreso_neto` ≤ 0 → no verificable). |
| `R06_ingreso_minimo` | verificación | `ingreso_neto` ≥ factor × `monto_alquiler` (factor 3 por defecto) y `moneda` = ARS (otra moneda → no verificable). |
| `R07_fechas_contrato` | verificación | `fecha_inicio` < `fecha_fin`; `fecha_firma` ≤ `fecha_inicio`; `fecha_fin` > Fecha de referencia. |
| `R08_dni_vigente` | verificación | `fecha_vencimiento` ≥ Fecha de referencia. |
| `R09_recibo_vigente` | verificación | `fecha_emision` ≤ Fecha de referencia; Fecha de referencia − `fecha_emision` ≤ antigüedad máxima (60 días por defecto); `fecha_ingreso` ≤ `fecha_emision`. |
| `R10_confianza_minima` | verificación | Todo campo requerido tiene confianza alta o media; un campo con confianza baja es discrepancia con sus candidatos y causa. |
| `R11_campo_requerido_faltante` | verificación | Todo campo requerido del tipo fue extraído; si falta, discrepancia con el campo señalado. |
| `C01_clasificacion_dudosa` | clasificación | La clasificación de cada Documento tiene confianza que no es baja. |
| `C02_calidad_no_legible` | clasificación | La Calidad de cada Documento es legible. |
| `C03_documento_fuera_de_paquete` | clasificación | No hay Documentos clasificados como `otro` (un waiver lo puede suprimir). |

Cuando falta un dato necesario para evaluar una regla (documento ausente,
campo faltante, confianza baja), la regla devuelve `no_verificable` y también
es una Excepción. La Verificación corre sobre los campos canónicos actuales; si
una regla depende de un campo con confianza baja, se evalúa igual con el valor
vigente y la Excepción de confianza queda abierta hasta que el Operador elija.

**Acciones de Resolución humana** (siempre con `motivo` no vacío y Operador
identificado). Qué acción admite cada regla:

| Regla | `asignar_valor` | `aceptar_justificada` (waiver) | Rechazar Legajo |
|---|---|---|---|
| `R01_paquete_completo` | no | **no** | sí |
| `R10_confianza_minima`, `R11_campo_requerido_faltante` | sí (única acción posible) | no | sí |
| `R02`–`R09` | no | sí | sí |
| `C01_clasificacion_dudosa`, `C02_calidad_no_legible`, `C03_documento_fuera_de_paquete` | no | sí | sí |

- `asignar_valor` (solo `R10` y `R11`): fija el valor canónico del campo
  referenciado (eligiendo un candidato o escribiendo uno corregido validado
  contra el tipo), registra valor anterior y nuevo, y dispara una nueva pasada
  de Verificación.
- `aceptar_justificada` (solo `R02`–`R09` y `C01`–`C03`): registra un waiver
  para (regla, referencias) del Legajo; las pasadas siguientes de Verificación
  lo respetan y dejan de abrir esa Excepción. Dispara una nueva pasada de
  Verificación.
- `rechazar`: acción a nivel Legajo (no de excepción) permitida en
  `requiere_revision` y `listo_para_aprobacion`; pasa a `rechazado`.
- Las reglas que garantizan que el contrato tenga todos sus datos (`R01`, `R10`
  y `R11`) **no admiten waiver**: `R10`/`R11` exigen que el Operador fije el
  valor canónico y `R01` solo deja rechazar el Legajo. Por eso ningún Legajo
  aprobado puede carecer de un documento del paquete o de un campo requerido, y
  la Generación no puede encontrarse con datos faltantes por un waiver.
- Las Excepciones resueltas se conservan como historial; una nueva pasada de
  Verificación abre Excepciones nuevas (nuevo intento) para lo que siga sin
  resolver. Resolver no aprueba.

### API HTTP, UI y CLI

- `GET /api/health` → 200 sin depender de la base; `GET /api/ready` → 200 si la
  base responde, 503 si no.
- `POST /api/legajos` — multipart con archivos sueltos o un ZIP; opcional
  `fecha_referencia` (fecha ISO). 201 con resumen del Legajo (`id`, `estado`,
  documentos, `ignorados`, `duplicados`); 422 con detalle por archivo.
- `GET /api/legajos?estado=` — lista resumida (id, estado, fecha de recepción,
  cantidad de documentos, excepciones abiertas).
- `GET /api/legajos/{id}` — detalle: Legajo, documentos con Procedencia,
  Clasificación y Calidad, Pasos, Campos extraídos con Evidencia, Confianza y
  candidatos, Hallazgos/Excepciones, Snapshot aprobado, Contratos generados y
  uso acumulado del Proveedor (tokens, costo estimado, latencia).
- `POST /api/legajos/{id}/procesar` — ejecuta o reanuda el pipeline; 200 con el
  estado resultante; 409 si el estado no lo permite.
- `POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver` — cuerpo
  `{accion: "asignar_valor" | "aceptar_justificada", valor?, motivo}`; 200 con
  el Legajo actualizado; 409 si el estado del Legajo no corresponde (o la
  Excepción ya está cerrada); 422 por acción no admitida para la regla, motivo
  vacío o valor inválido para el tipo del campo.
- `POST /api/legajos/{id}/aprobar` — solo en `listo_para_aprobacion`; 200 con
  Snapshot aprobado (versión, hash, Operador, fecha); 409 en otro estado.
- `POST /api/legajos/{id}/rechazar` — cuerpo `{motivo}`; 200; 409 fuera de
  `requiere_revision` o `listo_para_aprobacion`.
- `POST /api/legajos/{id}/contrato` — en `aprobado` genera y responde 201; en
  `contrato_generado` es idempotente (200 con el contrato existente, sin
  regenerar); 409 en cualquier otro estado.
- `GET /api/legajos/{id}/contrato/{version}/docx` y `.../pdf` — descarga.
- `GET /api/legajos/{id}/auditoria` y `GET /api/legajos/{id}/auditoria/integridad`
  — eventos y resultado de verificar la cadena.
- UI (Jinja2, español, sin build): `/` con carga y bandeja por estado;
  `/legajos/{id}` con documentos, campos + evidencia + confianza, hallazgos,
  acciones de resolución, aprobación/rechazo y descarga del contrato. Aviso
  visible de «solo datos sintéticos».
- Identidad: modo demo con un único Operador configurado por entorno
  (`DOCAGENT_OPERADOR`, por defecto `operador-demo`); toda acción de decisión
  lo registra. Sin autenticación real en v1 (limitación documentada).
- Variables de entorno del contrato (documentadas en el ejemplo de entorno
  versionado): `DOCAGENT_DB_URL`, `DOCAGENT_DATA_DIR`, `DOCAGENT_PROVEEDOR`
  (`falso` | `opencode-go`), `OPENCODE_GO_BASE_URL`, `OPENCODE_API_KEY`,
  `DOCAGENT_MODELO_CLASIFICACION`, `DOCAGENT_MODELO_EXTRACCION`,
  `DOCAGENT_OPERADOR`, `DOCAGENT_PRESUPUESTO_USD_CORRIDA` (3,00 por defecto),
  `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0,25 por defecto),
  `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` (20 por defecto). Los presupuestos por
  defecto son cotas de demo; el de corrida se alinea con el orden de USD 1–3
  que estima la guía de OpenCode Go del hub para 60 casos.

### Proveedor real, prompts y presupuesto

- Prompts versionados (`clasificacion@1`, `extraccion@1`) que piden JSON según
  el esquema Pydantic del tipo de documento; la respuesta se valida con campos
  extra prohibidos y se reintenta hasta 2 veces ante JSON inválido antes de
  fallar el Paso.
- Las páginas se envían como imágenes o PDF según soporte del modelo
  configurado; el prompt de extracción incluye el texto OCR como referencia
  auxiliar solo cuando el modelo es de solo texto (los multimodales reciben las
  páginas).
- Cada llamada registra en `UsoProveedor`: proveedor, modelo, versión de
  prompt, tokens de entrada y salida, costo estimado (tabla de precios
  configurable; para `deepseek-v4.1-flash` la guía del hub cita USD 0,15/M de
  entrada y USD 0,60/M de salida), latencia, legajo, paso y `trace_id`
  reservado. El contenido del documento nunca se registra.
- Presupuesto: antes de cada llamada se compara el costo real acumulado (de
  `UsoProveedor`) contra el máximo por legajo y por corrida; si ya lo alcanza,
  la llamada no se hace y el Paso falla con el código `presupuesto_excedido`.
  En la v1 las llamadas de una corrida son secuenciales, así que una llamada en
  curso puede exceder el tope como máximo en su propio costo; reservas de
  presupuesto y concurrencia quedan para P6.
- La clave se lee de entorno o `.env.local`; nunca se imprime, persiste ni
  aparece en errores o eventos.

### Generación del contrato

- Solo se genera desde estado `aprobado`; en `contrato_generado` la misma
  llamada es idempotente y devuelve el contrato existente sin regenerar. Los
  datos salen exclusivamente del Snapshot aprobado.
- Plantilla `contrato_locacion@1`: cláusulas fijas sintéticas con marcadores
  para `locador_nombre`, `locatario_nombre`, `numero_dni`, `inmueble_domicilio`,
  `monto_alquiler`, `moneda`, `fecha_inicio`, `fecha_fin`, `fecha_firma`,
  `ingreso_neto`, `empleador` e `ingreso_declarado`, más leyenda «DOCUMENTO DE
  DEMOSTRACIÓN — SIN VALIDEZ LEGAL» y fecha de emisión (la de generación).
- Si falta un dato para el render, falla ruidosamente; nunca deja marcadores
  vacíos. El texto normalizado de DOCX y PDF se compara contra un golden en un
  test determinístico con reloj congelado.

### Dataset sintético y evaluación

**Dataset `sintetico-v1`** (versionado en el repo con generador y manifiesto):

- 50 Legajos: split `dev` = 20 y split `eval` = 30, con semillas disjuntas
  registradas en el manifiesto.
- `eval` = 30: 10 legajos limpios y 20 legajos con Inconsistencias inyectadas.
  Cada tipo inyectable produce **al menos 5 pares (legajo, regla)** en `eval`
  y al menos 1 en `dev` (los conteos exactos van al manifiesto):
  `R02_cuil_invalido`, `R03_cuil_dni_incoherente`, `R04_nombre_incoherente`,
  `R05_ingreso_declarado_inflado`, `R06_ingreso_insuficiente`,
  `R07_fechas_contrato_incoherentes`, `R08_dni_vencido`, `R09_recibo_antiguo`,
  `R01_documento_faltante`, `C02_calidad_no_legible` (al menos 5 legajos con
  documentos rotados, borrosos o ilegibles, ≥ 15 documentos no legibles en
  total) y `C03_documento_otro` (al menos 5 legajos con un documento extra
  fuera del paquete). Los legajos con varias inconsistencias las reparten
  entre documentos.
- Variedad: ≥ 3 plantillas visuales por tipo de documento; fechas en al menos
  dos formatos y montos en al menos dos formatos; nombres con acentos y
  mayúsculas variables; DNI como PNG/JPG (frente y dorso), recibo y contrato
  como PDF (algunos como PDF escaneado sin capa de texto). Todos los documentos
  llevan la leyenda «MUESTRA SINTÉTICA — SIN VALIDEZ» y usan números, nombres
  y domicilios inventados (CUIL con dígito verificador válido derivado de un
  DNI sintético).
- Ground truth por Legajo: split, fecha de referencia, documentos (tipo,
  calidad, páginas), campos canónicos, inconsistencias inyectadas (regla y
  descripción) y la evidencia esperada (página y fragmento). El **oráculo** de
  un legajo son los Hallazgos no conformes que el Verificador produce sobre los
  campos y documentos del Ground truth (no sobre la salida del Proveedor).
- Manifiesto: versión del dataset, semillas, conteos por tipo, SHA-256 por
  archivo y hash del manifiesto (sin timestamps), fecha y comando de
  generación. Sin timestamps ni IDs aleatorios en PDFs/PNG para que la
  regeneración sea byte a byte determinista.
- El ProveedorFalso de evaluación (simulador) responde desde el Ground truth
  con perturbaciones deterministas y sembradas, declaradas en el reporte
  (clasificación errónea, campo omitido, valor alterado, error de OCR); OcrFalso
  devuelve el texto esperado con la misma semilla.

**Métricas y definiciones** (reporte `docs/evaluacion-docagent.md`):

- *Exactitud por campo*: sobre los campos requeridos y opcionales esperados de
  los documentos del paquete en el split eval, comparando el valor canónico
  final del pipeline contra el Ground truth. Campos de valor exacto (fechas,
  montos, documentos, CUIL, moneda): exact-match. Campos de texto (nombres,
  domicilios, empleador): exact-match tras normalización y F1 de tokens
  (precisión/recall de tokens normalizados). Se reporta por campo, por tipo de
  documento y global (micro y macro donde aplique).
- *Clasificación*: accuracy y matriz de confusión de 4 clases (DNI, recibo,
  contrato, `otro`); calidad: accuracy y matriz de confusión de 4 clases.
- *Detección de inconsistencias inyectadas*: se compara el conjunto de
  (legajo, regla) con excepción abierta emitida por el pipeline contra el
  oráculo del Ground truth → TP, FP, FN; precisión y recall por regla y global
  (micro y macro), más el recall por instancia inyectada.
- *Straight-through y revisión*: proporción de legajos de eval que terminan en
  `listo_para_aprobacion` (Tasa straight-through) vs. `requiere_revision` vs.
  `error_procesamiento`; excepciones abiertas por legajo (distribución y media);
  proporción de inconsistencias inyectadas que llegan a una Excepción; **tasa
  de fugas** = legajos con Hallazgos no conformes del oráculo que terminan en
  `listo_para_aprobacion` (objetivo 0).
- *Documento generado*: para cada legajo que termina en `listo_para_aprobacion`,
  el arnés invoca la aprobación y la Generación reales con un Operador
  sintético de evaluación y compara el texto normalizado de DOCX y PDF contra
  el golden derivado de la plantilla y del Ground truth (exact-match del texto
  normalizado y de cada marcador sustituido; % de campos correctos). Los
  legajos que requieren revisión no se aprueban en la evaluación y se informa
  cuántos quedan fuera.
- *Costo y latencia*: por legajo y por Paso; p50 y p95 de latencia total y por
  llamada; tokens de entrada/salida y costo estimado por legajo y total. Con
  ProveedorFalso se reporta el overhead propio del pipeline y se aclara que el
  costo y la latencia del modelo no aplican; con el proveedor real se reportan
  los valores medidos.
- *Incertidumbre*: toda proporción lleva N e intervalo de confianza Wilson del
  95 %.
- *Condiciones*: fecha, commit, hash del dataset, semilla y tasas de
  perturbación del simulador, proveedor, modelo(s), versiones de prompts y de
  reglas, y si la corrida fue determinista o real.
- *Análisis de fallas*: peores campos y reglas (menor exactitud / menor
  recall), falsos positivos más frecuentes, ejemplos concretos con id de legajo
  sintético, causa esperada y límites conocidos.
- *Dos corridas en el reporte*: (1) determinista con ProveedorFalso y OcrFalso
  (regenerable con `make eval`, sin red ni clave; mide pipeline, reglas y
  arnés, no la calidad de un LLM); (2) real con OpenCode Go sobre el split eval
  congelado (`make eval-real`, requiere `OPENCODE_API_KEY`; si falta, la
  sección queda «Corrida real — pendiente de clave OpenCode Go» con el comando,
  sin números). El split `eval` se usa para medir; el desarrollo y ajuste de
  prompts se hace contra `dev`. No se declara holdout ciego: se documenta qué se
  miró.

### Preparación para P6 (extensión long-running)

La Fase A de P6 (`workstreams/p6-long-running/fase-a.md` del hub, 21/12/2026)
existe y propone un modo durable sobre este repo: cola en PostgreSQL con
`SKIP LOCKED`, ejecución at-least-once con arriendo/heartbeat/fencing,
checkpoints = Pasos de P3, aprobación humana como estado persistido sin worker,
presupuesto con reservas conservadoras, contexto OTel persistido por intento y
harness de fallas. P3 v1 no implementa nada de eso; deja el contrato que P6
necesita (marcadores P3-D1 a P3-D6 de P6):

- **P3-D1 (pasos invocables y serializables, con clave y versión)** — Pasos
  `clasificacion`, `extraccion`, `verificacion`, `generacion` (más `recepcion`)
  con versión, hash de entradas, resultado y clave de idempotencia;
  `Procesador.procesar(legajo_id)` es el único punto de entrada para avanzar el
  pipeline y la Extracción además cachea por Documento (hash, tipo,
  proveedor/modelo, versión de prompt/OCR). Aprobación y rechazo son acciones
  de dominio persistentes, no sesiones en memoria.
- **P3-D2 (transaccionalidad)** — una sola base para dominio, Pasos,
  `UsoProveedor`, Auditoría y su ancla; cada Paso confirma su resultado junto
  con el estado del Legajo y los eventos de Auditoría en la misma transacción;
  el SQL es portable a PostgreSQL (ADR 0007).
- **P3-D3 (contrato del Proveedor)** — errores tipados (código estable,
  transitorio/permanente, cobro confirmado sí/no), uso con modelo, precio,
  costo real y latencia, y sin reintentos automáticos de errores transitorios
  (solo se reintenta la validación de JSON inválido dentro del Paso). P6 agrega
  reservas de presupuesto, reintentos con backoff y la contabilidad de cobros
  inciertos.
- **P3-D4 (aprobación y revisión persistidas)** — Bandeja de excepciones,
  Operador identificado, esquema de Resoluciones humanas y Snapshot aprobado
  (tickets 06 y 07).
- **P3-D5 (generación idempotente y atómica)** — Generación idempotente por
  (Snapshot aprobado, versión de plantilla) y escritura atómica de DOCX/PDF
  antes de registrar el Contrato generado (ticket 08).
- **P3-D6 (PostgreSQL en deploy-ready)** — la v1 usa SQLite por defecto para
  demo y tests; P6 agrega `db` PostgreSQL con healthcheck, migraciones, CI con
  PostgreSQL real y `DOCAGENT_EJECUCION=durable` en Fase B. Si el compose
  deploy-ready final pasa a PostgreSQL es una decisión pendiente del owner
  heredada de P6 (no cambia el dominio ni el contrato HTTP).

Otros seams: los registros de uso y eventos de Auditoría llevan `trace_id`
reservado; los efectos externos (llamadas al Proveedor, archivos generados)
están keyed por la clave de idempotencia; la guardia de presupuesto de v1
(secuencial, sin reservas) es reemplazada por la de P6. Las pruebas de fallas
a mitad de Paso, eventos duplicados, timeouts, reanudación tras reinicio, muerte
real de worker y trazas OTel por Paso son de P6; la v1 ya prueba reanudación e
idempotencia con fallos simulados. Los tickets de P6 se publican en
`.scratch/docagent/issues/` en Fase B con numeración nueva (posterior a 15) y
reemplazan los marcadores P3-D* por los tickets reales de P3.

### Demo y despliegue

- `docker compose up --build`: un servicio `app` con FastAPI + UI, SQLite en
  volumen, Tesseract y LibreOffice en la imagen; healthchecks; `make seed`
  carga legajos sintéticos de demo (al menos uno con excepción de discrepancia
  y uno sin excepciones) para recorrer el flujo completo sin clave con
  ProveedorFalso.
- Runbook de despliegue deploy-ready en `docs/despliegue.md`: variables,
  volúmenes, healthchecks, backup, límites de tamaño, activación del Proveedor
  real (pendiente de clave OpenCode Go) y checklist de activación como pasos
  humanos. Nada se activa ni se contrata.

## Testing Decisions

- **Qué hace bueno a un test**: verifica comportamiento observable en una
  costura pública, con valores esperados tomados de una fuente independiente
  (la spec, un literal calculado a mano, un golden fijo), no recrea el cálculo
  de la implementación ni toca funciones privadas. Determinista, sin red y sin
  reloj real (Fecha de referencia y reloj inyectados).
- **Costuras acordadas** (de la más alta a la más baja):
  1. **API HTTP + UI (FastAPI TestClient)** con SQLite temporal, directorio
     temporal, `ProveedorFalso`, `OcrFalso` y reloj inyectado: cubre carga →
     procesamiento → excepciones → resolución → aprobación → generación →
     descarga → auditoría, más los 409/422 de la máquina de estados y la
     garantía de «sin aprobación automática». Es la costura principal.
  2. **CLI de evaluación** (`docagent eval --proveedor falso` / `make eval`)
     sobre el split eval del dataset o un subconjunto fixture: verifica
     métricas, IC, reporte y reproducibilidad.
  3. **Verificador** (función pura) y **Cruce y confianza** (funciones puras):
     tests tabla por regla y por caso de confianza, con casos límite
     (fronteras de 3×, tolerancia de 5 %, fechas iguales, normalización de
     nombres con acentos y orden, CUIL con dígito verificador inválido).
  4. **Auditoría**: inserción, encadenamiento, rechazo de UPDATE/DELETE,
     detección de alteración y borrado por `verificar_integridad`.
  5. **Generador de contrato**: golden de texto normalizado de DOCX y PDF;
     idempotencia; fallo ruidoso ante dato faltante; bloqueo fuera de
     `aprobado`.
  6. **Generador de dataset**: determinismo (misma semilla → mismo hash de
     manifiesto), consistencia Ground truth ↔ oráculo del Verificador (cada
     inconsistencia inyectada produce el Hallazgo esperado; cada legajo limpio
     no produce ninguno).
  7. **Adaptadores externos** (contratos de integración, fuera del camino por
     defecto): OpenCode Go contra un servidor HTTP falso local (éxito, JSON
     inválido, timeout, 429/5xx, presupuesto, redacción de clave); Tesseract y
     LibreOffice reales dentro de la imagen Docker; una prueba de humo real
     marcada `real` que se saltea si no hay `OPENCODE_API_KEY`.
- **Módulos que se testean**: todos los anteriores a través de sus interfaces;
  no se testean funciones privadas ni se mockean colaboradores internos (los
  adaptadores falsos reemplazan solo las dependencias externas: Proveedor, OCR
  y reloj).
- **Prior art**: el repo arranca sin código; se siguen las convenciones del
  programa (pytest, `ruff`, `mypy`, CI en GitHub Actions, tests de integración
  con adaptadores falsos, como en rag-sin y Vox).

## Out of Scope

- Documentos fuera del paquete v1: garantías, certificados de trabajo, recibos
  de servicios, formularios, y cualquier tipo distinto de DNI, recibo de sueldo
  o contrato de alquiler.
- PII real: no se cargan documentos reales, no hay anonimización ni piloto con
  datos reales en v1.
- Monedas distintas de ARS (se extraen pero la regla de ingreso mínimo devuelve
  no verificable) y contratos con ajuste, indexación o cláusulas especiales.
- Firma electrónica, envío por email, notificaciones, integración con portales
  inmobiliarios, navegador/computer-use y servidor MCP (extensión futura).
- Autenticación real, multiusuario, roles y multi-tenancy: modo demo con un
  Operador configurado.
- Cola durable, worker, reintentos con backoff, lease, presupuesto distribuido
  y trazas OTel (P6); pruebas de caos más allá de la reanudación básica.
- PostgreSQL desplegado, object storage, HTTPS/dominio y cualquier activación
  paga (deploy-ready, no deploy).
- Reabrir un legajo aprobado o editar un Snapshot aprobado; detección de
  fraude o duplicados entre legajos distintos; idiomas distintos del español
  en la UI.
- Validez legal del contrato generado: la plantilla es una demostración
  sintética.

## Further Notes

- **Estándar de aceptación**: `../research/portafolio-ai-engineer.md` (Ficha 3
  — DocAgent, Ficha 6 — extensión long-running, sección 6, Anexo A) y los ADRs
  del hub 0001–0005. Este repo implementa la Ficha 3 y deja los seams de la
  Ficha 6.
- **Estado del entorno (21/12/2026)**: no existe `.env.local` en el hub, así
  que la corrida real queda pendiente de clave OpenCode Go. La Fase A de P6
  (`workstreams/p6-long-running/fase-a.md`) se publicó durante el cierre de esta
  Fase A y se leyó antes de cerrar: la sección «Preparación para P6» mapea sus
  dependencias P3-D1 a P3-D6. El host no tiene Tesseract en el PATH: el OCR real
  corre en la imagen Docker.
- **Presupuesto**: USD 0 en efectivo; solo OpenCode Go con la clave del owner
  y topes configurables. Ninguna métrica de este repo se publica sin corrida
  reproducible (fecha, commit, condiciones, N).
- **Decisiones pendientes del owner** (no bloquean la Fase B):
  1. Nombre y descripción del repositorio público en GitHub y su creación
     (ADR 0004 del hub); el nombre de trabajo es `docagent-alquileres`.
  2. Grabación y narración del video de 3 minutos: guion y demo reproducible
     salen del repo; si lo graba el owner o se automatiza con capturas es
     decisión suya.
  3. Publicación del post/write-up y del repo (requiere OK del owner). El
     borrador del post (800–1.500 palabras + resumen en inglés) es el
     entregable del ticket 15 y se escribe en Fase B; publicarlo no.
  4. Valores de reglas de negocio para un cliente real (3×, 60 días, 5 %,
     presupuestos): los defaults son de demo, no asesoramiento legal.
  5. Disponibilidad de `OPENCODE_API_KEY` (`.env.local`) para la corrida real;
     sin ella el ticket 12 queda «pendiente de clave OpenCode Go».
  6. Cualquier piloto con datos reales o uso con un cliente: fuera de alcance
     v1; requiere decisión del owner y otro análisis de privacidad.
  7. PostgreSQL en el compose deploy-ready cuando se integre P6 (heredada de
     P6): la v1 de P3 usa SQLite por defecto; el modo durable de P6 requiere
     PostgreSQL y lo agrega en Fase B sin cambiar el dominio.
- **Riesgos conocidos**: que el proyecto parezca un CRUD/OCR viejo (mitigación:
     la demo y el README abren con extracción + evidencia + verificación +
     evals + HITL); sobreajustar prompts al split eval (mitigación: `dev` para
     desarrollo, condiciones y límites explícitos); dataset pesado en git
     (mitigación: PDFs/imágenes livianos, manifiesto con hashes y muestra
     mínima para tests); Tesseract/LibreOffice ausentes en el host Windows
     (mitigación: Docker); confundir la corrida determinista con calidad del
     modelo (mitigación: secciones y condiciones separadas en el reporte).
