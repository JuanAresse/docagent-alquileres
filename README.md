# DocAgent — ingreso documental agéntico para alquileres

Pipeline con estado que convierte una carpeta de documentos de un postulante
(DNI, recibo de sueldo y contrato de alquiler) en un **legajo verificado** y un
**contrato listo para revisión**, con extracción estructurada y evidencia,
verificación cruzada LLM + OCR, verificaciones determinísticas, bandeja de
excepciones con revisión humana y auditoría append-only.

> **Estado: Fase A (especificación).** Este repositorio contiene por ahora el
> setup de agente, el glosario, los ADRs, la especificación
> (`.scratch/docagent/spec.md`) y los tickets
> (`.scratch/docagent/issues/`). La implementación se hace en Fase B.
> Licencia MIT.

## Documentación

- Especificación: [`.scratch/docagent/spec.md`](.scratch/docagent/spec.md)
- Tickets: [`.scratch/docagent/issues/`](.scratch/docagent/issues/)
- Glosario: [`GLOSSARY.md`](GLOSSARY.md)
- Decisiones (ADRs): [`docs/adr/`](docs/adr/)
- Convenciones para agentes: [`AGENTS.md`](AGENTS.md)

## Datos

Todo el desarrollo, los tests, la demo y las evaluaciones usan **datos
sintéticos**. El repositorio no contiene PII real y la demo no debe usarse con
documentos de personas reales.
