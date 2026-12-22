# 0018 — Demo sin clave: fixtures JSON derivados del Ground truth, seed idempotente y smoke E2E

**Estado:** aceptado en Fase B (22/12/2026) como decisión de P3 (ticket 13). Implementado en `docagent.seed`, `docagent.fixtures`, `docagent.smoke` y el Compose demo.

## Contexto

La demo de portafolio debía poder evaluarse y recorrerse con `docker compose
up` en minutos, sin `OPENCODE_API_KEY` ni red externa, y aun así mostrar el
flujo completo: carga → Clasificación → Extracción con Evidencia y Cruce OCR →
Verificación → Excepción con candidatos → Resolución humana → aprobación →
Snapshot → Generación DOCX/PDF → descarga → Auditoría. `ProveedorFalso` y
`OcrFalso` existían desde los primeros tickets, pero sin fixtures configurados
fallaban con `fixture_ausente` ante cualquier Documento real del dataset. El
entorno demo debía seguir siendo solo sintético y sin credenciales.

## Decisión

1. **Fixtures derivados del Ground truth `dev`.** `docagent seed` toma los 20
   Legajos `dev` del dataset versionado (79 Documentos), deriva para cada
   SHA-256 un fixture de `ProveedorFalso` (Clasificación fiel al Ground truth;
   Extracción con valores canónicos y Evidencia `{pagina, fragmento}`) y un
   fixture de `OcrFalso` (texto por página con etiquetas que los parsers OCR
   existentes leen: `N° de documento:`, `Ingreso neto:`, etc.). Los escribe de
   forma determinista y atómica en `DOCAGENT_FIXTURES_FALSO` /
   `DOCAGENT_FIXTURES_OCR` si están definidas, o en
   `<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json` y `fixtures_ocr.json`.
2. **Alteración deliberada y acotada para demostrar discrepancia de fuentes.**
   Para `dev-002` y `dev-003` el fixture del Proveedor cambia solo
   `ingreso_neto` del recibo un +2 % (`dev-002`: `2051400.00` en OCR/Ground
   truth frente a `2092428.00` del Proveedor), dentro de la tolerancia del 5 %
   para no romper `R05`/`R06`; el OCR conserva el Ground truth. El resto de los
   Legajos `dev` conserva extracción fiel. `dev-004` queda limpio para el smoke.
3. **Cuatro Legajos semilla deterministas e idempotentes.** `docagent seed`
   crea (o reanuda si quedaron a medio procesar) en la base configurada:
   `demo-limpio` (`dev-001`, `listo_para_aprobacion`, 0 Excepciones),
   `demo-discrepancia` (`dev-002`, `requiere_revision`, 1 Excepción
   `R10_confianza_minima` con `discrepancia_fuentes`, candidatos y Evidencia),
   `demo-regla-negocio` (`dev-019`, `requiere_revision`, 3 Excepciones:
   `R02`, `R04`, `R05`) y `demo-documento-otro` (`dev-017`,
   `requiere_revision`, 4 Excepciones: `C03`, `R04`, `R05`, `R07`). Los ids
   son deterministas; una segunda corrida devuelve `creado: false` y no duplica
   Legajos, archivos ni eventos de Auditoría. `recibir_legajo` acepta un
   `legajo_id` opcional solo con validación de duplicado y no vacío.
4. **Recarga en caliente y Compose sin claves.** La app recarga los JSON de
   fixtures si cambian (mtime/tamaño) y un archivo ausente equivale a fixtures
   vacíos; por eso `docker compose up -d` + `docagent seed` no requiere
   reiniciar el contenedor. El Compose de demo fija `DOCAGENT_PROVEEDOR=falso`,
   `DOCAGENT_OCR=falso`, `DOCAGENT_OPERADOR=operador-demo` y deja
   `OPENCODE_API_KEY` vacía; la imagen incluye Tesseract/poppler/LibreOffice y
   el dataset en `/app/data/sintetico/v1`, con SQLite y datos en el volumen
   `docagent_var`. `docs/despliegue.md` documenta el runbook deploy-ready sin
   activar nada.
5. **Smoke E2E sin clave reutilizable.** `scripts/smoke_e2e.py` (CLI) y
   `docagent.smoke.ejecutar_smoke_e2e` suben ZIP de `dev-003` y `dev-004` por
   la API, procesan, resuelven la discrepancia de `dev-003` con
   `asignar_valor`, aprueban, generan contrato, descargan DOCX/PDF verificando
   Content-Type, bytes mágicos y SHA-256, y verifican Auditoría e integridad;
   termina con código 0 e imprime resumen JSON.

## Alternativas consideradas

- **Fixtures escritos a mano en tests:** se desincronizan del dataset y no
  permiten recorrer el flujo con el stack real de Docker.
- **Activar el Proveedor real por defecto en la demo:** exige clave, red y
  costo; además contradice la regla de no activar credenciales en Fase B.
- **Hacer `seed` no idempotente:** duplicaría Legajos y archivos al repetir
  `docker compose run` o al levantar de nuevo la demo.
- **Usar Tesseract real por defecto en la demo:** el OCR multicolumna puede
  abrir Excepciones de confianza que confunden el recorrido principal; queda
  disponible cambiando `DOCAGENT_OCR=tesseract` y está cubierto por tests de
  integración en Docker.
- **Un `ProveedorFalso` que invente respuestas sin Ground truth:** rompería la
  trazabilidad y la ausencia de PII real.

## Consecuencias

- La demo completa se levanta con `docker compose up --build -d` +
  `docker compose exec app docagent seed` (o `make up`/`make seed`) y se
  resetea con `docker compose down -v`.
- `docs/despliegue.md` queda como runbook deploy-ready (pasos humanos no
  ejecutados); la checklist de activación sigue pendiente del owner.
- La demo es de un solo Operador sin autenticación real y solo usa datos
  sintéticos; no debe usarse con documentos reales (ADR 0005).
- Cambiar el Ground truth de `dev-002`/`dev-003` cambia la discrepancia
  mostrada; los tests de `seed` fijan el +2 % y la presencia de todos los
  fixtures `dev`.
