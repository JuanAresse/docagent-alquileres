# 10: Proveedor real OpenCode Go: prompts versionados, salida estructurada, costo/latencia y presupuesto

**What to build:** El adaptador real de **Proveedor** para OpenCode Go (API compatible OpenAI, base `OPENCODE_GO_BASE_URL` por defecto `https://opencode.ai/inference/go/openai/v1`, clave `OPENCODE_API_KEY` desde entorno o `.env.local`) implementa la misma interfaz que **ProveedorFalso** para clasificar y extraer: envía las páginas del documento como imágenes o PDF según el modelo configurado (por defecto `deepseek-v4.1-flash`; alternativas `claude-haiku-5-5`, `gpt-5.6-luna`, `glm-5.4`), valida la respuesta JSON con los modelos Pydantic existentes, registra uso (tokens, costo estimado, latencia) por llamada y corta por presupuesto. La clave nunca se imprime ni se persiste. Contexto: `.scratch/docagent/spec.md`, ADR 0005, ADR 0009 y `../docs/opencode-go.md` del hub.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] Adaptador OpenCode Go seleccionable con `DOCAGENT_PROVEEDOR=opencode-go` sin cambios en pipeline, reglas ni Verificador; modelos de clasificación y extracción configurables por entorno; rasterizado de páginas PDF a imagen con las herramientas ya presentes en la imagen Docker (poppler).
- [ ] Prompts versionados (`clasificacion@1`, `extraccion@1`) que incluyen el esquema Pydantic del tipo de documento y piden JSON estricto; temperatura 0 configurada y registrada; la respuesta se valida con campos extra prohibidos y, si es inválida, se reintenta hasta 2 veces antes de fallar el Paso con error legible.
- [ ] Cada llamada registra en `UsoProveedor`: proveedor, modelo, versión de prompt, tokens de entrada y salida, costo estimado con tabla de precios configurable (por defecto `deepseek-v4.1-flash`: USD 0,15/M de entrada y USD 0,60/M de salida, según la guía del hub), latencia, legajo, paso y `trace_id` reservado; nunca registra el contenido del documento ni la clave.
- [ ] Presupuesto máximo por legajo y por corrida (`DOCAGENT_PRESUPUESTO_USD_LEGAJO`, `DOCAGENT_PRESUPUESTO_USD_CORRIDA`): antes de cada llamada se comprueba el acumulado; si se excede, la llamada no se hace y el Paso falla con el código `presupuesto_excedido` (Legajo en `error_procesamiento`, reintentable).
- [ ] Errores del proveedor (timeout, 429, 5xx, JSON inválido tras reintentos) se mapean a errores de Paso con códigos estables y no dejan datos parciales del Paso; el Legajo queda en `error_procesamiento` y al reintentar se retoma desde el Paso fallido.
- [ ] Redacción de la clave: test que recorre logs, errores, eventos de auditoría y `UsoProveedor` y comprueba que la clave no aparece; la configuración redacta el valor en su representación.
- [ ] Tests con un servidor HTTP falso local (sin red externa): clasificación y extracción exitosas con evidencia, JSON inválido → reintento → éxito, JSON inválido persistente → fallo, timeout, 429/500, corte por presupuesto, redacción de clave.
- [ ] Prueba de humo real marcada `real` (se saltea si no hay `OPENCODE_API_KEY`) y comando documentado (`make eval-real` / `docagent eval --proveedor opencode-go`); si no hay clave, estado explícito «pendiente de clave OpenCode Go». Sin claves pagas nuevas.
