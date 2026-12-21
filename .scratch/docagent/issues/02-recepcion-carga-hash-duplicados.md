# 02: Recepción de legajo: carga de archivos/ZIP, hash, procedencia y duplicados

**What to build:** Un Operador carga desde la página inicial o por API un conjunto de archivos o un ZIP y el sistema crea un **Legajo** en estado `ingresado`: valida formatos y tamaño, guarda los originales una sola vez por hash SHA-256, registra la **Procedencia** de cada **Documento**, colapsa **Duplicados** dentro del mismo legajo e informa los archivos ignorados de un ZIP. La **Recepción** deja eventos en la **Auditoría**; el Paso `recepcion` se registra como completado al primer `procesar` (ticket 03). Contexto: `.scratch/docagent/spec.md`, ADR 0001, ADR 0005, ADR 0007.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] `POST /api/legajos` acepta multipart con archivos sueltos o un ZIP y un campo opcional `fecha_referencia` (fecha ISO; por defecto la fecha de recepción). Responde 201 con `id`, `estado: "ingresado"`, `fecha_referencia`, documentos (`id`, nombre original, tamaño, sha256, tipo de archivo, páginas), `duplicados` e `ignorados`.
- [ ] Validación por contenido (magic bytes) además de extensión: PDF, PNG y JPG hasta el tamaño máximo configurable (20 MB por defecto). En subida directa, archivo no admitido, vacío o demasiado grande → 422 con detalle por archivo y sin crear legajo. En ZIP, los archivos no admitidos se ignoran y se listan en `ignorados`; entradas con rutas inseguras (zip-slip) también se ignoran.
- [ ] Almacén de originales direccionado por contenido: el binario se guarda una sola vez por hash SHA-256; subir dos veces el mismo archivo en el mismo envío registra un solo Documento y el resto como `duplicados`, sin duplicar el binario.
- [ ] Procedencia persistida por Documento: nombre original, tamaño, sha256, fecha/hora de recepción y Operador configurado. `fecha_referencia` persistida en el Legajo.
- [ ] Eventos de auditoría de legajo recibido, documento registrado y duplicado descartado (sin valores de campos personales).
- [ ] Página `/` con formulario de carga (archivos múltiples o ZIP) que crea el legajo y muestra su id y estado, o los errores de validación; aviso visible de «solo datos sintéticos».
- [ ] Tests en la costura API: archivos sueltos válidos, ZIP válido, ZIP con ignorados y zip-slip, duplicados dentro del mismo envío, formato no admitido, contenido inválido con extensión válida, tamaño excedido, `fecha_referencia` explícita, original guardado una sola vez y eventos de auditoría presentes.
