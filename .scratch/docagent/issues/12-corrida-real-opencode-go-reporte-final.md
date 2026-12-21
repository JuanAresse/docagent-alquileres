# 12: Corrida real con OpenCode Go y reporte final de Evaluación

**What to build:** Se ejecuta `make eval-real` (equivalente a `docagent eval --proveedor opencode-go --split eval`) sobre el split `eval` congelado con el adaptador real de OpenCode Go y presupuesto acotado, y se actualiza `docs/evaluacion-docagent.md` con los resultados reales medidos: exactitud por campo, clasificación, precisión y recall de inconsistencias, straight-through y revisión, exactitud del documento generado, costo y latencia reales, análisis de fallas y límites. Si no hay `OPENCODE_API_KEY` disponible, la corrida no se ejecuta y la sección queda explícitamente «pendiente de clave OpenCode Go» con el comando exacto, sin números simulados. Contexto: `.scratch/docagent/spec.md`, ADR 0005 (hub: presupuesto y deploy-ready) y ADR 0009.

**Blocked by:** 10, 11

**Status:** ready-for-agent

- [ ] Antes de la corrida se registra el hash del manifiesto del split `eval` congelado; el reporte lo incluye. Si después de ver resultados se cambian prompts, reglas o configuración, se documenta el cambio y se reportan ambas corridas (no se sobrescribe la primera).
- [ ] `make eval-real` ejecuta el arnés con el proveedor OpenCode Go (modelo por defecto `deepseek-v4.1-flash`, configurable), con presupuesto máximo por corrida y por legajo, y guarda los resultados crudos JSON de la corrida real versionados junto al reporte.
- [ ] Con clave disponible: `docs/evaluacion-docagent.md` muestra la corrida real con todas las métricas de la spec, IC 95 % Wilson, N = 30, condiciones (fecha, commit, modelo(s), versiones de prompts y reglas, hash del dataset, semilla del simulador si aplica solo a la determinista), costo total y por legajo, latencia p50/p95, tasa de error y límites (N chico, datos sintéticos, no es producción, qué no prueba). Los números salen de los JSON crudos (test que verifica que las tablas se generan desde los JSON).
- [ ] Sin clave disponible: la sección «Corrida real» queda marcada «pendiente de clave OpenCode Go» con el comando reproducible, sin ningún número real ni simulado copiado como real; el estado se registra en el informe de Fase B. Este criterio se cumple igual (artefacto + comando + marca de pendiente).
- [ ] La corrida real no excede el presupuesto configurado; el consumo queda registrado; ningún secreto aparece en JSON, reporte, logs ni commits.
- [ ] La corrida determinista con ProveedorFalso se conserva en el reporte con su propia sección y condiciones, claramente separada de la real.
