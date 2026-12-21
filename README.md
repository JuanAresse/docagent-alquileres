# DocAgent — ingreso documental agéntico para alquileres

Pipeline con estado que convierte una carpeta de documentos de un postulante
(DNI, recibo de sueldo y contrato de alquiler) en un **Legajo** verificado y un
**Contrato generado** listo para revisión humana: extracción estructurada con
evidencia, verificación determinística, bandeja de excepciones y auditoría
append-only con cadena de hashes.

> **Estado: Fase B — tickets 01 (esqueleto ejecutable), 02 (Recepción de legajos),
> 03 (pipeline, ProveedorFalso y Clasificación) y 09 (dataset sintético)
> implementados.**
> El repositorio ya trae el paquete instalable, la app FastAPI con
> `/api/health`, `/api/ready`, `POST /api/legajos`, `GET /api/legajos/{id}` y
> `POST /api/legajos/{id}/procesar`, la base SQLite con migraciones, el módulo
> de Auditoría, el almacén de originales direccionado por contenido, la página
> inicial de carga, el runner de Pasos idempotente con **ProveedorFalso** y
> Clasificación, Docker Compose, Makefile y CI, además del generador abierto y
> el dataset versionado `sintetico-v1` con 50 Legajos sintéticos, Ground truth
> y manifiesto. Los tickets 04–08 y 10–22 (extracción, verificación, HITL,
> snapshot, generación de contrato, evaluación, seed, runbook y extensión
> long-running P6) están pendientes; ver
> [`.scratch/docagent/issues/`](.scratch/docagent/issues/).
>
> **Solo datos sintéticos.** La demo es de un único Operador sin autenticación
> real y no debe usarse con documentos de personas reales (ADR 0005). Licencia
> MIT.

## Qué incluye el repositorio

- Paquete Python instalable `docagent` (layout `src/`, Python ≥ 3.12) con
  FastAPI, Pydantic v2, `pydantic-settings`, Jinja2, httpx y
  `python-multipart`; dependencias de desarrollo: pytest, ruff y mypy.
- Configuración validada al arrancar con los valores por defecto de la spec y
  ejemplo versionado [`.env.example`](.env.example). `OPENCODE_API_KEY` es un
  secreto opcional: nunca aparece en `repr`, serializaciones, logs ni errores.
- Base SQLite en modo WAL con migraciones SQL versionadas, tabla de control
  `migraciones`, checksum por archivo y transacciones componibles. El arranque
  de la app migra la base (o se ejecuta `docagent migrate`).
- Módulo de **Auditoría** append-only por legajo (ADR 0008): encadena hashes
  SHA-256 sobre JSON canónico, actualiza el ancla del legajo en la misma
  transacción y verifica integridad detectando alteraciones y borrados; triggers
  SQLite rechazan `UPDATE` y `DELETE`.
- App FastAPI con factory e inyección de dependencias (settings, base, reloj y
  auditoría), endpoints `GET /api/health` y `GET /api/ready`, errores de dominio
  con códigos estables y logging JSON con redacción de secretos.
- **Recepción (ticket 02):** `POST /api/legajos` y la UI Jinja2 (`GET /`,
  `POST /ui/legajos`) reciben archivos sueltos (PDF, PNG o JPG) o un único ZIP,
  validan extensión + magic bytes + tamaño (PDF con pypdf para contar páginas),
  guardan cada original una sola vez en `DOCAGENT_DATA_DIR/objetos/<sha256>`
  (escritura atómica), persisten Legajo, Documentos y Procedencia en SQLite,
  colapsan Duplicados del mismo envío y registran Auditoría en la misma
  transacción. Migración `0002_legajos_documentos.sql`.
- **Pipeline y Clasificación (ticket 03):** migración
  `0003_pasos_clasificacion_uso.sql` (`pasos`, `clasificaciones_documento`,
  `uso_proveedor`); interfaz `Proveedor` (`clasificar`/`extraer`) con
  `ProveedorFalso` determinista por fixtures; `POST /api/legajos/{id}/procesar`
  ejecuta o reanuda Pasos de forma idempotente y reanudable (Clasificación con
  tipo, calidad, confianza, uso y Auditoría); `GET /api/legajos/{id}` devuelve
  Documentos clasificados, Pasos y uso acumulado del Proveedor. Extracción y
  Verificación quedan `pendiente` (tickets 04 y 05).
- `Dockerfile` (usuario no root, healthcheck) + `docker-compose.yml` con volumen
  para `var/`, `Makefile` y workflow de GitHub Actions con ruff, mypy y pytest.
- CLI `docagent`: `serve`, `migrate` y `dataset generar` (`docagent --version`
  también).
