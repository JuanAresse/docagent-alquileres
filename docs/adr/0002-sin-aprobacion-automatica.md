# 0002 — Sin aprobación automática: la aprobación es siempre humana

Ningún **Legajo** pasa a `aprobado` sin una acción explícita de un **Operador**
identificado. Un legajo procesado sin **Excepciones** abiertas queda en
`listo_para_aprobacion` —lo que se reporta como **Tasa straight-through**— y no
en `aprobado`; las discrepancias y la **Confianza** baja se muestran con su
**Evidencia** en la **Bandeja de excepciones** y bloquean la aprobación hasta
resolverse.

## Considered Options

- Auto-aprobar legajos sin excepciones: mejora la tasa de automatización
  aparente, pero un falso negativo de la **Verificación** llegaría al contrato
  sin que nadie lo mire; el research pide explícitamente que no haya
  aprobación automática.
- Aprobar por umbral de confianza: la **Confianza** es derivada y no está
  calibrada como probabilidad; un umbral sería una falsa garantía.

## Consequences

- La **Tasa straight-through** mide cuántos legajos llegan sin excepciones, no
  cuántos se aprueban solos.
- Toda transición a `aprobado` registra **Operador**, fecha/hora y hash del
  **Snapshot aprobado** en la **Auditoría**.
- Ningún test ni camino de código puede producir `aprobado` sin invocar la
  acción humana de aprobación.
- El humano puede aceptar con justificación (waiver) reglas de política
  (`R02`–`R09`) y de clasificación (`C01`–`C03`), pero no las que garantizan
  que el contrato tenga todos sus datos: `R01` (paquete completo) solo admite
  rechazo, y `R10`/`R11` (confianza baja o campo faltante) solo se resuelven
  fijando el valor canónico. Así ningún waiver deja un **Snapshot aprobado**
  sin los datos que la plantilla necesita.
