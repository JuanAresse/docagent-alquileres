# 0007 — SQLite para la demo, esquema portable a PostgreSQL y originales direccionados por contenido

La v1 usa SQLite en archivo (modo WAL) detrás de un módulo de repositorio, con
SQL portable para poder sumar PostgreSQL más adelante; los archivos originales
se guardan en disco direccionados por su hash SHA-256 y la base solo guarda su
referencia y **Procedencia**. Docker Compose usa SQLite con un volumen
persistido; PostgreSQL no se implementa ni se despliega en la v1.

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
- En v1 `DOCAGENT_DB_URL` solo acepta `sqlite:///<archivo>` (no `:memory:`) y
  SQLite aplica triggers propios; el backend PostgreSQL, sus triggers y las
  migraciones portadas se implementan en P6 (ADR 0012), no cambiando solo la
  URL en esta fase.
- La activación de PostgreSQL y del almacenamiento persistente queda
  documentada en el runbook como paso humano posterior (ADR 0005 del hub y
  `docs/despliegue.md`); nada se contrata ni activa en Fase B.