- **Dataset sintético `sintetico-v1`** (ticket 09): generador determinista
  abierto en `src/docagent/dataset/`, 50 Legajos ficticios (`dev` 20 = 14
  limpios + 6 con inconsistencias; `eval` 30 = 10 limpios + 20 con
  inconsistencias), documentos PDF/PNG/JPG con la leyenda «MUESTRA SINTÉTICA —
  SIN VALIDEZ», Ground truth por legajo con campos canónicos, evidencias
  (página + fragmento) e inconsistencias inyectadas, y manifiesto con conteos,
  semillas, SHA-256 por archivo y `hash_manifiesto` canónico. El dataset está
  versionado en [`data/sintetico/v1/`](data/sintetico/v1/) con su
  [README](data/sintetico/v1/README.md).

## Requisitos

- **Docker** con Docker Compose v2 (camino recomendado para levantar la app).
- **Python ≥ 3.12** y `pip` para desarrollo local y tests. El CI corre en
  Python 3.12; el desarrollo local se probó con Python 3.13.
- `make` es opcional: el Makefile solo envuelve los comandos que se muestran
  abajo. En Windows sin `make`, usar los equivalentes de PowerShell.

No se necesita `tesseract` ni LibreOffice en el host: el OCR y la conversión
DOCX→PDF se incorporan a la imagen Docker en los tickets de Extracción y
Generación (por ahora la imagen es `python:3.12-slim` + el paquete).

## Inicio rápido con Docker Compose

```bash
docker compose up --build -d
docker compose ps
curl -s http://localhost:8000/api/health
curl -s http://localhost:8000/api/ready
docker compose logs -f app
docker compose down
```

En PowerShell:

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/api/health
Invoke-RestMethod http://localhost:8000/api/ready
docker compose logs -f app
docker compose down
```

- El servicio `app` expone el puerto **8000** y su healthcheck consulta
  `GET /api/ready` con `python -m docagent.healthcheck`.
- La base SQLite y el directorio de datos viven en `/app/var` sobre el volumen
  nombrado `docagent_var` (el proyecto Compose se llama `docagent`), de modo que
  sobreviven a `docker compose down`. `docker compose down -v` borra el volumen.
- El compose no define claves: usa `DOCAGENT_PROVEEDOR=falso` (determinista, sin
  red). Para el Proveedor real se suman las variables `OPENCODE_*` cuando exista
  soporte (tickets 10 y 12); el diseño no activa credenciales por sí solo.

## Desarrollo local (sin Docker)

Con `make` (Linux/macOS/WSL):

```bash
make install   # crea .venv e instala el paquete en modo editable con [dev]
make test      # pytest
make lint      # ruff check . && mypy
make migrate   # docagent migrate
make dataset   # regenera data/sintetico/v1 (sintetico-v1)
make up        # docker compose up --build -d
make down      # docker compose down
```

En Windows PowerShell sin `make`:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\mypy
.\.venv\Scripts\python -m docagent migrate
.\.venv\Scripts\python -m docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
.\.venv\Scripts\python -m docagent serve --port 8000
```

