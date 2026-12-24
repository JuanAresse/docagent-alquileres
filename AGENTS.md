# DocAgent — instrucciones para agentes

Repo: `C:\Users\juana\Documents\portafolio-ai\docagent-alquileres`.
Workstream P3 del programa de portafolio AI (hub: `C:\Users\juana\Documents\portafolio-ai`).

## Agent skills

### Issue tracker

Issues and specs live as local markdown files under `.scratch/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical triage labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `GLOSSARY.md` at the repo root and ADRs in `docs/adr/`. See `docs/agents/domain.md`.

## Lecturas obligatorias antes de diseñar o implementar

1. `GLOSSARY.md` y `docs/adr/` de este repo.
2. `.scratch/docagent/spec.md` y el ticket que se va a trabajar.
3. Del hub: `../research/portafolio-ai-engineer.md` (Ficha 3 — DocAgent, Ficha 6 —
   extensión long-running, sección 6 y Anexo A) y `../docs/adr/0001`–`0005`.
4. `../docs/opencode-go.md` si la tarea toca el Proveedor real.

## Reglas del workstream

- **Alcance v1:** un paquete documental (DNI, recibo de sueldo, contrato de
  alquiler) y la clase `otro`; ver ADR 0001. No aceptar documentos extra.
- **Sin aprobación automática:** ningún camino de código puede llevar un Legajo
  a `aprobado` sin una acción humana explícita (ADR 0002). Un Legajo sin
  Excepciones queda `listo_para_aprobacion`.
- **Evidencia:** nada de métricas, URLs, costos ni citas inventadas. Todo número
  publicado sale de una corrida o test reproducible con fecha, commit,
  condiciones y N; los límites se escriben al lado del resultado. En Fase A no
  hay métricas de resultados: los números de la spec son parámetros de diseño.
- **Presupuesto:** USD 0 en efectivo. Solo OpenCode Go con `OPENCODE_API_KEY`
  leída de `.env.local` o del entorno (hoy puede no existir: si falta, la
  corrida real queda "pendiente de clave OpenCode Go" con el comando
  documentado), más `ProveedorFalso`/`OcrFalso` y modelos locales para tests y
  evals deterministas. Nunca imprimir, loguear ni commitear claves.
- **Privacidad:** solo datos sintéticos marcados como tales; cero PII real.
  Logs, errores y Auditoría no llevan valores de campos personales ni claves
  (ADR 0005). La demo advierte que no debe usarse con documentos reales.
- **Durabilidad:** el estado del pipeline vive persistido por Paso (ADR 0006);
  no guardar estado de negocio en memoria de proceso. P6 (long-running) suma
  cola, reintentos, presupuesto y OTel sobre esta base; no cambiar el modelo de
  dominio para P6 sin coordinarlo.
- **Git:** commits lógicos en `main` local o ramas del repo; prohibido
  force-push. Crear repositorios públicos nuevos, abrir issues/PRs en repos de
  terceros, publicar paquetes o registries, hacer anuncios públicos o cambiar la
  visibilidad del repo requiere OK del owner (ADR 0004 del hub). El repo remoto
  público actual es `https://github.com/JuanAresse/docagent-alquileres` (`main`
  en `b309137`, CI en verde).
- **Deploy-ready, no deploy:** nada de contratar servicios ni activar
  credenciales (ADR 0005 del hub).
- **Herramientas locales:** `tesseract` no está en el PATH de Windows; el OCR
  real y la conversión DOCX→PDF corren en la imagen Docker. `git`, Python 3.13
  y Docker están disponibles en el host.

## Convenciones de código (estándar para `/code-review`)

- Python ≥ 3.12, paquete instalable `docagent`; FastAPI, Pydantic v2
  (`pydantic-settings` para configuración) y SQLite por defecto.
- El vocabulario de dominio es el de `GLOSSARY.md` y se usa también en
  identificadores públicos y campos JSON (`Legajo`, `Documento`, `Hallazgo`,
  `Excepcion`, `SnapshotAprobado`, `ContratoGenerado`). La plomería técnica
  puede ir en inglés.
- Tipos estáticos en todo el código de aplicación; `ruff` y `mypy` en CI.
- La salida del Proveedor se valida con Pydantic (campos extra prohibidos,
  modelos `frozen` para resultados persistidos); nada de `dict` sueltos
  cruzando interfaces de dominio.
- Reglas de verificación y Cruce OCR/Confianza son funciones puras,
  determinísticas y sin I/O; el reloj y la Fecha de referencia se inyectan.
- Tests por defecto sin red y deterministas: `ProveedorFalso`/`OcrFalso`;
  los adaptadores reales (Tesseract, OpenCode Go, LibreOffice) se prueban con
  contratos/integración marcados (`-m integracion`, `-m real`), nunca en el
  camino por defecto.
- Errores de dominio con códigos estables y mensajes en español; los detalles
  técnicos van a logs estructurados sin valores personales.
- Todo Paso y toda acción humana registran eventos en la Auditoría a través de
  la interfaz del módulo de auditoría; nunca se escribe la tabla directamente.
- Los tests se escriben en las costuras acordadas en la spec (API HTTP, CLI de
  evaluación, Verificador, Cruce/Confianza, auditoría, contrato generado), no
  contra detalles de implementación.
