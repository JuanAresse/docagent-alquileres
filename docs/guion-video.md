# Guion del video de 3 minutos — DocAgent

> **Estado: VIDEO PENDIENTE DE DECISIÓN/GRABACIÓN DEL OWNER.** Este documento es
> solo el guion reproducible; **no hay video grabado, archivo de video ni URL
> pública**. La grabación, publicación y difusión requieren decisión y acción
> explícita del owner (y OK de publicación, ADR 0004 del hub). Ningún agente
> grabó ni declara cumplido este ítem del Anexo A.

Formato sugerido: 3:00 máx., pantalla + voz en off, **MP4 1920×1080, 30 fps,
H.264/AAC** (o WebM); fuente de terminal ≥16 pt, navegador al 100–110 %;
subtítulos **ES** incrustados o SRT y pista **EN** (siempre visibles porque el
video se ve sin sonido). Solo datos sintéticos: no mostrar documentos reales,
`.env.local`, claves ni rutas locales de la máquina del autor. Cerrar con
pantalla de cierre con enlaces al repo/README, reporte y ADRs (actualizar la URL
pública solo cuando el owner publique el repo).

## Preparación previa (no se graba o se acelera)

Desde la raíz del repo, con Docker arriba y `.venv` instalado:

```powershell
docker compose down -v                 # demo limpia; borra el volumen anterior
docker compose up --build -d           # levanta app + UI en http://localhost:8000
docker compose exec app docagent seed  # idempotente: fixtures + 4 Legajos sintéticos
Start-Process http://localhost:8000/
```

Ventanas sugeridas: (A) terminal en la raíz del repo; (B) navegador en
`http://localhost:8000/`; (C) pestaña con el reporte
`docs/evaluacion-docagent.md` o una slide con la tabla de resultados (para
1:50–2:20). Ensayar el recorrido una vez y luego hacer `docker compose down -v`
+ `docker compose up --build -d` + seed para grabar desde cero.

Datos sintéticos de la demo (ticket 13): el seed crea `demo-limpio` (`dev-001`,
`listo_para_aprobacion`, 0 Excepciones), `demo-discrepancia` (`dev-002`,
`requiere_revision`, 1 Excepción `R10_confianza_minima`), `demo-regla-negocio`
(`dev-019`, 3 Excepciones: `R02`, `R04`, `R05`) y `demo-documento-otro`
(`dev-017`, 4 Excepciones: `C03`, `R04`, `R05`, `R07`). En
`demo-discrepancia`, `ingreso_neto` del recibo viene del Ground truth/OCR como
`2051400.00` (fragmento visible `ARS 2.051.400,00`) y el fixture del Proveedor
lo altera +2 % a `2092428.00` para demostrar la discrepancia de fuentes.

## Escaleta y guion