En Linux/macOS los ejecutables del entorno quedan en `.venv/bin/` en lugar de
`.venv\Scripts\`. El entry point instalado es `docagent` (`docagent serve`,
`docagent migrate`, `docagent dataset generar`, `docagent --version`);
`python -m docagent` es equivalente.

## Dataset sintético (`sintetico-v1`)

Dataset abierto, reproducible y **100 % sintético** para desarrollo, demo y
evaluación (cero PII real; nombres, DNI, CUIL, domicilios y empleadores son
inventados). Vive versionado en [`data/sintetico/v1/`](data/sintetico/v1/) y su
detalle completo (composición, esquema, canonicalización y límites) está en
[`data/sintetico/v1/README.md`](data/sintetico/v1/README.md).

Regenerar desde las semillas fijas (sin red; mismos bytes y mismo
`hash_manifiesto`):

```bash
docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
# o: make dataset
```

En PowerShell:

```powershell
.\.venv\Scripts\python -m docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
```

- **Composición:** 50 legajos → `dev` 20 (14 limpios + 6 con inconsistencias) y
  `eval` 30 (10 limpios + 20 con inconsistencias). En `eval` cada uno de los 11
  tipos inyectables produce al menos 5 pares (legajo, regla) y al menos 1 en
  `dev`: `R01_documento_faltante`, `R02_cuil_invalido`,
  `R03_cuil_dni_incoherente`, `R04_nombre_incoherente`,
  `R05_ingreso_declarado_inflado`, `R06_ingreso_insuficiente`,
  `R07_fechas_contrato_incoherentes`, `R08_dni_vencido`,
  `R09_recibo_antiguo`, `C02_calidad_no_legible` (≥ 15 documentos no legibles
  en `eval`) y `C03_documento_otro` (≥ 5 legajos con documento extra).
- **Documentos por legajo:** DNI frente y dorso en PNG/JPG, recibo de sueldo y
  contrato de alquiler en PDF (algunos PDF escaneados sin capa de texto), y
  documento extra `otro_1` (certificado de trabajo, garantía o comprobante)
  cuando corresponde. Tres plantillas visuales por tipo de documento, fechas y
  montos en tres formatos visibles, nombres con acentos y mayúsculas variables,
  y leyenda «MUESTRA SINTÉTICA — SIN VALIDEZ» en cada página y en metadata.
- **Ground truth por legajo** (`<split>/<legajo_id>/ground_truth.json`):
  `legajo_id`, `split`, `fecha_referencia`, `documentos` (`doc_id`, `archivo`,
  `tipo`, `calidad`, `paginas`, `sha256`), `campos` canónicos (`{doc_id: {campo:
  valor}}`; fechas `YYYY-MM-DD`, montos string decimal con 2 decimales, `moneda`
  `ARS`), `evidencias` (`{doc_id: {campo: {archivo, pagina, fragmento}}}`) e
  `inconsistencias_inyectadas` (`{regla_id, descripcion, doc_id?, campo?}`).
- **Manifiesto** (`manifiesto.json`): `version`, `generado_por`,
  `fecha_generacion` (fuera del hash), `semillas` (`base`, `dev`, `eval`),
  `conteos` calculados por split/regla/calidad/plantilla/formato, `archivos`
  (`[{ruta, sha256, bytes}]`) y `hash_manifiesto`, SHA-256 del JSON canónico
  del manifiesto sin `fecha_generacion` ni `hash_manifiesto`.
- **Fixture rápido:** `data/sintetico/v1/dev/dev-001` y `dev-002` son dos
  legajos limpios completos, con todos los campos opcionales y PDFs con capa de
  texto, para tests de tickets posteriores sin regenerar los 50 legajos. Los
  tests de determinismo generan subconjuntos con
  `docagent.dataset.generar(..., composicion=Composicion(legajos_dev=N,
  legajos_eval=0))`; el CLI también acepta `--legajos-dev`, `--legajos-eval` y
  `--semilla`.
- **Tamaño:** el dataset versionado pesa ~3,4 MB (253 archivos); el límite
  objetivo de los tests es ≤ 25 MB. Dependencias: `reportlab` y `Pillow`
  (generador de documentos), `pypdf` (validación de PDFs en Recepción y
  lectura en tests).

## API actual

| Método y ruta | Éxito | Fallo |
|---|---|---|
| `GET /api/health` | `200 {"estado": "ok", "servicio": "docagent"}`; no consulta la base | — |
| `GET /api/ready` | `200 {"estado": "ok", "base": "ok"}` si la base responde y está migrada | `503 {"codigo": "base_no_disponible", "mensaje": "..."}` |
| `POST /api/legajos` | `201` con el Legajo recibido (`id`, `estado: "ingresado"`, Procedencia, Documentos, `duplicados` e `ignorados`) | `422` con detalle por archivo; ver «Recepción de legajos» |
| `GET /api/legajos/{id}` | `200` con el detalle del Legajo: Documentos con Procedencia y Clasificación, Pasos y uso acumulado del Proveedor | `404 legajo_no_encontrado` |
| `POST /api/legajos/{id}/procesar` | `200` con el detalle del Legajo resultante (ejecuta o reanuda el pipeline; ver «Procesamiento y detalle») | `404 legajo_no_encontrado`; `409 transicion_invalida` sin modificar nada |
| `GET /` | `200` HTML con el formulario de carga, el Operador activo y el aviso de solo datos sintéticos | — |
| `POST /ui/legajos` | `200` HTML con el Legajo creado (id, estado, Documentos, duplicados e ignorados) | `422` HTML con los errores de validación |

Los errores de dominio usan un cuerpo estable
`{"codigo": "...", "mensaje": "...", "detalles"?: ...}` con mensajes en español
(base para los 409 y 422 de la máquina de estados):

- `422 solicitud_invalida`: validación de la solicitud (los detalles indican
  campo y tipo; no se repiten los valores recibidos).
- `409 conflicto` (o el código específico que pase cada operación de dominio,
  por ejemplo `transicion_invalida`).
- `404 no_encontrado`, `405 metodo_no_permitido`.
- `500 error_interno`: cuerpo genérico; el detalle técnico queda solo en logs
  estructurados y redactados.

## Recepción de legajos (ticket 02)

`POST /api/legajos` acepta `multipart/form-data` con:

- `archivos`: uno o varios archivos (se repite el campo). Si el envío es un
  único archivo cuyo contenido tiene firma ZIP (`PK\x03\x04`, `PK\x05\x06` o
  `PK\x07\x08`) se expande como ZIP **aunque su extensión no sea `.zip`**. Un ZIP
  no puede mezclarse con otros archivos (`422 zip_mezclado`).
- `fecha_referencia` (opcional): fecha ISO `YYYY-MM-DD`. Si falta o está vacía
  se usa la fecha de recepción del reloj (UTC). Una fecha inválida responde
  `422 fecha_referencia_invalida` sin crear el Legajo.

Formatos admitidos: **PDF** (`%PDF-` y lectura con pypdf; las páginas se
cuentan y un PDF corrupto/cifrado/sin páginas no se admite), **PNG** y **JPG**
(extensión + magic bytes coincidentes; `.jpeg` también se acepta como `jpg`).
Las imágenes cuentan como 1 página. El tamaño máximo por archivo es
`DOCAGENT_MAX_TAMANO_ARCHIVO_MB` (20 MB por defecto).

La respuesta `201` tiene esta forma (los `id` de Legajo son UUID hexadecimales y
los de Documento enteros):

```json
{
  "id": "3f2c9d0e8b7a4c1d9e6f5a4b3c2d1e0f",
  "estado": "ingresado",
  "operador": "operador-demo",
  "fecha_recepcion": "2026-03-10T09:30:00Z",
  "fecha_referencia": "2026-03-10",
  "documentos": [
    {
      "id": 1,
      "nombre_original": "dni.pdf",
      "tamano": 12345,
      "sha256": "64-caracteres-hexadecimales",
      "tipo_archivo": "pdf",
      "paginas": 2
    }
  ],
  "duplicados": [{"nombre_original": "copia-dni.pdf", "sha256": "64-caracteres-hexadecimales"}],
  "ignorados": [{"nombre": "notas.txt", "motivo": "formato_no_admitido"}]
}
```

Reglas de la Recepción:

- **Subida directa:** si algún archivo es inválido responde `422` con
  `codigo: "archivos_invalidos"` y `detalles: [{"nombre", "motivo", "mensaje"}]`
  por archivo; no crea el Legajo ni guarda binarios. Otros `422` posibles:
  `sin_archivos`, `fecha_referencia_invalida`, `zip_invalido` (ZIP corrupto o
  `.zip` con contenido que no es ZIP), `zip_mezclado` y
  `sin_documentos_admitidos`.
- **ZIP:** las entradas no admitidas, vacías, corruptas, ilegibles o con rutas
  inseguras (absolutas, con `..`, unidad Windows o byte nulo) se ignoran y se
  listan en `ignorados` con `{nombre, motivo}`; las entradas de directorio se
  omiten sin listarse. Límites sanos: hasta 100 entradas de archivo, hasta
  `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` descomprimidos por entrada y hasta 10 veces
  ese tope en total (200 MB por defecto; el ZIP recibido se acota a ese total
  más 1 MiB). Las entradas se leen acotadas sin confiar solo en el tamaño
  declarado en el encabezado.
- **Almacén content-addressed:** cada original se guarda una sola vez en
  `DOCAGENT_DATA_DIR/objetos/<sha256>` con escritura atómica (temporal en el
  mismo directorio + `os.replace`), aunque se repita en el mismo envío o en
  otros Legajos. Los tickets siguientes leen los bytes del Documento con
  `AlmacenContenido(data_dir).leer(sha256)`.
- **Duplicados:** dos archivos con el mismo SHA-256 dentro del mismo Legajo
  registran un solo Documento (el primero); los demás aparecen en `duplicados`
  (`{nombre_original, sha256}`) y no duplican el binario. La restricción
  `UNIQUE (legajo_id, sha256)` también está en la base.
- **Procedencia:** `legajos` guarda `estado` (inicial `ingresado`), `operador`,
  `fecha_recepcion` (UTC), `fecha_referencia`, `creado_en` y `actualizado_en`;
  `documentos` guarda `nombre_original`, `tamano`, `sha256`, `tipo_archivo`,
  `paginas`, `creado_en` (= fecha/hora de recepción) y `legajo_id`. Se leen con
  `obtener_legajo(db, id)` y `documentos_de_legajo(db, id)`.
- **Auditoría:** en la misma transacción se registran `legajo_recibido`, un
  `documento_registrado` por Documento y un `duplicado_descartado` por
  Duplicado. Los payloads llevan ids, hashes, tamaños, tipos, páginas y motivos;
  nunca nombres originales ni valores de campos personales (ADR 0005).

Códigos de `motivo` (en `ignorados` y en los `detalles` de los `422`):

| Motivo | Significado |
|---|---|
| `formato_no_admitido` | Extensión fuera de PDF, PNG, JPG/JPEG (y ZIP como contenedor). |
| `contenido_invalido` | Magic bytes ausentes o no coincidentes con la extensión, o PDF corrupto/ilegible/cifrado/sin páginas. |
| `vacio` | Archivo de 0 bytes. |
| `tamano_excedido` | Supera el máximo por archivo (o el contenedor ZIP su tope). |
| `ruta_insegura` | Entrada ZIP con ruta absoluta, `..`, unidad Windows o byte nulo (zip-slip). |
| `limite_entradas` | Entrada ZIP posterior a las primeras 100. |
| `limite_tamano_total` | La entrada excedería el tope total descomprimido del ZIP. |
| `entrada_corrupta` | La entrada ZIP no se pudo leer (CRC, cifrado, compresión no soportada). |
| `zip_invalido` | El ZIP no se pudo abrir o un `.zip` no tiene contenido ZIP. |
| `zip_mezclado` | Se envió un ZIP junto con otros archivos. |

Ejemplo con `curl` (archivos sueltos con fecha de referencia explícita):

```bash
curl -i -X POST http://localhost:8000/api/legajos \
  -F "archivos=@./sintetico/dni.pdf;type=application/pdf" \
  -F "archivos=@./sintetico/recibo.jpg;type=image/jpeg" \
  -F "fecha_referencia=2026-03-10"

