# 0001 — Alcance v1: un paquete documental y cuatro tipos de documento

La v1 de DocAgent procesa un único **paquete documental**: DNI, recibo de
sueldo y contrato de alquiler. La **Clasificación** distingue cuatro tipos —
DNI, recibo de sueldo, contrato de alquiler y `otro`— y solo extrae campos de
los tres primeros. Garantías, certificados de trabajo y cualquier otro
documento quedan fuera hasta que la v1 tenga evaluaciones estables.

## Considered Options

- Aceptar cualquier documento inmobiliario: multiplica plantillas, campos y
  reglas antes de tener métricas.
- Solo tres tipos, sin la clase `otro`: obliga a clasificar a la fuerza
  documentos ajenos y esconde el caso real de carpetas con archivos de más.

## Consequences

- Un documento `otro` no se extrae y genera una **Excepción** para que el
  **Operador** decida (aceptar con justificación o rechazar); el **Legajo** no se
  aprueba hasta resolverla.
- El **Paquete documental** debe estar completo (al menos un documento legible
  de cada uno de los tres tipos) para poder aprobar.
- Ampliar el paquete exige un ADR nuevo y una nueva versión del **Dataset
  sintético**.
