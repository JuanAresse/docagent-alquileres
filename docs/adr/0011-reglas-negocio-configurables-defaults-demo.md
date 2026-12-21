# 0011 — Las Reglas de verificación son configurables; los valores por defecto son de demo

Los parámetros de las **Reglas de verificación** viven en configuración
versionada, no en el código: factor de ingreso mínimo (3×), antigüedad máxima
del recibo (60 días), tolerancia entre ingreso declarado y recibo (±5 %),
tamaño máximo de archivo (20 MB), tipos de archivo admitidos (PDF, PNG, JPG) y
presupuestos máximos de corrida. Los valores por defecto son decisiones de
demostración, no asesoramiento legal ni reglas de negocio de un cliente real.

## Considered Options

- Hardcodear las reglas: cada cliente necesitaría tocar código y las
  evaluaciones no podrían distinguir cambios de regla de cambios de modelo.
- No fijar defaults: la demo y el **Dataset sintético** no serían reproducibles
  sin configuración externa.

## Consequences

- Cada corrida de **Evaluación** fija y reporta la versión de reglas y la
  configuración; comparar corridas exige la misma versión o declarar el cambio.
- Cambiar un parámetro no cambia el código; los valores para un cliente real
  son una decisión pendiente del owner.
- La versión `reglas@1` y sus ids (`R01`–`R11`, `C01`–`C03`) son el contrato con
  el **Ground truth** y el arnés de evaluación.