curl -i -X POST http://localhost:8000/api/legajos \
  -F "archivos=@./sintetico/carpeta.zip;type=application/zip"
```

En PowerShell (Windows 10+ trae `curl.exe`; no usar el alias `curl` de
PowerShell 5.1):

```powershell
curl.exe -i -X POST http://localhost:8000/api/legajos `
  -F "archivos=@.\sintetico\dni.pdf;type=application/pdf" `
  -F "archivos=@.\sintetico\recibo.jpg;type=image/jpeg" `
  -F "fecha_referencia=2026-03-10"

curl.exe -i -X POST http://localhost:8000/api/legajos `
  -F "archivos=@.\sintetico\carpeta.zip;type=application/zip"
```

La UI equivalente está en `http://localhost:8000/`: formulario con selección
múltiple de archivos (o un ZIP), fecha de referencia opcional y el aviso
visible «Solo datos sintéticos — no cargar documentos reales». Al enviar,
`POST /ui/legajos` usa el mismo servicio de Recepción y muestra el Legajo
creado con sus Documentos, duplicados e ignorados, o los errores de validación
en HTML. Solo se admiten datos sintéticos.

## Procesamiento y detalle del Legajo (ticket 03)

`POST /api/legajos/{id}/procesar` ejecuta o reanuda el pipeline y responde
`200` con el mismo cuerpo que `GET /api/legajos/{id}`:

