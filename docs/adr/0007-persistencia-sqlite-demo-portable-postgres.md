# 0007 — SQLite para la demo, esquema portable a PostgreSQL y originales direccionados por contenido

La v1 usa SQLite en archivo (modo WAL) detrás de un módulo de repositorio, con
SQL portable para poder pasar a PostgreSQL cambiando `DOCAGENT_DB_URL`; los
archivos originales se guardan en disco direccionados por su hash SHA-256 y la
base solo guarda su referencia y **Procedencia**. Docker Compose usa SQLite con
un volumen persistido; PostgreSQL no se despliega en la v1.

## Considered Options

- PostgreSQL obligatorio en Compose: suma un servicio, credenciales y
  migraciones para una demo de un solo **Operador** sin aportar evidencia.
- Solo SQLite sin capa de repositorio: el cambio a PostgreSQL dejaría de ser
  configuración.
- Guardar los binarios como BLOB en la base: infla la base y complica backup y
  descarga de originales.

## Consequences

- Los tests usan SQLite temporal y un directorio temporal; no hay servicios
  externos en el camino por defecto.
- Los originales se pueden verificar recalculando su SHA-256 contra el hash
  registrado.
- La activación de PostgreSQL y del almacenamiento persistente queda
  documentada en el runbook como paso humano opcional (ADR 0005 del hub).
