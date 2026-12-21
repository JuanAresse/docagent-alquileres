# 0008 — Auditoría append-only con cadena de hashes por Legajo

Toda acción relevante del **Legajo** (recepción, pasos, llamadas al
**Proveedor** con modelo y versión de prompt, **Hallazgos**, **Resoluciones
humanas**, aprobación, **Generación**, **Rechazo**) se registra como evento de
**Auditoría** de solo inserción. Cada evento encadena el hash del evento
anterior del mismo legajo y cada inserción actualiza, en la misma transacción,
el ancla del Legajo (hash del último evento y cantidad de eventos); triggers de
la base rechazan `UPDATE` y `DELETE`, y una función de integridad recalcula la
cadena y la compara contra el ancla, de modo que detecta alteraciones, borrados
intermedios y borrado de los últimos eventos.

## Considered Options

- Tabla de log común (mutable): no prueba que nada se alteró.
- Servicio de auditoría externo: fuera de presupuesto y de alcance
  deploy-ready.
- Solo logs de aplicación: no son consultables por legajo ni verificables.

## Consequences

- Las correcciones se registran como eventos nuevos; nunca se edita ni borra un
  evento.
- El hash de cada evento cubre un JSON canónico (claves ordenadas) del evento
  anterior y del payload; cualquier cambio de payload u orden rompe la cadena y
  cualquier borrado (incluidos los últimos eventos) rompe la comparación con el
  ancla del Legajo.
- La cadena detecta alteraciones o borrados, pero no los impide frente a un
  atacante con control total del archivo SQLite que reescriba a la vez eventos y
  ancla (rollback consistente a un estado anterior): sin un ancla externa eso
  no se detecta; ese límite se documenta.
- Los eventos no guardan valores de campos personales (ADR 0005): guardan
  nombres de campo, hashes y estados.