- Estados permitidos: `ingresado`, `en_procesamiento` (reanuda) y
  `error_procesamiento` (reintenta). En cualquier otro estado responde
  `409 {"codigo": "transicion_invalida", "mensaje": "..."}` sin escribir nada
  (ni Pasos, ni uso, ni Auditoría). Legajo inexistente: `404 legajo_no_encontrado`.
- Al procesar, el Legajo pasa a `en_procesamiento`. El runner registra el Paso
  `recepcion` como `completado` a partir de los datos ya persistidos en la carga
  y crea `clasificacion`, `extraccion` y `verificacion`; ejecuta en orden los
  Pasos implementados (en este ticket solo `clasificacion`) y deja los no
  implementados como `pendiente`. Por eso, si no hay fallos, el Legajo queda en
  `en_procesamiento` (no es error): Extracción y Verificación llegan en los
  tickets 04 y 05.
- **Clasificación:** por cada Documento (incluidos los duplicados ya colapsados)
  lee los bytes del almacén (`AlmacenContenido.leer(sha256)`), llama a
  `Proveedor.clasificar(documento)` y persiste tipo (`dni`, `recibo_sueldo`,
  `contrato_alquiler`, `otro`), calidad (`legible`, `rotado`, `borroso`,
  `ilegible`), confianza (`alta`, `media`, `baja`), proveedor, modelo y versión
  de prompt. Cada llamada registra una fila en `uso_proveedor` (tokens, costo
  estimado como texto decimal, latencia, `trace_id` nullable) y un evento
  `documento_clasificado` en Auditoría (proveedor, modelo, versión de prompt,
  tipo, calidad, confianza, `documento_id`, `sha256`; sin contenido ni nombres).
- **Idempotencia y reanudación:** clave `(legajo_id, paso, hash_entradas,
  version_paso)`; el hash se calcula sobre JSON canónico de Documentos, Fecha de
  referencia, Proveedor/modelo/versión de prompt (y Motor OCR en Extracción).
  Un Paso `completado` con la misma clave no se re-ejecuta ni llama al Proveedor.
  Un Paso `fallido` o `en_curso` huérfano se reintenta desde su inicio
  incrementando `intento`. Si el Proveedor falla (p. ej. `ErrorProveedor`,
  fixture ausente o error inesperado), el Paso queda `fallido` con un error
  saneado (`codigo`, `mensaje`, `transitorio`, `cobro_confirmado`), el Legajo
  pasa a `error_procesamiento`, no se persisten clasificaciones ni uso parciales
  y se registra `paso_fallido`; al reintentar con el Proveedor sano se retoma
  desde ese Paso sin repetir `recepcion`.
