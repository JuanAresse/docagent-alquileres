# 0005 — Solo datos sintéticos y redacción de PII en logs y auditoría

El repositorio, los tests, la demo y las evaluaciones usan exclusivamente
**datos sintéticos** marcados visiblemente como «MUESTRA SINTÉTICA — SIN
VALIDEZ»; no se cargan documentos reales. Los logs, errores, eventos de
**Auditoría** y registros de uso del **Proveedor** no contienen valores de
campos personales (solo nombres de campo, hashes, longitudes y estados), y la
clave del **Proveedor** se lee de entorno o `.env.local` y se redacta en
cualquier salida.

## Considered Options

- Anonimizar o enmascarar documentos reales: sigue siendo PII real en disco,
  logs y prompts, con obligaciones de protección de datos fuera de alcance.
- Loguear valores "solo en debug": los logs se copian, se adjuntan a issues y
  quedan en CI; el riesgo no compensa.

## Consequences

- La UI y el README advierten que la instancia es de demostración y no debe
  usarse con documentos de personas reales.
- El contenido de las páginas solo se envía al **Proveedor** configurado; en
  tests y evaluaciones deterministas no sale del entorno local.
- Los campos extraídos completos solo se ven en la UI de revisión y en las
  respuestas de la API; la **Auditoría** guarda referencias y hashes.
- Un piloto con datos reales es una decisión pendiente del owner con otro
  análisis de privacidad; no se hace con este diseño.
