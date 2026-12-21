# 08: Generación del Contrato generado (DOCX y PDF) solo desde el Snapshot aprobado

**What to build:** En estado `aprobado`, el **Operador** genera el contrato de locación (`contrato_locacion@1`, cláusulas fijas sintéticas con leyenda «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL») usando únicamente los datos del **Snapshot aprobado**; el sistema produce DOCX y PDF (LibreOffice headless en la imagen Docker), registra el **Contrato generado** (versión, plantilla, versión y hash del snapshot, hashes de DOCX y PDF, Operador, fecha), pasa el Legajo a `contrato_generado` y ofrece la descarga desde la UI y la API. La generación es idempotente y falla ruidosamente si falta un dato o el estado no corresponde. Contexto: `.scratch/docagent/spec.md`, ADR 0004, ADR 0006 y ADR 0010.

**Blocked by:** 07

**Status:** ready-for-agent

- [ ] `POST /api/legajos/{id}/contrato` permitido en `aprobado` (genera; 409 en cualquier otro estado distinto de `contrato_generado`, sin crear archivos ni registros) y en `contrato_generado` (idempotente: devuelve el contrato existente sin regenerar); arma el contexto exclusivamente desde el Snapshot aprobado, renderiza la plantilla `contrato_locacion@1` a DOCX y lo convierte a PDF con LibreOffice headless; registra el Paso `generacion` (versión, clave de idempotencia) y el Contrato generado (versión 1, plantilla, versión y hash del snapshot, `docx_sha256`, `pdf_sha256`, `generado_por`, `generado_en`), pasa a `contrato_generado` y emite evento de auditoría.
- [ ] Idempotencia: repetir la generación en `contrato_generado` devuelve el contrato existente con los mismos hashes y sin crear archivos ni versiones nuevas.
- [ ] `GET /api/legajos/{id}/contrato/{version}/docx` y `.../pdf` devuelven el archivo con content-type y nombre correctos; la UI muestra enlaces de descarga y metadatos (versión, plantilla, quién aprobó y cuándo, fecha de generación).
- [ ] El contrato contiene todos los marcadores de la spec sustituidos por valores del snapshot (incluida la fecha de emisión con reloj inyectado) y ningún marcador sin sustituir; un dato faltante para el render produce error claro, sin contrato registrado ni cambio de estado.
- [ ] Test dorado determinístico: con un snapshot fijo y reloj congelado, el texto normalizado del DOCX y el texto extraído del PDF coinciden con un golden fijo del repo; el PDF contiene los mismos datos que el DOCX. El test usa un conversor falso en el camino rápido y el golden real con LibreOffice en la imagen Docker (marcado `integracion`).
- [ ] Prueba de procedencia: un valor corregido por el Operador aparece en el contrato y el valor previo no; ningún campo fuera del snapshot se usa.
- [ ] La imagen Docker suma LibreOffice (`libreoffice-writer` o equivalente) y el test de integración convierte un DOCX a PDF dentro del contenedor.