| Tiempo | Qué se ve | Narración ES (voz en off) | Subtítulo EN sugerido |
|---|---|---|---|
| **0:00–0:15** | Placa simple «DocAgent — ingreso documental para alquileres» sobre la bandeja de la UI o documentos sintéticos rotulados. Texto en pantalla: «DNI + recibo + contrato → Legajo verificado». | «Un legajo de alquiler llega como una carpeta de DNI, recibos y contratos. Leerlo a mano es lento y un dato mal leído puede terminar en un contrato firmado. DocAgent es un pipeline con estado que convierte esa carpeta en un Legajo verificado y un contrato listo para revisión humana.» | "A rental application arrives as a folder of IDs, payslips and contracts. Manual review is slow, and one misread field can end up in a signed contract. DocAgent is a stateful pipeline that turns that folder into a verified case file and a contract ready for human review." |
| **0:15–0:25** | Arquitectura en pantalla (diagrama Mermaid del README): Recepción → Clasificación → Extracción (Proveedor + OCR + Cruce) → Verificación `reglas@1` → HITL → Snapshot → Generación DOCX/PDF → Auditoría. | «Recibe, clasifica, extrae con evidencia y cruza OCR; verifica con reglas determinísticas, pone cada excepción en una bandeja humana, y solo genera el contrato desde un snapshot aprobado. Todo queda auditado.» | "It ingests, classifies and extracts with evidence, cross-checks against OCR, verifies with deterministic rules, routes every exception to a human inbox, and generates the contract only from an approved snapshot. Everything is audited." |
| **0:25–0:40** | Terminal (A): `docker compose up --build -d` (mostrar `healthy` con `docker compose ps`) y `docker compose exec app docagent seed` (mostrar los 4 Legajos y `requiere_revision` / `listo_para_aprobacion`). Pasar a (B) `http://localhost:8000/`: aviso «Solo datos sintéticos», Operador `operador-demo`, Bandeja con los 4 Legajos. | «Sin clave y sin red externa: `docker compose up` y `docagent seed` crean cuatro Legajos sintéticos. La bandeja muestra primero los que requieren revisión y deja listo para aprobación al limpio.» | "With no API key and no external network, `docker compose up` and `docagent seed` create four synthetic cases. The inbox shows review cases first and leaves the clean one ready for approval." |
| **0:40–1:05** | Clic en `demo-discrepancia`. Mostrar «Legajo demo-discrepancia», estado `requiere_revision`, 4 Documentos (`contrato_alquiler.pdf`, `dni_dorso.png`, `dni_frente.jpg`, `recibo_sueldo.pdf`). Bajar a **Campos extraídos** y resaltar la fila `ingreso_neto` del recibo: Confianza `baja`, origen `proveedor`, causa `discrepancia_fuentes`, Evidencia «Documento …, recibo_sueldo.pdf, página 1: “ARS 2.051.400,00”» y candidatos `ocr: 2051400.00` / `proveedor: 2092428.00`. Bajar a **Hallazgos** (`R10_confianza_minima`, discrepancia) y **Excepciones**: Excepción 1 `R10_confianza_minima`. | «Abrimos la discrepancia: el OCR y el Ground truth leen 2.051.400 pesos; el Proveedor leyó 2.092.428. No se elige en silencio: la Confianza baja a baja, se muestran ambos candidatos con la evidencia en la página 1 y se abre una Excepción que bloquea la aprobación.» | "We open the discrepancy case: OCR and Ground Truth read 2,051,400 pesos; the model read 2,092,428. It does not silently pick one: confidence drops to low, both candidates are shown with evidence from page 1, and an exception blocks approval." |
| **1:05–1:20** | En el formulario de la Excepción: seleccionar el radio `ocr: 2051400.00`, escribir motivo (por ejemplo «Se asigna el valor respaldado por el OCR del recibo») y clic en **Asignar valor**. La página recarga: estado `listo_para_aprobacion`; la Excepción quedó resuelta; `ingreso_neto` ahora vale `2051400.00` con origen `correccion_humana` y Confianza alta. | «El operador elige el valor respaldado por el OCR, escribe el motivo y asigna el valor. La re-verificación automática deja el Legajo listo para aprobación, con la corrección registrada.» | "The operator picks the OCR-backed value, writes a reason and assigns it. Re-verification leaves the case ready for approval, with the correction recorded." |
| **1:20–1:32** | Clic en **Aprobar Legajo** y aceptar el diálogo de confirmación. Mostrar la tarjeta **Snapshot aprobado**: Versión 1, hash SHA-256, Aprobado por `operador-demo`, fecha. | «Aprobar es una acción humana explícita: no hay aprobación automática. Se crea un Snapshot aprobado inmutable con hash y queda registrado quién aprobó y cuándo.» | "Approval is an explicit human action: there is no auto-approval. An immutable approved snapshot is created with a hash, recording who approved it and when." |
| **1:32–1:50** | Clic en **Generar contrato** y confirmar. Mostrar estado `contrato_generado` y tarjeta **Contrato generado**: Versión 1, `contrato_locacion@1`, hash del snapshot, hashes DOCX/PDF, Generado por. Clic en **Descargar DOCX** y en **Descargar PDF**; abrir el PDF y mostrar la leyenda «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL». | «El contrato se genera solo desde ese snapshot aprobado, con plantilla versionada, en DOCX y PDF, con hashes verificables. El PDF es una demostración sin validez legal. Cada evento quedó en la auditoría encadenada.» | "The contract is generated only from that approved snapshot, using a versioned template, as DOCX and PDF with verifiable hashes. The PDF is a demo with no legal validity. Every event was recorded in the hash-chained audit log." |
| **1:50–2:20** | (C) Reporte `docs/evaluacion-docagent.md` o slide «Resultados medidos» con dos bloques. **Real OpenCode Go `deepseek-v4.1-flash`** (N=30 Legajos, 122 Documentos, 582 campos): exactitud por campo **579/582 = 99.5 %** (IC 95 % 98.5–99.8 %), tipo **122/122 = 100.0 %**, calidad **115/122 = 94.3 %**, detección P/R **79.4 % / 99.1 %**, straight-through **0/30**, fugas **0/20**, costo **USD 0.1477**, latencia p50/p95 **29,411 / 39,140 ms**, 0 contratos evaluados (30/30 requieren revisión). **Determinista ProveedorFalso + simulador**: campo **542/582 = 93.1 %**, tipo **120/122 = 98.4 %**, P/R **72.9 % / 100.0 %**, straight-through **2/30 = 6.7 %**, 2 contratos evaluados. | «Y cómo se mide: 30 legajos sintéticos, 122 documentos y 582 campos con intervalos de confianza. En la corrida real, el modelo acierta 99.5 % de los campos, clasifica bien el tipo, pero todos los legajos requirieron revisión y no se evaluaron contratos. La corrida determinista sirve de línea base reproducible del pipeline y las reglas. No es holdout ciego, es una sola corrida y el OCR de referencia no tiene ruido.» | "And how we measure it: 30 synthetic cases, 122 documents and 582 fields with confidence intervals. In the real run the model gets 99.5% of fields right and classifies types perfectly, but every case needed review and no contracts were evaluated. The deterministic run is a reproducible baseline for the pipeline and rules. It is not a blind holdout, it is one run, and reference OCR has no noise." |
| **2:20–2:40** | Volver a la tarjeta **Snapshot aprobado** o a la fila de `ingreso_neto` con candidatos, recuadrando «Confianza baja» y «Aprobar Legajo». Texto en pantalla: «Sin aprobación automática · Confianza = cruce Proveedor + OCR + Evidencia». | «La decisión clave es no delegar la aprobación: el modelo propone, pero la confianza sale del cruce entre Proveedor, OCR y evidencia, y la aprobación es humana. Es un trade-off: más trabajo de revisión —en la corrida real, 30 de 30— a cambio de que un error de lectura no llegue solo al contrato.» | "The key decision is not to delegate approval: the model proposes, but confidence comes from cross-checking provider, OCR and evidence, and approval is human. That is a trade-off: more review work — 30 of 30 in the real run — so a reading error never reaches the contract on its own." |
| **2:40–3:00** | Placa de cierre con 3 límites y próximos pasos: «N=30 sintéticos · una corrida · sin holdout ciego · sin usuarios reales · video pendiente de grabación del owner · P6: cola durable PostgreSQL + OTel». Links: reporte, ADRs, README. | «Los límites: datos sintéticos, N=30, una corrida, sin usuarios reales ni producción; el video queda pendiente de grabación del owner y P6 sumará cola durable PostgreSQL y OpenTelemetry. El reporte, los ADRs y la demo están en el repositorio.» | "Limits: synthetic data, N=30, one run, no real users or production; this video is pending recording by the owner, and P6 will add a durable PostgreSQL queue and OpenTelemetry. The report, ADRs and demo are in the repository." |

