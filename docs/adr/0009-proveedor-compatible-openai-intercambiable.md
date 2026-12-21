# 0009 — Proveedor compatible con OpenAI intercambiable: OpenCode Go y ProveedorFalso

La **Clasificación** y la **Extracción** pasan por una interfaz de **Proveedor**
con dos adaptadores: OpenCode Go (API compatible OpenAI, base
`OPENCODE_GO_BASE_URL` por defecto `https://opencode.ai/inference/go/openai/v1`,
clave `OPENCODE_API_KEY` solo desde entorno o `.env.local`) y **ProveedorFalso**
(determinista, sin red). El pipeline, las reglas y las evaluaciones no conocen
el adaptador; se elige por configuración (`DOCAGENT_PROVEEDOR`).

## Considered Options

- Llamar al SDK del proveedor dentro de cada paso: acopla el pipeline y obliga
  a red en tests.
- Varios proveedores reales desde la v1: multiplica configuración y costo sin
  presupuesto para correrlos (ADR 0003 del hub: solo OpenCode Go).
- Parsear texto libre del modelo: incompatible con el contrato Pydantic (ADR
  0004).

## Consequences

- Las corridas reales son acotadas con un presupuesto máximo por corrida y por
  legajo; cada llamada registra modelo, versión de prompt, tokens de
  entrada/salida, costo estimado y latencia (sin contenido). El tope se evalúa
  antes de cada llamada con el costo real acumulado; como la v1 ejecuta las
  llamadas de una corrida en forma secuencial, una llamada en curso puede
  exceder el tope como máximo en su propio costo (reservas y concurrencia
  quedan para P6).
- Cambiar de modelo (por ejemplo, a `claude-haiku-5-5`, `gpt-5.6-luna` o
  `glm-5.4` para contraste) es configuración, no código.
- Si no hay `OPENCODE_API_KEY`, las pruebas de contrato usan un servidor HTTP
  falso local y la corrida real queda documentada como comando + "pendiente de
  clave OpenCode Go"; nunca se simulan números reales.
