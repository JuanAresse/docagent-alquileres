# 03: Pipeline con estado por Paso, ProveedorFalso y Clasificación con Calidad

**What to build:** `POST /api/legajos/{id}/procesar` ejecuta el pipeline de forma idempotente y reanudable: cada **Paso** (Recepción ya completada en la carga, Clasificación, Extracción, Verificación) persiste su estado, versión, hash de entradas, intento, error y resultado. La **Clasificación** usa un **Proveedor** intercambiable —en este ticket, **ProveedorFalso** con fixtures deterministas— y asigna a cada **Documento** su **Tipo de documento** (`dni`, `recibo_sueldo`, `contrato_alquiler`, `otro`), su **Calidad** (legible, rotado, borroso, ilegible) y la confianza de la clasificación, y lo muestra en el detalle del Legajo. Extracción y Verificación quedan registradas como `pendiente` (las completan los tickets 04 y 05), por lo que el Legajo permanece en `en_procesamiento` al terminar este ticket. Contexto: `.scratch/docagent/spec.md`, ADR 0006, ADR 0009.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Modelo y persistencia de **Paso** por legajo (`recepcion`, `clasificacion`, `extraccion`, `verificacion`) con estado (`pendiente`, `en_curso`, `completado`, `fallido`), versión del paso, hash de entradas, intento, fechas, error y referencia al resultado; clave de idempotencia (legajo, paso, hash de entradas, versión del paso). Al primer `procesar`, el runner registra el Paso `recepcion` como `completado` a partir de los datos ya persistidos en la carga y crea los Pasos restantes como `pendiente`.
- [ ] Interfaz de **Proveedor** con `clasificar(documento)` y `extraer(documento, tipo)` (esta última se implementa en el ticket 04), seleccionable por configuración `DOCAGENT_PROVEEDOR` (por defecto `falso`); **ProveedorFalso** responde desde fixtures deterministas por hash de documento e incluye un contador de llamadas para tests.
- [ ] `POST /api/legajos/{id}/procesar` permitido en `ingresado`, `en_procesamiento` (reanuda) y `error_procesamiento` (reintenta); 409 en cualquier otro estado sin modificar nada. Al iniciar pasa a `en_procesamiento`.
- [ ] Paso Clasificación: por cada Documento llama al Proveedor y persiste tipo, calidad y confianza de clasificación; registra evento de auditoría con proveedor, modelo, versión de prompt, tipo, calidad y confianza, y registra uso del Proveedor (tokens, costo estimado, latencia; el ProveedorFalso informa costo 0).
- [ ] Idempotencia: volver a llamar `procesar` no vuelve a invocar al Proveedor para Pasos `completado` ni duplica resultados (test con contador de llamadas).
- [ ] Reanudación: con el ProveedorFalso configurado para fallar en un documento, el Paso queda `fallido`, el Legajo en `error_procesamiento` con error legible; al reintentar con el Proveedor sano se retoma desde el Paso fallido sin repetir los completados y el intento se incrementa.
- [ ] `GET /api/legajos/{id}` muestra los documentos con su clasificación y calidad, la lista de Pasos con estado e intento, y el uso acumulado del Proveedor.
- [ ] Tests en la costura API con SQLite y directorio temporales: clasificación de los cuatro tipos y cuatro calidades, estados y 409, idempotencia, fallo y reanudación, eventos de auditoría.