- **Transacciones y Auditoría:** cada Paso completado escribe en una sola
  transacción su estado, las clasificaciones, las filas de `uso_proveedor` y los
  eventos (`procesamiento_iniciado`, `paso_iniciado`, `documento_clasificado`,
  `paso_completado`, `paso_fallido`; actor `operador` para el inicio y
  `sistema` para Pasos/Proveedor). Los eventos llevan `trace_id: null`
  reservado para P6. La cadena se verifica con
  `Auditoria.verificar_integridad(legajo_id)`.
- **ProveedorFalso:** determinista y sin red; responde desde `fixtures`
  (clave = SHA-256 del Documento) con uso simbólico (costo 0, tokens 0, latencia
  0). Se inyecta en tests con `create_app(settings, reloj=..., proveedor=...)`
  (también se puede inyectar el Motor OCR con `ocr=...`); por defecto
  `DOCAGENT_PROVEEDOR=falso` construye un `ProveedorFalso` sin fixtures (un
  documento sin fixture falla con `fixture_ausente`). `DOCAGENT_PROVEEDOR=opencode-go`
  todavía no está implementado (ticket 10) y falla con `proveedor_no_disponible`
  (503). Formato de fixtures y contador:

  ```python
  from docagent.proveedores import ProveedorFalso

  proveedor = ProveedorFalso(
      fixtures={
          "<sha256>": {
              "clasificacion": {
                  "tipo": "dni",  # dni | recibo_sueldo | contrato_alquiler | otro
                  "calidad": "legible",  # legible | rotado | borroso | ilegible
                  "confianza": "alta",  # alta | media | baja
              },
              "extraccion": {"campos": {"<campo>": "<valor>"}},  # opcional (ticket 04)
          }
      },
      modelo_clasificacion="falso",  # opcional
      modelo_extraccion="falso",  # opcional
      fallar_en={"<sha256>"},  # falla una sola vez por documento
      fallar_siempre=set(),  # falla en cada llamada
  )
  proveedor.llamadas  # {"<sha256>": 1}
  ```

- **Detalle (`GET /api/legajos/{id}`):** devuelve `id`, `estado`, `operador`,
  `fecha_recepcion`, `fecha_referencia`, `creado_en`, `actualizado_en`,
  `documentos` (Procedencia + `clasificacion` o `null`), `pasos` (`paso`,
  `estado`, `version_paso`, `hash_entradas`, `intento`, `iniciado_en`,
  `terminado_en`, `error` saneado o `null`, `resultado` o `null`) y
  `uso_proveedor` (`llamadas`, `tokens_entrada`, `tokens_salida`,
  `costo_estimado_usd` como decimal serializado, `latencia_ms` y `por_paso`).
  Antes de procesar, `pasos` es `[]` y las clasificaciones son `null`. El modelo
  `DetalleLegajo` (`src/docagent/api/modelos.py`) es el punto de extensión para
  los campos de los tickets 04–08.

Ejemplo con `curl`:

```bash
curl -s -X POST http://localhost:8000/api/legajos/<id>/procesar
curl -s http://localhost:8000/api/legajos/<id>
```

Límite conocido de este ticket: con el `ProveedorFalso` por defecto (sin
fixtures) un Legajo recién cargado termina en `error_procesamiento` con
`fixture_ausente`; los tests inyectan fixtures y el dataset/seed de demo llega
en el ticket 09. Tampoco hay todavía UI de detalle ni de procesamiento.

## Configuración

Todas las variables están documentadas en [`.env.example`](.env.example).
Prioridad: variables de entorno > `.env.local` > `.env` > valores por defecto.
`.env`, `.env.local` y `.env.*.local` están ignorados por git.

| Variable | Valor por defecto | Descripción |
|---|---|---|
| `DOCAGENT_DB_URL` | `sqlite:///./var/docagent.db` | URL de la base. En v1 solo `sqlite:///<ruta-de-archivo>`. |
| `DOCAGENT_DATA_DIR` | `./var/datos` | Directorio de datos de la demo; se crea al arrancar. Los originales viven en `objetos/<sha256>`. |
| `DOCAGENT_PROVEEDOR` | `falso` | `falso` (determinista, `ProveedorFalso`) u `opencode-go` (se habilita en el ticket 10; hoy falla con `proveedor_no_disponible`). |
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | Base URL compatible OpenAI del Proveedor real. |
| `OPENCODE_API_KEY` | vacía (ausente) | Secreto opcional del Proveedor real. Nunca se imprime, loguea ni persiste. |
| `DOCAGENT_MODELO_CLASIFICACION` | `deepseek-v4.1-flash` | Modelo para Clasificación. |
| `DOCAGENT_MODELO_EXTRACCION` | `deepseek-v4.1-flash` | Modelo para Extracción. |
| `DOCAGENT_OPERADOR` | `operador-demo` | Operador activo en modo demo. |
| `DOCAGENT_PRESUPUESTO_USD_CORRIDA` | `3.00` | Tope de presupuesto estimado por corrida (USD). |
| `DOCAGENT_PRESUPUESTO_USD_LEGAJO` | `0.25` | Tope de presupuesto estimado por legajo (USD); no puede superar el de corrida. |
| `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` | `20` | Tamaño máximo por archivo admitido en la carga (MB). |