## Notas de producción y subtítulos

- **Subtítulos:** grabar una pista ES y una EN; incrustar ES en la parte
  inferior (no tapar botones ni valores) y ofrecer EN como SRT o segunda pista.
  Si se graba solo voz ES, revisar que los números en pantalla coincidan con
  los subtítulos.
- **Cortes:** 0:25–0:40 puede acelerarse (4×) mientras corre el build; no
  cortar la pantalla de la Excepción entre 0:40 y 1:05. En 1:05–1:20 mostrar el
  clic real en **Asignar valor** (no un salto de edición que oculte la acción
  humana).
- **No mostrar:** claves, `.env.local`, consola del navegador con datos
  personales, documentos reales ni rutas de usuario; si aparece una ruta, usar
  una carpeta genérica o el directorio del repo.
- **Números:** todos los que aparecen en el guion salen de
  `docs/evaluacion-docagent.md` / `docs/eval/*.json` (fecha 22/12/2026). Si se
  re-graba una corrida nueva, actualizar la placa de 1:50–2:20 con los números
  medidos nuevos antes de grabar; no reutilizar cifras viejas.
- **Cierre:** el video solo puede publicarse cuando el owner decida grabarlo y
  publicarlo (ADR 0004 del hub). Hasta entonces, este ítem del Anexo A sigue
  `[ ]` y figura como decisión pendiente en
  [`docs/verificacion-anexo-a.md`](verificacion-anexo-a.md).
