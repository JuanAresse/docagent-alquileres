# 07: Aprobación humana, Snapshot aprobado inmutable y versionado

**What to build:** Desde la UI o la API, el **Operador** aprueba un Legajo en `listo_para_aprobacion` y el sistema crea un **Snapshot aprobado** inmutable, con hash y versión, que contiene los valores canónicos finales (extraídos o corregidos por humanos), el Operador, la fecha/hora y el hash del contenido; el Legajo pasa a `aprobado`. Aprobar con Excepciones abiertas, Pasos incompletos o en otro estado se rechaza con 409. La UI muestra quién aprobó qué y cuándo. Contexto: `.scratch/docagent/spec.md`, ADR 0002, ADR 0004 y ADR 0008.

**Blocked by:** 06

**Status:** ready-for-agent

- [x] `POST /api/legajos/{id}/aprobar` solo en `listo_para_aprobacion`, con cero Excepciones abiertas y todos los Pasos hasta Verificación completados: crea Snapshot aprobado versión 1 (documentos con tipo y campos canónicos, valores corregidos incluidos), `hash_contenido` SHA-256 sobre JSON canónico, `aprobado_por` (Operador configurado) y `aprobado_en`; pasa el Legajo a `aprobado`; responde 200 con el snapshot.
- [x] Gates: aprobar en `ingresado`, `en_procesamiento`, `requiere_revision`, `error_procesamiento`, `rechazado`, `aprobado` o `contrato_generado` → 409 con código estable y sin efectos; segunda aprobación → 409.
- [x] Inmutabilidad: no existe operación de dominio que modifique o borre un Snapshot aprobado y la base lo impide con triggers (UPDATE/DELETE rechazados); el hash registrado se recalcula y coincide con el contenido (test).
- [x] Hash estable: los mismos datos producen el mismo hash; cambiar un solo valor cambia el hash.
- [x] Evento de auditoría de aprobación con Operador, versión y hash del snapshot (sin valores de campos personales).
- [x] UI: botón «Aprobar» visible solo en `listo_para_aprobacion` con confirmación; tras aprobar, el detalle muestra versión, hash, Operador y fecha de aprobación; las acciones de revisión desaparecen.
- [x] Tests en la costura API: aprobación de un legajo con valores corregidos (snapshot refleja la corrección y no el valor previo); gates por estado; recalculo de hash; triggers de inmutabilidad; auditoría.

## Comments

### 2026-12-22 - Implementación (Fase B)

Cerrado en la rama `ticket/07-aprobacion` (basada en `feat/docagent-v1` con los
tickets 01–06, 09 y 10 mergeados).

- `0baacfa` - `feat: aprobacion humana con migracion 0007, Snapshot inmutable y endpoint /aprobar`
- `4f3c05a` - `feat: UI de aprobacion con confirmacion, resumen del Snapshot y acciones ocultas tras aprobar`
- README y cierre del ticket en el commit de documentación que contiene este comentario.

Evidencia local (Windows, Python 3.13.0 en `.venv`, 2026-12-22 UTC):

- `.venv\Scripts\python -m pytest -q` -> `534 passed, 1 skipped, 1 warning in 126.03s` (519 tests previos en verde + 15 tests nuevos: 12 de API/servicio/hash y 3 de UI; el skip es el smoke real de OpenCode Go sin `OPENCODE_API_KEY` y el warning es la deprecación de terceros de `starlette.testclient` sobre `httpx`). Sin red: SQLite, directorios temporales, `ProveedorFalso`/`OcrFalso` y reloj inyectado.
- `.venv\Scripts\ruff check .` -> `All checks passed!`
- `.venv\Scripts\mypy` -> `Success: no issues found in 77 source files` (mypy estricto sobre `src/`).

Migración y tabla (`src/docagent/db/migraciones_sql/0007_snapshots_aprobados.sql`; no se editaron 0001–0006):

