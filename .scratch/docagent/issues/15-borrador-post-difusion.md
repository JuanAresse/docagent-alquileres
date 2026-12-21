# 15: Borrador del post/write-up y resumen para difusión (publicación pendiente de OK del owner)

**What to build:** Un borrador de write-up en español (800–1.500 palabras) que cuente el problema y las decisiones del proyecto —de OCR + formularios a un pipeline agéntico con verificación determinística y revisión humana— con los números reales del reporte de evaluación (o su estado pendiente), un hallazgo incómodo o límite y qué se haría distinto, más un resumen en inglés para difusión. Se apoya en la experiencia de dominio de Padilla/Nillo sin revelar datos de clientes. El borrador queda en el repo; publicarlo o anunciarlo requiere OK del owner (ADR 0004 del hub) y no se hace en este ticket. Contexto: `.scratch/docagent/spec.md`, `../research/portafolio-ai-engineer.md` (Ficha 3 — artefactos; sección 6.5) y `docs/evaluacion-docagent.md`.

**Blocked by:** 14

**Status:** ready-for-agent

- [ ] Borrador en español (800–1.500 palabras) con: problema y para quién; qué se delegó al modelo y qué no (cruce OCR, reglas determinísticas, sin aprobación automática); cómo se mide (dataset sintético, N, intervalos de confianza y condiciones reales del reporte); una decisión difícil o hallazgo incómodo (por ejemplo, por qué la confianza no es la del modelo o por qué un legajo sin excepciones no se aprueba solo); límites y qué haría distinto; sin datos de clientes ni PII.
- [ ] Resumen en inglés (150–200 palabras) para difusión, en el mismo documento o en un archivo hermano enlazado.
- [ ] Todos los números del post coinciden con `docs/evaluacion-docagent.md`; si la corrida real está pendiente de clave OpenCode Go, el post no presenta números simulados como si fueran medidos con un modelo real.
- [ ] Estado de publicación explícito («borrador; publicar requiere OK del owner»), con 2–3 títulos alternativos y canales propuestos (por ejemplo, LinkedIn y Dev.to); ningún envío, anuncio ni publicación se ejecuta en este ticket.
- [ ] Enlaces internos al README, al reporte de evaluación y a los ADRs relevantes; revisión de consistencia con el glosario (sin sinónimos que el glosario evita).
