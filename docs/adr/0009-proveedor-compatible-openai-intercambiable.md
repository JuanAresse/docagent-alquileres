# 0009 — Proveedor compatible con OpenAI intercambiable: OpenCode Go y ProveedorFalso

La **Clasificación** y la **Extracción** pasan por una interfaz de **Proveedor**
con dos adaptadores: OpenCode Go (API compatible OpenAI, base
`OPENCODE_GO_BASE_URL` por defecto `https://opencode.ai/inference/go/openai/v1`,
clave `OPENCODE_API_KEY` solo desde entorno o `.env.local`, header estable
`x-opencode-session` tomado de `OPENCODE_SESSION_ID` o generado como
`docagent-<uuid4hex>` por instancia) y **ProveedorFalso** (determinista, sin
red). El pipeline, las reglas y las evaluaciones no conocen el adaptador; se
elige por configuración (`DOCAGENT_PROVEEDOR`).

## Considered Options

- Llamar al SDK del proveedor dentro de cada paso: acopla el pipeline y obliga
  a red en tests.
- Varios proveedores reales desde la v1: multiplica configuración y costo sin
  presupuesto para correrlos (ADR 0003 del hub: solo OpenCode Go).
- Parsear texto libre del modelo: incompatible con el contrato Pydantic (ADR
  0004).

## Consequences

- La respuesta se valida con `PropuestaClasificacion` / `PropuestaExtraccion`
  (ADR 0004); si el contenido no es JSON válido o no valida, se reintenta hasta
  2 veces (3 intentos HTTP) dentro de la misma llamada lógica. Tokens, costo y
  latencia de todos los intentos se agregan en un único `UsoProveedor`; un
  error HTTP transitorio (timeout, conexión, 429, 5xx) no se reintenta
  automáticamente en v1 y queda tipado con `transitorio=true`.
- Cada llamada real registra proveedor, modelo, versión de prompt, temperatura,
  intentos, tokens de entrada/salida, costo (desde `usage.opencode.list_cost` si
  está presente o desde la tabla configurable; si no hay precio se registra 0
  con advertencia) y latencia, sin contenido del documento ni clave. El resumen
  `usage.opencode` por modelo y su cotejo con `UsoProveedor` se reportan en la
  evaluación real.
- Las corridas reales son acotadas con un presupuesto máximo por corrida y por
  legajo; el tope se evalúa antes de cada llamada con el costo real acumulado.
  Como la v1 ejecuta las llamadas de una corrida en forma secuencial, una
  llamada en curso puede exceder el tope como máximo en su propio costo
  (reservas atómicas y concurrencia quedan para P6, ADR 0015).
- **Alcance del acumulador de corrida (modo servidor):** `costo_corrida_usd`
  vive en la instancia de `ProveedorOpenCodeGo` compartida por `Servicios` en
  el proceso de la app; el tope de corrida es, por lo tanto, un tope por
  proceso desde su arranque (no persiste entre reinicios ni entre workers). El
  arnés de Evaluación crea una app y un Proveedor nuevos por corrida, así que
  allí el tope acota exactamente esa corrida. P6 persistirá reservas y
  contabilidad entre procesos (ADR 0015); la v1 no cambia el dominio.
- **Caché de Clasificación y Extracción:** cada llamada lógica se persiste por
  Documento en una transacción junto con su caché y su fila de `uso_proveedor`
  antes de seguir con el siguiente Documento; el presupuesto por legajo suma
  ese uso persistido y un fallo a mitad del Paso no pierde lo pagado ni repite
  llamadas al reintentar. El mismo Documento (mismo SHA-256) en otro Legajo
  reutiliza la caché sin nueva llamada ni costo (ADR 0006).
- **Envío de documentos en v1 (recorte documentado respecto de la spec):** la
  spec preveía enviar páginas como imágenes o PDF según soporte del modelo y
  texto OCR auxiliar para modelos solo-texto. La v1 rasteriza los PDF a PNG
  con `pdftoppm` y envía siempre imágenes a modelos multimodales; el catálogo
  Go configurado no incluye modelos solo-texto. El envío nativo de PDF y el
  texto OCR auxiliar quedan fuera de alcance hasta que haga falta, sin cambiar
  la interfaz `Proveedor` (que recibe `DocumentoEntrada` con bytes originales y
  metadatos).
- **Validación de `OPENCODE_GO_BASE_URL`:** debe ser `https://` para cualquier
  host remoto; sólo se admite `http://` en hosts loopback (`localhost`,
  `127.0.0.1`, `::1`) para tests locales. Así la clave nunca se envía en claro
  a un host remoto. Se rechaza la URL de la Console paga
  (`/inference/openai/v1`).
- Cambiar de modelo (por ejemplo, a `claude-haiku-5-5`, `gpt-5.6-luna`,
  `glm-5.4` o `kimi-k3`) es configuración, no código; para los modelos de
  razonamiento se agrega `reasoning_effort="low"`.
- Si no hay `OPENCODE_API_KEY`, el CLI falla con `proveedor_sin_clave` (código
  2) sin hacer llamadas; si no hay una corrida real versionada, el reporte deja
  la sección «pendiente de clave OpenCode Go» con el comando. Las pruebas de
  contrato usan un servidor HTTP falso local y nunca se simulan números reales
  como medidos.