- `snapshots_aprobados(id PK AUTOINCREMENT, legajo_id TEXT NOT NULL FK legajos ON DELETE RESTRICT, version INTEGER NOT NULL CHECK version >= 1, hash_contenido TEXT NOT NULL CHECK length = 64, contenido_json TEXT NOT NULL, aprobado_por TEXT NOT NULL CHECK no vacío, aprobado_en TEXT NOT NULL, creado_en TEXT NOT NULL, UNIQUE (legajo_id, version))`.
- Índice `idx_snapshots_aprobados_legajo ON snapshots_aprobados (legajo_id, version)`.
- Triggers SQLite `snapshots_aprobados_sin_update` y `snapshots_aprobados_sin_delete` (`BEFORE UPDATE`/`BEFORE DELETE` con `RAISE(ABORT, ...)`); probados con `pytest.raises(sqlite3.IntegrityError)` sobre `UPDATE` de hash/contenido y `DELETE`, verificando que la fila y el hash recalculado no cambian. Límite conocido (ADR 0008): control total del archivo SQLite podría quitar triggers; en operación normal la base lo impide y no existe operación de dominio que modifique/borre Snapshots.
- `aprobado_en` y `creado_en` guardan el mismo instante UTC del reloj inyectado. Se actualizaron solo las expectativas de versiones/tablas/triggers de migración en `tests/test_db.py` y `tests/test_cli.py`.

Contenido y hash del Snapshot (`docagent.revision.modelos`, `docagent.revision.snapshot`):

- Modelos Pydantic `frozen`, `extra="forbid"`: `ContenidoSnapshot(version: Literal[1] = 1, fecha_referencia: date, documentos: list[DocumentoSnapshot], campos_corregidos: list[CampoCorregido])`; `DocumentoSnapshot(documento_id: int >= 1, tipo: TipoDocumento, campos: dict[str, str])`; `CampoCorregido(documento_id: int >= 1, campo: str)`; `SnapshotAprobado(id, legajo_id, version, hash_contenido, contenido: ContenidoSnapshot, aprobado_por, aprobado_en, creado_en)` con validación `version == contenido.version`.
- Forma exacta del `contenido_json` canónico: `{"campos_corregidos":[{"campo":"fecha_emision","documento_id":4}],"documentos":[{"campos":{"...":"..."},"documento_id":1,"tipo":"contrato_alquiler"}, ...],"fecha_referencia":"2026-07-18","version":1}`. No incluye `legajo_id` (ni en el contenido ni en el JSON hasheado), para que el hash dependa solo de los datos aprobados y la Fecha de referencia.
- Decisiones documentadas: solo Documentos del paquete (`dni`, `recibo_sueldo`, `contrato_alquiler`) ordenados por `documento_id`; los Documentos `otro` se excluyen del contenido (test con `C03` aceptado justificadamente y `otro` fuera del Snapshot); `campos` incluye solo campos con valor canónico no nulo (extraídos o corregidos por humanos), con nombres ordenados; `campos_corregidos` siempre está presente (lista vacía si no hubo correcciones) y enumera los campos incluidos con `origen='correccion_humana'` ordenados por `(documento_id, campo)`.
- `hash_contenido` = SHA-256 hex de `serializar_canonico(contenido.model_dump(mode="json"))` (UTF-8, claves ordenadas, sin espacios, `ensure_ascii=False`). Funciones puras `serializar_contenido(contenido) -> str`, `calcular_hash_contenido(contenido) -> str` y `construir_contenido_snapshot(fecha_referencia, documentos, clasificaciones, campos) -> ContenidoSnapshot`. Test con JSON canónico literal independiente + SHA-256 con `hashlib`: mismo contenido → mismo hash; cambiar un valor → otro hash; el `contenido_json` guardado coincide con el literal y el hash registrado coincide con el recálculo.

Servicio de aprobación (`docagent.revision`):

- `Revisor.aprobar_legajo(legajo_id) -> SnapshotAprobado` (mismo `Revisor` construido por `crear_revisor(servicios)`, Operador de `Settings.operador` y reloj inyectado). Compuertas antes de escribir: inexistente → 404 `legajo_no_encontrado`; estado distinto de `listo_para_aprobacion` (incluye `ingresado`, `en_procesamiento`, `requiere_revision`, `error_procesamiento`, `rechazado`, `aprobado` y `contrato_generado`) → 409 `transicion_invalida`; Excepción abierta → 409 `excepciones_abiertas`; Snapshot previo → 409 `snapshot_ya_existente`; Pasos `recepcion`/`clasificacion`/`extraccion`/`verificacion` no `completado` o con versión/hash de entradas no vigente (`Procesador.pasos_vigentes(legajo_id)`, público, valida con las claves de entrada actuales) → 409 `pasos_no_vigentes`.
- En una sola transacción (`BaseDatos.transaccion()`): inserta Snapshot versión 1, pasa el Legajo a `aprobado` actualizando `actualizado_en`, y registra `legajo_aprobado` con actor Operador y payload exacto `{"version": 1, "hash_contenido": "<sha256>", "estado": "aprobado"}` mediante `Auditoria.registrar` (misma transacción vía SAVEPOINT). Segunda aprobación → 409 `transicion_invalida` y un solo Snapshot. Log `legajo_aprobado` en `docagent.revision` solo con `legajo_id`, `snapshot_id`, `version`, `hash_contenido` y `estado_legajo`; test de redacción en logs y Auditoría sin valores de campos personales.
- Helpers de repositorio: `guardar_snapshot_aprobado(con, ...)`, `marcar_legajo_aprobado(con, ...)`, y para el ticket 08 `obtener_snapshot_aprobado(db, legajo_id, version=None) -> SnapshotAprobado | None` (exportado desde `docagent.revision` y `docagent.revision.repositorio`), que devuelve el contenido ya tipado (`SnapshotAprobado.contenido: ContenidoSnapshot`); la Generación debe usar exclusivamente esta lectura y no releer `campos_extraidos`.

