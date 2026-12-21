# 13: Demo en un comando y runbook de despliegue deploy-ready (sin activar)

**What to build:** `docker compose up --build` levanta la app completa (FastAPI + UI, SQLite en volumen, Tesseract y LibreOffice en la imagen) y `make seed` crea un conjunto semilla de Legajos sintéticos de demo; sin clave, con ProveedorFalso, se recorre el flujo completo: cargar → procesar → ver excepción con evidencia → corregir → aprobar → generar y descargar el contrato. Se valida con pruebas reales dentro de Docker (Tesseract, conversión DOCX→PDF, OCR) y se escribe `docs/despliegue.md` con el runbook deploy-ready y la checklist de activación como pasos humanos pendientes. Contexto: `.scratch/docagent/spec.md` (Demo y despliegue), ADR 0005 del hub y ADR 0007.

**Blocked by:** 08, 09

**Status:** ready-for-agent

- [ ] `docker compose up --build` levanta un servicio `app` con la app accesible en el puerto documentado, healthcheck, SQLite y almacén de originales en volúmenes persistentes; `/api/health` y `/api/ready` en 200; la imagen incluye Tesseract (con español), poppler y LibreOffice.
- [ ] `make seed` (o `docagent seed`) crea de forma idempotente legajos sintéticos de demo desde el dataset: al menos uno sin excepciones (listo para aprobación), uno con excepción de discrepancia de fuentes, uno con excepción de regla de negocio y uno con documento `otro`; usa ProveedorFalso/OcrFalso y no requiere clave.
- [ ] Prueba de humo E2E contra el stack levantado: subir un ZIP → procesar → ver excepción con evidencia → resolver → aprobar → generar contrato → descargar DOCX y PDF → verificar integridad de auditoría; pasa sin clave.
- [ ] Pruebas de integración dentro de Docker con adaptadores reales: Tesseract extrae texto de una imagen sintética y LibreOffice convierte un DOCX a PDF; el pipeline con `DOCAGENT_PROVEEDOR=falso` y OCR Tesseract real funciona de punta a punta.
- [ ] `docs/despliegue.md`: diagrama de arquitectura (Mermaid), variables de entorno, volúmenes y backups, healthchecks, límites de tamaño, pasos de despliegue en un servidor (deploy-ready, no ejecutados), activación del Proveedor real (pendiente de clave OpenCode Go), checklist de activación marcada como paso humano, advertencia de solo datos sintéticos y limitación de modo demo sin autenticación real.
- [ ] `.env.example` completo y comentado; quickstart del README verificado desde un clon limpio; `make up`, `make seed`, `make test`, `make eval` documentados y funcionando.
- [ ] La UI muestra de forma visible la advertencia de solo datos sintéticos y el Operador activo; nada se contrata, activa ni publica en este ticket.
