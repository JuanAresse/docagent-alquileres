# 0008 — Auditoría append-only con cadena de hashes por Legajo

Toda acción relevante del **Legajo** (recepción, pasos, llamadas al
**Proveedor** con modelo y versión de prompt, **Hallazgos**, **Resoluciones
humanas**, aprobación, **Generación**, **Rechazo**) se registra como evento de
**Auditoría** de solo inserción. Cada evento encadena el hash del evento
anterior del mismo legajo; triggers de la base rechazan `UPDATE` y `DELETE`, y
una función de integridad recalcula la cadena y detecta alteraciones.

## Considered Options

- Tabla de log común (mutable): no prueba que nada se alteró.
- Servicio de auditoría externo: fuera de presupuesto y de alcance
  deploy-ready.
- Solo logs de aplicación: no son consultables por legajo ni verificables.

## Consequences

- Las correcciones se registran como eventos nuevos; nunca se edita ni borra un
  evento.
- El hash de cada evento cubre un JSON canónico (claves ordenadas) del evento
  anterior y del payload; cualquier cambio de payload, orden o borrado rompe la
  cadena.
- La cadena detecta alteraciones o borrados, pero no los impide frente a un
  atacante con control total del archivo SQLite; ese límite se documenta.
- Los eventos no guardan valores de campos personales (ADR 0005): guardan
  nombres de campo, hashes y estados.