La configuración se valida al arrancar (presupuestos positivos, tamaño entero
positivo, proveedor conocido, URL http(s), URL sqlite con archivo). Un error
de configuración en la CLI sale con código 2 e informa variable y motivo sin
repetir valores recibidos que puedan ser secretos.

## Base de datos, migraciones y auditoría

- **Motor:** SQLite por archivo en modo WAL (`src/docagent/db/base_datos.py`),
  detrás de la fábrica `crear_base_datos(url)`. El SQL de dominio es portable;
  PostgreSQL queda para más adelante cambiando `DOCAGENT_DB_URL` cuando exista
  el backend (ADR 0007). Hoy una URL que no sea `sqlite:///` falla con un
  mensaje claro.
- **Migraciones:** archivos `NNNN_nombre.sql` en
  `src/docagent/db/migraciones_sql/`, aplicados en orden por
  `BaseDatos.aplicar_migraciones()`. La tabla `migraciones` guarda versión,
  nombre, SHA-256 del archivo y fecha de aplicación. Editar una migración ya
  aplicada o tener una versión desconocida hace fallar la migración
  (`ErrorMigracion`): los cambios de esquema se agregan como archivo nuevo.
  La app aplica las pendientes al arrancar; `docagent migrate` hace lo mismo
  desde la CLI.
- **Transacciones:** `BaseDatos.transaccion()` abre `BEGIN IMMEDIATE` y
  confirma o revierte al salir; anidada dentro de otra transacción del mismo
  hilo usa `SAVEPOINT`, así un módulo puede componerse con la transacción de
  otro. `BaseDatos.lectura()` abre una transacción de lectura con snapshot
  consistente para verificar varias consultas (p. ej. eventos + ancla) sin
  tomar lock de escritura. `BaseDatos.conexion()` abre una conexión autocommit
  para lecturas o DDL puntual.
- **Auditoría (`docagent.auditoria.Auditoria`):**
  - `registrar(legajo_id, tipo_evento, actor, payload) -> EventoAuditoria`:
    solo inserción; valida entradas con `evento_auditoria_invalido` (422),
    serializa el payload como JSON canónico (claves ordenadas, sin espacios),
    calcula `sha256` sobre el JSON canónico de
    `{legajo_id, secuencia, tipo_evento, actor, payload, hash_anterior, ocurrido_en}`
    e inserta el evento y actualiza el ancla (`anclas_auditoria`) en la misma
    transacción. El `hash_anterior` del primer evento es `null`. `legajo_id`
    acepta texto o entero y se normaliza a texto.
  - `eventos(legajo_id) -> list[EventoAuditoria]`: línea de tiempo ordenada por
    secuencia.
  - `verificar_integridad(legajo_id) -> ResultadoIntegridad`: recalcula la
    cadena completa y la compara contra el ancla. Devuelve `valido`,
    `cantidad_eventos`, `motivo` y `detalle`; motivos estables:
    `hash_no_coincide`, `payload_no_canonico`, `secuencia_no_contigua`,
    `encadenamiento_roto`, `ancla_faltante`, `ancla_no_coincide`.
  - **Triggers:** `eventos_auditoria_sin_update` y
    `eventos_auditoria_sin_delete` rechazan `UPDATE` y `DELETE` sobre
    `eventos_auditoria`.
  - **Límite conocido (ADR 0008):** la verificación detecta alteraciones y
    borrados hechos saltando los triggers, pero no un atacante con control
    total del archivo SQLite que reescriba a la vez eventos y ancla de forma
    coherente; eso requeriría un ancla externa.
  - Toda acción de dominio futura debe registrar eventos a través de esta
    interfaz, nunca escribiendo la tabla directamente, y sin valores de campos
    personales ni claves (ADR 0005).

### Cómo extender la base para los próximos tickets

1. Agregar una migración nueva `src/docagent/db/migraciones_sql/0004_....sql`
   (nunca editar la 0001, 0002 ni 0003 ya aplicadas).
2. Usar `BaseDatos.transaccion()` para escrituras multi-sentencia y pasar la
   misma transacción (de forma implícita por anidamiento) a
   `Auditoria.registrar(...)` para que el estado de dominio y sus eventos sean
   atómicos.
3. Sumar routers FastAPI con `Depends(obtener_servicios)` (expone `settings`,
   `db`, `reloj`, `auditoria`, `proveedor` y `ocr`) y lanzar errores derivados
   de `ErrorDominio` con códigos estables.
4. Para leer Documentos de un Legajo usar `obtener_legajo(db, id)` y
   `documentos_de_legajo(db, id)` (`docagent.ingreso`); los bytes del original
   se leen del almacén con `AlmacenContenido(settings.data_dir).leer(sha256)`.
   Al sumar columnas a `documentos` o `legajos`, hacerlo en migración nueva.
