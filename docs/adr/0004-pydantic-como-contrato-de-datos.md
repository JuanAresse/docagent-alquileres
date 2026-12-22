# 0004 — Pydantic es el contrato de datos

Los campos por tipo de documento, la salida del **Proveedor**, las reglas, las
respuestas de la API y los datos de la plantilla se definen como modelos
Pydantic v2 en un único lugar. La salida del **Proveedor** se valida contra
esos modelos con campos extra prohibidos; los valores canónicos usan tipos
estrictos: fechas `date`, montos `Decimal`, documentos como dígitos sin puntos
y moneda como código de tres letras.

## Considered Options

- Diccionarios y validación manual: el esquema queda repartido entre prompt,
  parseo y plantilla, y se desincroniza sin aviso.
- Aceptar JSON laxo y normalizar "lo que venga": convierte errores del modelo
  en datos silenciosamente incorrectos.

## Consequences

- Un cambio de esquema es un cambio versionado del contrato (y del prompt si
  corresponde), no un ajuste suelto.
- Si el **Proveedor** devuelve JSON inválido o con campos extra, la validación
  falla y el adaptador reintenta hasta 2 veces (3 intentos HTTP en total; tope
  fijo de `MAX_INTENTOS_JSON` en v1) antes de fallar el Paso. Nunca se completa
  un campo "a mano" por inferencia.
- Los resultados persistidos y el **Snapshot aprobado** se guardan como JSON
  canónico de estos modelos, con hash estable.