API HTTP y UI:

- `POST /api/legajos/{legajo_id}/aprobar` (sin cuerpo o `{}`) → 200 con `DetalleLegajo` actualizado (`estado: "aprobado"`, `snapshot: SnapshotAprobadoDetalle`); 404/409 con el envelope existente. `DetalleLegajo` suma `snapshot: SnapshotAprobadoDetalle | None = None`; `SnapshotAprobadoDetalle` (`frozen`, `extra="forbid"`) tiene `id`, `version`, `hash_contenido`, `aprobado_por`, `aprobado_en` (datetime UTC) y `contenido: ContenidoSnapshot`. `GET /api/legajos/{id}` incluye `snapshot` (`null` antes de aprobar; el mismo objeto tras aprobar) armado en `api.consultas.obtener_detalle` con `obtener_snapshot_aprobado`.
- UI `/legajos/{id}`: en `listo_para_aprobacion` muestra sección «Aprobar legajo» con formulario `POST /ui/legajos/{id}/aprobar` (`onsubmit="return confirm(...)"`, botón «Aprobar Legajo»); el formulario de rechazo del Legajo sigue disponible en `listo_para_aprobacion`. El handler usa el mismo `Revisor`: éxito → `303` a `/legajos/{id}`; error de dominio → re-render HTML 409/404 con mensaje legible. Tras aprobar (o en estado posterior) el detalle muestra la tarjeta «Snapshot aprobado» con Versión, Hash del contenido (SHA-256), Aprobado por, Fecha de aprobación UTC y contenido desplegable; oculta las acciones de revisión/aprobación/rechazo y conserva el aviso de solo datos sintéticos y el Operador activo.

Tests nuevos (`tests/test_aprobacion_api.py`, 12; `tests/test_aprobacion_ui.py`, 3):

- API/servicio: hash canónico estable/sensible y literal independiente; aprobación feliz de Legajo limpio (`listo_para_aprobacion` → `aprobado`, Snapshot v1 con hash/Operador/fecha del reloj, contenido exacto, sin `legajo_id`, Auditoría `legajo_aprobado` e integridad, detalle y persistencia, `obtener_snapshot_aprobado`); aprobación con valor corregido por humano (`origen='correccion_humana'`, `fecha_emision` corregida `2026-07-10` en el Snapshot y `2026-07-05` ausente, `campos_corregidos`); `otro` excluido y Operador configurado distinto del default; 404 y gates 409 por `ingresado`, `en_procesamiento`, `requiere_revision`, `error_procesamiento`, `rechazado`, `aprobado` y `contrato_generado` simulado, sin efectos; segunda aprobación 409 con un solo Snapshot; Legajo rechazado; Excepción abierta insertada en DB → 409 `excepciones_abiertas`; Pasos no vigentes/incompletos (`verificacion` en curso, hash de `extraccion` cambiado, `recepcion` ausente) → 409 `pasos_no_vigentes`; triggers de inmutabilidad y recálculo de hash; ningún camino automático produce `aprobado` ni Snapshot; redacción en logs/Auditoría.
- UI: botón «Aprobar Legajo» con confirmación solo en `listo_para_aprobacion` (rechazo sigue visible; ausente en `requiere_revision`); POST UI → `303`, resumen visible con versión, hash, Operador y fecha, sin formularios de revisión/rechazo/aprobación, aviso sintético y Operador activo; errores HTML 409 (estado inválido y segunda vez) y 404; un solo Snapshot tras doble POST.

Fuera de alcance (no implementado en este ticket): Generación de contrato DOCX/PDF (`POST /api/legajos/{id}/contrato`, ticket 08), evaluación (11) y seed (13); no se tocaron otros tickets ni el hub.
