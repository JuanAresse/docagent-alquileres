# 07: Aprobación humana, Snapshot aprobado inmutable y versionado

**What to build:** Desde la UI o la API, el **Operador** aprueba un Legajo en `listo_para_aprobacion` y el sistema crea un **Snapshot aprobado** inmutable, con hash y versión, que contiene los valores canónicos finales (extraídos o corregidos por humanos), el Operador, la fecha/hora y el hash del contenido; el Legajo pasa a `aprobado`. Aprobar con Excepciones abiertas, Pasos incompletos o en otro estado se rechaza con 409. La UI muestra quién aprobó qué y cuándo. Contexto: `.scratch/docagent/spec.md`, ADR 0002, ADR 0004 y ADR 0008.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] `POST /api/legajos/{id}/aprobar` solo en `listo_para_aprobacion`, con cero Excepciones abiertas y todos los Pasos hasta Verificación completados: crea Snapshot aprobado versión 1 (documentos con tipo y campos canónicos, valores corregidos incluidos), `hash_contenido` SHA-256 sobre JSON canónico, `aprobado_por` (Operador configurado) y `aprobado_en`; pasa el Legajo a `aprobado`; responde 200 con el snapshot.
- [ ] Gates: aprobar en `ingresado`, `en_procesamiento`, `requiere_revision`, `error_procesamiento`, `rechazado`, `aprobado` o `contrato_generado` → 409 con código estable y sin efectos; segunda aprobación → 409.
- [ ] Inmutabilidad: no existe operación de dominio que modifique o borre un Snapshot aprobado y la base lo impide con triggers (UPDATE/DELETE rechazados); el hash registrado se recalcula y coincide con el contenido (test).
- [ ] Hash estable: los mismos datos producen el mismo hash; cambiar un solo valor cambia el hash.
- [ ] Evento de auditoría de aprobación con Operador, versión y hash del snapshot (sin valores de campos personales).
- [ ] UI: botón «Aprobar» visible solo en `listo_para_aprobacion` con confirmación; tras aprobar, el detalle muestra versión, hash, Operador y fecha de aprobación; las acciones de revisión desaparecen.
- [ ] Tests en la costura API: aprobación de un legajo con valores corregidos (snapshot refleja la corrección y no el valor previo); gates por estado; recalculo de hash; triggers de inmutabilidad; auditoría.
