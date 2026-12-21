# 02: Recepción de legajo: carga de archivos/ZIP, hash, procedencia y duplicados

**What to build:** Un Operador carga desde la página inicial o por API un conjunto de archivos o un ZIP y el sistema crea un **Legajo** en estado `ingresado`: valida formatos y tamaño, guarda los originales una sola vez por hash SHA-256, registra la **Procedencia** de cada **Documento**, colapsa **Duplicados** dentro del mismo legajo e informa los archivos ignorados de un ZIP. La **Recepción** deja eventos en la **Auditoría**; el Paso `recepcion` se registra como completado al primer `procesar` (ticket 03). Contexto: `.scratch/docagent/spec.md`, ADR 0001, ADR 0005, ADR 0007.

**Blocked by:** 01

**Status:** ready-for-agent

- [x] `POST /api/legajos` acepta multipart con archivos sueltos o un ZIP y un campo opcional `fecha_referencia` (fecha ISO; por defecto la fecha de recepción). Responde 201 con `id`, `estado: "ingresado"`, `fecha_referencia`, documentos (`id`, nombre original, tamaño, sha256, tipo de archivo, páginas), `duplicados` e `ignorados`.
- [x] Validación por contenido (magic bytes) además de extensión: PDF, PNG y JPG hasta el tamaño máximo configurable (20 MB por defecto). En subida directa, archivo no admitido, vacío o demasiado grande → 422 con detalle por archivo y sin crear legajo. En ZIP, los archivos no admitidos se ignoran y se listan en `ignorados`; entradas con rutas inseguras (zip-slip) también se ignoran.
- [x] Almacén de originales direccionado por contenido: el binario se guarda una sola vez por hash SHA-256; subir dos veces el mismo archivo en el mismo envío registra un solo Documento y el resto como `duplicados`, sin duplicar el binario.
- [x] Procedencia persistida por Documento: nombre original, tamaño, sha256, fecha/hora de recepción y Operador configurado. `fecha_referencia` persistida en el Legajo.
- [x] Eventos de auditoría de legajo recibido, documento registrado y duplicado descartado (sin valores de campos personales).
- [x] Página `/` con formulario de carga (archivos múltiples o ZIP) que crea el legajo y muestra su id y estado, o los errores de validación; aviso visible de «solo datos sintéticos».
- [x] Tests en la costura API: archivos sueltos válidos, ZIP válido, ZIP con ignorados y zip-slip, duplicados dentro del mismo envío, formato no admitido, contenido inválido con extensión válida, tamaño excedido, `fecha_referencia` explícita, original guardado una sola vez y eventos de auditoría presentes.

## Comments

### 2026-12-21 — Implementación (Fase B)

Cerrado en la rama `ticket/02-recepcion` (basada en `feat/docagent-v1` con el ticket 01).

- Código y tests: `1b4b331` — `feat: recepción de legajos con archivos/ZIP, almacén por hash, duplicados y auditoría`.
- README: `2acfc5c` — `docs: documenta la recepción de legajos y la UI de carga en el README`.

Evidencia local (Windows, Python 3.13.0 en `.venv`, pypdf 7.4.2, 2026-12-21):

- `.venv\Scripts\python -m pytest` → `141 passed, 1 warning in 8.67s` (el warning es la deprecación de terceros de `starlette.testclient` sobre `httpx`, ya presente en el ticket 01). Incluye los 100 tests previos y 41 tests nuevos de Recepción/UI; en `tests/test_db.py` y `tests/test_cli.py` se actualizaron las expectativas de versión de migración a `[1, 2]` por la migración 0002.
- `.venv\Scripts\ruff check .` → `All checks passed!`
- `.venv\Scripts\mypy` → `Success: no issues found in 32 source files` (estricto sobre `src/`).
- `make` no está instalado en el host Windows: no se ejecutó el binario `make`; los targets `make test`/`make lint`/`make migrate` siguen equivaliendo a los comandos documentados en README y no requirieron cambios.
- Wheel construido con `.venv\Scripts\python -m pip wheel . --no-deps`: incluye `0001_auditoria.sql`, `0002_legajos_documentos.sql` y `templates/{base,inicio,legajo_creado}.html`.
- `git merge feat/docagent-v1`: no hizo falta; `feat/docagent-v1` sigue en `b32a63e`, ancestro de esta rama.

Decisiones y notas para los tickets 03+:

- Migración `0002_legajos_documentos.sql`: `legajos(id TEXT UUID hex, estado CHECK de los 8 estados, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en)` y `documentos(id INTEGER PK AUTOINCREMENT, legajo_id FK, nombre_original, tamano, sha256, tipo_archivo, paginas, creado_en, UNIQUE(legajo_id, sha256))`.
- `docagent.almacen.AlmacenContenido(settings.data_dir)`: `guardar(bytes) -> sha256` (atómico temp + `os.replace`, idempotente), `leer(sha256) -> bytes` (404 `objeto_no_encontrado`), `ruta(sha256)` y `existe(sha256)`. Los originales viven en `<data_dir>/objetos/<sha256>`; los próximos Pasos leen con `leer(documento.sha256)`.
- `docagent.ingreso`: `recibir_legajo(...) -> LegajoRecepcion`; `obtener_legajo(db, id)` y `documentos_de_legajo(db, id)` para leer Procedencia; `EstadoLegajo` vive en `docagent.dominio`. `legajos.creado_en`/`documentos.creado_en` = `fecha_recepcion`; la `fecha_referencia` por defecto es la fecha UTC de recepción del reloj inyectado.
- Eventos de auditoría dentro de la misma transacción del alta: `legajo_recibido` (estado, fechas, contadores y resumen de Documentos/Duplicados por id/hash/tamaño/tipo/páginas/motivo), un `documento_registrado` por Documento y un `duplicado_descartado` por Duplicado (`documento_id`, `sha256`, `tamano`, `tipo_archivo`, `paginas`, `motivo`). Nunca llevan nombres originales ni contenido.
- Códigos 422 estables: `sin_archivos`, `fecha_referencia_invalida`, `archivos_invalidos`, `zip_invalido`, `zip_mezclado`, `sin_documentos_admitidos`; `detalles` por archivo `{nombre, motivo, mensaje}` y por fecha `{campo, motivo, mensaje}`. Los motivos están tabulados en README.
- Reglas de entrada: un único archivo con firma ZIP se expande aunque su extensión no sea `.zip`; ZIP + otros archivos → 422 `zip_mezclado`; ZIP sin Documentos admitidos → 422 `sin_documentos_admitidos`; `.zip` no vacío sin firma ZIP → 422 `zip_invalido`. Límites ZIP: 100 entradas, tope por entrada `DOCAGENT_MAX_TAMANO_ARCHIVO_MB`, total descomprimido 10× ese tope y contenedor ZIP ≤ total + 1 MiB. Los warnings de pypdf se silencian durante la validación para no filtrar bytes a logs.
- La UI `/` y `POST /ui/legajos` comparten `leer_archivos_subidos` + `recibir_legajo` con la API; los templates Jinja2 se empaquetan como package-data. `GET /` es la base que el ticket 06 ampliará como bandeja por estado; listado y detalle de Legajo no se implementaron en este ticket.
- Límite conocido: si la transacción de base fallara después de guardar el binario, puede quedar un objeto huérfano en `objetos/` (inocuo, direccionado por contenido); la v1 no recolecta huérfanos.