5. Los Pasos nuevos se suman al `Procesador` (`docagent.pipeline.procesador`)
   con su versión y hash de entradas en `docagent.pipeline.entradas`; el
   detalle de la API se arma en `docagent.api.consultas` con los modelos de
   `docagent.api.modelos`.

## Estructura del repositorio

```text
src/docagent/
  __init__.py            versión del paquete
  __main__.py            python -m docagent
  cli.py                 docagent serve | migrate | dataset generar
  config.py              Settings (pydantic-settings) y validaciones
  reloj.py               reloj inyectable en UTC
  canonico.py            JSON canónico y SHA-256 compartidos
  almacen.py             AlmacenContenido: objetos/<sha256> atómicos en disco
  logging_json.py        logging JSON con redacción de secretos
  healthcheck.py         sonda para Docker
  dominio/errores.py     ErrorDominio, ErrorConflicto, ErrorValidacionDominio, ...
  dominio/estados.py     EstadoLegajo, TipoDocumento, CalidadDocumento, Confianza,
                         NombrePaso, EstadoPaso y TipoArchivo
  db/                    BaseDatos SQLite (WAL), migraciones y URL
    migraciones_sql/0001_auditoria.sql
    migraciones_sql/0002_legajos_documentos.sql
    migraciones_sql/0003_pasos_clasificacion_uso.sql
  auditoria/             Auditoria, EventoAuditoria, ResultadoIntegridad
  ingreso/               Recepción: modelos, validación de archivos/ZIP, servicio
                         recibir_legajo y repositorio de Legajo/Documento
  proveedores/           Interfaz Proveedor, modelos (Resultado, UsoProveedor,
                         PropuestaClasificacion, PropuestaExtraccion stub),
                         ErrorProveedor, ProveedorFalso y fábrica por settings
  ocr/                   Interfaz MotorOcr y TextoPorPagina (stub del ticket 04)
  pipeline/              Procesador, modelos Paso/Clasificación/uso, repositorio
                         y versiones/hashes de entradas por Paso
  dataset/               generador determinista, modelos GT/manifiesto, render PDF/imagen
  templates/             UI Jinja2: base, inicio (carga) y legajo creado
  api/                   create_app, dependencias, errores, salud, legajos, UI,
                         modelos de detalle y consultas de lectura
data/sintetico/v1/       Dataset sintético versionado (50 legajos, ground truths,
                         manifiesto.json y README del dataset)
tests/                   pytest sin red, con SQLite y directorios temporales
docs/adr/                decisiones de arquitectura
.scratch/docagent/       especificación y tickets
```

## Tests, lint y CI

```bash
.venv/bin/python -m pytest     # o: .venv\Scripts\python -m pytest en Windows
.venv/bin/ruff check .
.venv/bin/mypy
```

- Los tests por defecto no usan red externa, corren con SQLite y directorios
  temporales (`tmp_path`) y reloj inyectado. Los marcadores `integracion` y
  `real` están reservados para adaptadores externos (Tesseract, LibreOffice,
  OpenCode Go) en tickets posteriores. Los tests del dataset verifican el
  dataset versionado `data/sintetico/v1` con código independiente del generador
  (reglas, hashes, leyenda, evidencias en PDFs con `pypdf` y composición), y el
  determinismo del generador con subconjuntos acotados.
- `ruff` y `mypy` (modo estricto sobre `src/`) se ejecutan también en el
  workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) en cada push
  y pull request, con Python 3.12.

## Datos sintéticos y privacidad

- Todo el desarrollo, los tests y la demo usan **datos sintéticos**; no hay PII
  real ni claves en el repositorio.
- Los logs de la aplicación son JSON estructurado (una línea por evento con
  `ts`, `nivel`, `logger`, `mensaje`, `datos` y `excepcion` cuando corresponde)
  y redactan cualquier aparición de `OPENCODE_API_KEY`, incluidos tracebacks;
  uvicorn conserva sus líneas de arranque y acceso en texto. Los errores de
  validación no repiten los valores recibidos.
- La Auditoría guarda referencias, hashes, estados y conteos, no valores de
  campos personales.
- La v1 no tiene autenticación real: hay un único Operador configurado por
  entorno (`DOCAGENT_OPERADOR`). No exponer la demo a Internet ni cargar
  documentos reales.

## Documentación

- Especificación: [`.scratch/docagent/spec.md`](.scratch/docagent/spec.md)
- Tickets: [`.scratch/docagent/issues/`](.scratch/docagent/issues/)
- Glosario: [`GLOSSARY.md`](GLOSSARY.md)
- Decisiones (ADRs): [`docs/adr/`](docs/adr/)
- Convenciones para agentes: [`AGENTS.md`](AGENTS.md)
- Ejemplo de entorno: [`.env.example`](.env.example)
- Licencia MIT: [`LICENSE`](LICENSE)
