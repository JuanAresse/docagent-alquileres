# Despliegue de DocAgent — runbook deploy-ready (sin activar)

Este documento deja a DocAgent listo para desplegar en un servidor **sin
contratar ni activar nada**. Todo lo que sigue es un procedimiento reproducible
para un paso humano posterior; el despliegue real, las credenciales y la
exposición pública **no se ejecutaron ni se contrataron en Fase B** (ADR 0005
del hub y ADRs 0001–0016 del repo).

- **Alcance de este runbook:** P3 v1 (tickets 01–15): app FastAPI + UI
  Jinja2 en un único servicio `app`, SQLite en un volumen persistente, dataset
  sintético dentro de la imagen, Tesseract/poppler/LibreOffice en la imagen,
  ProveedorFalso/OcrFalso con fixtures `seed` para la demo sin clave y
  Proveedor real OpenCode Go como opción desactivada por defecto.
- **Solo datos sintéticos.** La instancia de demo no tiene autenticación real
  (un único Operador configurado por `DOCAGENT_OPERADOR`) y no debe usarse con
  documentos de personas reales. Ver «Limitaciones del modo demo».
- **P6 no está implementado acá.** El Compose final con PostgreSQL + modo
  durable/worker + presupuesto con reservas + OTel lo cierra P6 (tickets
  16–22 y ADRs 0012–0016) sobre este mismo repo. P3 usa SQLite y
  `DOCAGENT_DB_URL` portable (ADR 0007). Ver «Relación con P6».

## Arquitectura

```mermaid
flowchart LR
    subgraph Cliente["Navegador / Operador humano"]
        UI["UI Jinja2<br/>/ y /legajos/{id}"]
        API["Cliente HTTP / smoke<br/>/api/*"]
    end

    subgraph App["Contenedor app (python:3.12-slim, usuario docagent uid 10001)"]
        FastAPI["FastAPI + routers<br/>salud, legajos, UI"]
        Pipeline["Procesador de Legajos<br/>Recepción → Clasificación →<br/>Extracción → Verificación"]
        Revisor["Revisor HITL<br/>resolver · aprobar · rechazar"]
        Generador["Generador de Contrato<br/>plantilla contrato_locacion@1"]
        ProveedorFalso["ProveedorFalso<br/>fixtures JSON por SHA-256"]
        OcrFalso["OcrFalso<br/>fixtures JSON por SHA-256"]
        Tesseract["Tesseract 5 (spa)<br/>+ pdftoppm (poppler)"]
        LibreOffice["LibreOffice headless<br/>DOCX → PDF"]
        Dataset["Dataset sintético v1<br/>/app/data/sintetico/v1"]
    end

    subgraph Volumen["Volumen Docker docagent_var → /app/var"]
        SQLite[("SQLite WAL<br/>/app/var/docagent.db")]
        Objetos["Originales por SHA-256<br/>/app/var/datos/objetos/"]
        Contratos["Contratos DOCX/PDF<br/>/app/var/datos/contratos/"]
        Fixtures["Fixtures demo<br/>/app/var/datos/demo/fixtures_*.json"]
    end

    OpenCode["OpenCode Go (API compatible OpenAI)<br/>https://opencode.ai/inference/go/openai/v1<br/>DESACTIVADO por defecto"]

    UI --> FastAPI
    API --> FastAPI
    FastAPI --> Pipeline
    FastAPI --> Revisor
    FastAPI --> Generador
    Pipeline --> ProveedorFalso
    Pipeline --> OcrFalso
    ProveedorFalso -. lee y recarga .-> Fixtures
    OcrFalso -. lee y recarga .-> Fixtures
    Pipeline -. opción DOCAGENT_OCR=tesseract .-> Tesseract
    Pipeline -. opción DOCAGENT_PROVEEDOR=opencode-go .-> OpenCode
    Generador --> LibreOffice
    FastAPI --> SQLite
    Pipeline --> SQLite
    Revisor --> SQLite
    Generador --> SQLite
    Pipeline --> Objetos
    Generador --> Contratos
    FastAPI -. docagent seed .-> Dataset
```

| Componente | Dónde vive | Qué hace |
|---|---|---|
| `app` | Contenedor `docagent-app-1` (imagen `docagent:local`) | FastAPI + UI Jinja2 + pipeline en proceso + revisión humana + generación de contrato. Expone el puerto **8000**. |
| SQLite (WAL) | `/app/var/docagent.db` en el volumen `docagent_var` | Legajos, Documentos, Pasos, Campos, Hallazgos/Excepciones, Resoluciones, Snapshots, Contratos, uso del Proveedor y Auditoría encadenada. Migraciones `0001`–`0008` al arrancar o con `docagent migrate`. |
| Almacén de originales | `/app/var/datos/objetos/<sha256>` | Un archivo por hash SHA-256 (escritura atómica); la base solo guarda Procedencia y referencia. |
| Contratos | `/app/var/datos/contratos/<legajo_id>/v<version>/` | DOCX y PDF generados desde el Snapshot aprobado, con hashes verificados en cada descarga. |
| Fixtures de demo | `/app/var/datos/demo/fixtures_falso.json` y `fixtures_ocr.json` | Respuestas deterministas de `ProveedorFalso`/`OcrFalso` por SHA-256, generadas por `docagent seed` desde el Ground truth. La app las recarga si cambian. |
| Dataset sintético | `/app/data/sintetico/v1/` dentro de la imagen (~3,4 MB) | 50 Legajos ficticios (`dev` 20 / `eval` 30) con Ground truth y manifiesto; lo usan el seed, el smoke y los tests. No se monta desde el host. |
| OCR real | Binarios en la imagen (`tesseract-ocr`, `tesseract-ocr-spa`, `poppler-utils`) | Disponible para `DOCAGENT_OCR=tesseract` y para los tests de integración. En la demo por defecto se usa `DOCAGENT_OCR=falso` con fixtures. |
| Conversión PDF | LibreOffice headless (`libreoffice-writer`) en la imagen | Convierte el DOCX del contrato a PDF. |
| Proveedor real | Externo, solo si se activa a mano | `ProveedorOpenCodeGo` contra `OPENCODE_GO_BASE_URL` (por defecto endpoint Go, no la Console paga; `https` obligatorio salvo loopback). Sin `OPENCODE_API_KEY` falla al construir con `proveedor_sin_clave`. |
| Dependencias de la imagen | `pip install ".[dev]"` en el `Dockerfile` | Decisión P3: la imagen incluye pytest/ruff/mypy para correr los tests de integración dentro del contenedor (Tesseract/LibreOffice reales). Es una limitación de tamaño/ataque aceptada en Fase B; el compose final/P6 puede separar stages de runtime y test. Las dependencias directas tienen cotas superiores en `pyproject.toml`. |

Diagrama en texto (por si el render Mermaid no está disponible):

```text
Navegador/API ──HTTP:8000──▶ app (FastAPI + UI + pipeline + Revisor + Generador)
                               ├── ProveedorFalso/OcrFalso ◀── fixtures JSON (volumen)
                               ├── opcional: Tesseract + pdftoppm (imagen)
                               ├── opcional: LibreOffice headless (imagen)
                               ├── opcional: OpenCode Go (externo, requiere clave)
                               └── volumen /app/var: SQLite + objetos + contratos + fixtures
```

## Variables de entorno

Prioridad: variables de entorno del proceso > `.env.local` del directorio actual
> `.env` del directorio actual > `../.env.local` > valores por defecto. `.env`,
`.env.local` y `.env.*.local` están ignorados por git. El Compose de demo pasa
las variables con valores por defecto (sintaxis `${VAR:-default}`) y no define
ninguna clave; ver [`.env.example`](../.env.example).

| Variable | Default en `Settings` | Default en Compose demo | Descripción |
|---|---|---|---|
| `DOCAGENT_DB_URL` | `sqlite:///./var/docagent.db` | `sqlite:////app/var/docagent.db` | URL de la base. En P3 v1 solo `sqlite:///<archivo>`; SQL portable a PostgreSQL cuando P6 agregue el backend (ADR 0007). |
| `DOCAGENT_DATA_DIR` | `./var/datos` | `/app/var/datos` | Originales, contratos, fixtures de demo. Se crea al arrancar. |
| `DOCAGENT_PROVEEDOR` | `falso` | `falso` | `falso` (`ProveedorFalso` determinista) \| `opencode-go` (Proveedor real). |
| `DOCAGENT_OCR` | `tesseract` | `falso` | `tesseract` (real, en la imagen) \| `falso` (`OcrFalso`, fixtures). |
| `DOCAGENT_OCR_IDIOMA` | `spa` | `spa` | Idioma de Tesseract (`spa`, `spa+eng`, etc.). |
| `DOCAGENT_FIXTURES_FALSO` | vacío | `/app/var/datos/demo/fixtures_falso.json` | Ruta opcional al JSON de fixtures de `ProveedorFalso` (clave SHA-256). Vacío = sin fixtures. Se recarga si cambia; un archivo ausente equivale a fixtures vacíos. |
| `DOCAGENT_FIXTURES_OCR` | vacío | `/app/var/datos/demo/fixtures_ocr.json` | Ruta opcional al JSON de fixtures de `OcrFalso`. Mismo comportamiento. |
| `DOCAGENT_OPERADOR` | `operador-demo` | `operador-demo` | Único Operador activo del modo demo; toda acción humana se registra con ese nombre. |
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | igual | Base OpenAI-compatible del Proveedor real. Exige `https://` salvo hosts loopback (`localhost`, `127.0.0.1`, `::1`) para tests locales. Se rechaza `/inference/openai/v1` (Console paga por uso). |
| `OPENCODE_API_KEY` | vacía (ausente) | vacía | Secreto opcional del Proveedor real. Se lee del entorno o `.env.local`; nunca se imprime, loguea, persiste ni commitea. Solo hace falta con `DOCAGENT_PROVEEDOR=opencode-go`. |
| `OPENCODE_SESSION_ID` | vacía (ausente) | vacía | Id estable no secreto para `x-opencode-session`; si falta se genera `docagent-<uuid4hex>` por instancia/corrida. |
| `DOCAGENT_MODELO_CLASIFICACION` | `deepseek-v4.1-flash` | default | Modelo de Clasificación (alternativas multimodales: `claude-haiku-5-5`, `gpt-5.6-luna`, `glm-5.4`). |
| `DOCAGENT_MODELO_EXTRACCION` | `deepseek-v4.1-flash` | default | Modelo de Extracción. |
| `DOCAGENT_MAX_PAGINAS_ENVIO` | `5` | default | Máximo de páginas de un documento enviadas al Proveedor real (las primeras N). |
| `DOCAGENT_MAX_TOKENS` | `2048` | default | `max_tokens` pedido al Proveedor real. |
| `DOCAGENT_PRECIOS_USD_POR_MILLON` | `{"deepseek-v4.1-flash": {"entrada": 0.15, "salida": 0.60}}` | default | Tabla JSON de precios de lista USD por millón de tokens; se usa si la respuesta no trae `usage.opencode.list_cost`. |
| `DOCAGENT_PRESUPUESTO_USD_CORRIDA` | `3.00` | default | Tope de costo estimado por corrida (USD); lo verifica el Proveedor real antes de cada intento HTTP con un acumulador de la instancia (en modo servidor, tope por proceso desde el arranque; el arnés crea un Proveedor por corrida; P6 persistirá reservas). |
| `DOCAGENT_PRESUPUESTO_USD_LEGAJO` | `0.25` | default | Tope de costo estimado por Legajo (USD); lo verifica el pipeline contra `uso_proveedor` persistido Documento a Documento antes de llamar al Proveedor. No puede superar el de corrida. |
| `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` | `20` | default | Tamaño máximo por archivo admitido en la carga (MB). |
| `DOCAGENT_FACTOR_INGRESO_MINIMO` | `3` | default | `reglas@1`, `R06`: `ingreso_neto >= factor × monto_alquiler`. |
| `DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS` | `60` | default | `reglas@1`, `R09`: antigüedad máxima del recibo respecto de la Fecha de referencia. |
| `DOCAGENT_TOLERANCIA_INGRESO_DECLARADO` | `0.05` | default | `reglas@1`, `R05`: tolerancia relativa entre ingreso declarado y recibo (5 %). |

Los valores por defecto de reglas, presupuestos y tamaños son **parámetros de
demo**, no asesoramiento legal ni política definitiva de un cliente real
(ADR 0011). Cualquier cambio de configuración de reglas se versiona en el hash
de entradas y en `resultado_json` del Paso Verificación.

## Volúmenes y persistencia

- El Compose se llama `docagent` y define un único volumen nombrado
  `docagent_var` (nombre Docker real `docagent_docagent_var`) montado en
  `/app/var` del contenedor. Es propiedad de `docagent:docagent` (uid/gid
  10001) y sobrevive a `docker compose down`, `docker compose restart` y a
  recrear la imagen con `docker compose up --build`.
- **Contenido de `/app/var`:**
  - `docagent.db`, `docagent.db-wal` y `docagent.db-shm` (SQLite en WAL).
  - `datos/objetos/<sha256>`: originales inmutables direccionados por hash.
  - `datos/contratos/<legajo_id>/v<version>/`: DOCX y PDF generados.
  - `datos/demo/fixtures_falso.json` y `datos/demo/fixtures_ocr.json`:
    fixtures del seed (se pueden regenerar idempotentemente con `docagent seed`).
- **Lo que NO está en el volumen:** la imagen (`docagent:local`) y el dataset
  sintético (`/app/data/sintetico/v1`). Reconstruir la imagen no borra el
  volumen; borrar el volumen no rompe la imagen, pero sí pierde legajos,
  originales, contratos y fixtures (los fixtures se regeneran con el seed; los
  legajos y contratos no).
- `docker compose down` detiene y elimina el contenedor y la red pero **conserva**
  el volumen. `docker compose down -v` **borra** el volumen (reset de demo).
- Si se cambia `DOCAGENT_DATA_DIR` o `DOCAGENT_DB_URL` a rutas fuera de
  `/app/var`, esos datos dejan de estar en el volumen persistente: es
  responsabilidad del operador montar otro volumen o ruta persistente.

## Backup y restore (SQLite + data dir)

El respaldo completo es el contenido de `/app/var` (base SQLite con su WAL/SHM
+ `datos/`). Para que el backup sea consistente se detiene la app durante la
copia o se usa la API de backup de SQLite; para la demo se documenta el
procedimiento con la app detenida.

### Backup (procedimiento recomendado, con la app detenida)

PowerShell (Windows):

```powershell
docker compose stop app
New-Item -ItemType Directory -Force .\backups | Out-Null
docker run --rm --user root -v docagent_docagent_var:/var:ro -v "${PWD}\backups:/backup" `
  --entrypoint tar docagent:local -czf /backup/docagent-var-$(Get-Date -Format yyyyMMdd-HHmmss).tgz -C /var .
docker compose start app
```

Linux/macOS/WSL:

```bash
docker compose stop app
mkdir -p backups
docker run --rm --user root -v docagent_docagent_var:/var:ro \
  -v "$PWD/backups:/backup" --entrypoint tar docagent:local \
  -czf "/backup/docagent-var-$(date +%Y%m%d-%H%M%S).tgz" -C /var .
docker compose start app
```

Se usa la propia imagen `docagent:local` (ya trae `tar`) para no depender de
otra imagen ni de red. El archivo incluye `docagent.db*` y todo `datos/`
(objetos, contratos, fixtures). Guardar los backups fuera del host del
servidor y con retención definida es parte de la checklist de activación.

### Restore (en un volumen nuevo o el mismo, con la app detenida)

```powershell
docker compose down
docker volume create docagent_docagent_var
docker run --rm --user root -v docagent_docagent_var:/var -v "${PWD}\backups:/backup:ro" `
  --entrypoint tar docagent:local -xzf /backup\docagent-var-AAAAMMDD-HHMMSS.tgz -C /var
docker compose up -d
curl.exe -s http://localhost:8000/api/ready
```

Verificación posterior al restore (con la app arriba):

1. `GET /api/ready` responde `200 {"estado":"ok","base":"ok"}`.
2. `GET /api/legajos` lista los Legajos restaurados.
3. Para cada Legajo, `GET /api/legajos/{id}/auditoria/integridad` devuelve
   `valido: true`.
4. Descargar un contrato de un Legajo en `contrato_generado` y recalcular su
   SHA-256 contra `docx_sha256`/`pdf_sha256` del detalle; los originales en
   `datos/objetos/<sha256>` se pueden verificar recalculando el hash del
   archivo.

Prueba de restore recomendada antes de producción: restaurar en un proyecto
Compose/volumen separado y correr `scripts/smoke_e2e.py` + verificación de
integridad. No se ejecutó ningún restore sobre datos reales porque no hay
datos reales en Fase B.

**Consistencia del backup SQLite:** el procedimiento con la app detenida copia
también `docagent.db-wal`/`docagent.db-shm`; al arrancar, SQLite recupera el
WAL. No copiar el `.db` solo, en caliente, sin el WAL. Límite conocido (ADR
0008): la cadena de Auditoría detecta alteraciones o borrados de eventos frente
al ancla del Legajo, pero no una reescritura coherente de eventos + ancla hecha
por alguien con control total del archivo SQLite; por eso los backups deben
protegerse fuera del servidor.

## Healthchecks y observabilidad

- `GET /api/health` → `200 {"estado":"ok","servicio":"docagent"}` sin tocar la
  base (liveness).
- `GET /api/ready` → `200 {"estado":"ok","base":"ok"}` si SQLite responde y la
  app está migrada; `503 {"codigo":"base_no_disponible", ...}` si no
  (readiness).
- **Docker healthcheck:** `python -m docagent.healthcheck` consulta
  `http://127.0.0.1:8000/api/ready`; el `Dockerfile` y Compose usan
  `interval=10s`, `timeout=5s`, `start_period=10s`, `retries=5`. La app sigue
  arriba aunque la base no esté disponible al arrancar (`/api/health` 200,
  `/api/ready` 503), para que el orquestador y los logs sigan accesibles.
- **Logs:** JSON estructurado por línea en stdout/stderr (`ts`, `nivel`,
  `logger`, `mensaje`, `datos`), con redacción de `OPENCODE_API_KEY` incluso en
  tracebacks. Uvicorn conserva sus líneas propias. No registrar valores de
  campos personales ni contenido de documentos (ADR 0005); la Auditoría guarda
  referencias, hashes, estados y conteos.
- **Auditoría por API:** `GET /api/legajos/{id}/auditoria` devuelve la línea de
  tiempo ordenada por secuencia con hashes encadenados y
  `GET /api/legajos/{id}/auditoria/integridad` devuelve
  `{legajo_id, valido, cantidad_eventos, motivo, detalle}`. Alerte temprano si
  `valido` es `false` (revisar logs, backup y acceso al volumen).
- **Monitoreo externo (a definir por el humano):** uptime sobre `/api/health` y
  `/api/ready`, alerta por contenedor `unhealthy`, retención de logs. En P3 no
  hay métricas Prometheus ni trazas OTel; P6 agrega OTel (ADR 0016).

## Límites de entrada y de negocio (valores de demo)

- **Formatos admitidos:** PDF (con `%PDF-` y lectura por `pypdf`), PNG y JPG
  (extensión y magic bytes coincidentes; `.jpeg` se acepta como `jpg`). No hay
  otros tipos en v1; un documento extra fuera del paquete solo se clasifica
  como `otro` y abre la Excepción `C03_documento_fuera_de_paquete` (no se
  extraen campos de él).
- **Tamaño máximo por archivo:** `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` = **20 MB**
  por defecto. Un envío directo con algún archivo inválido o excedido responde
  `422 archivos_invalidos` sin crear el Legajo.
- **ZIP:** un único ZIP por envío (no mezclado con archivos sueltos). Como
  máximo **100 entradas de archivo**; cada entrada descomprimida hasta **20 MB**
  y **200 MB** descomprimidos en total (10 × el tope por archivo). El archivo
  ZIP recibido se acota a **201 MiB** (200 MB + 1 MiB de margen). Las entradas
  no admitidas, vacías, corruptas o con rutas inseguras (absolutas, `..`,
  unidad Windows, byte nulo) se ignoran y se informan en `ignorados`; si no
  queda ningún documento admitido responde `422`.
- **Presupuesto del Proveedor real:** `3.00 USD` por corrida y `0.25 USD` por
  Legajo por defecto (cotas de demo). Cada llamada registra tokens, costo
  estimado y latencia; `UsoProveedor` y `uso_proveedor` alimentan el detalle.
  La guardia por Legajo compara el acumulado persistido (Clasificación y
  Extracción persisten caché y uso por Documento antes de seguir) y la de
  corrida usa un acumulador en la instancia del Proveedor (por proceso en modo
  servidor; reservas atómicas persistentes son de P6, ADR 0015).
- **Reglas `reglas@1`:** 14 reglas (`R01`–`R11`, `C01`–`C03`); todas las no
  conformes bloquean la aprobación y abren una Excepción. Parámetros de demo:
  factor de ingreso 3×, antigüedad máxima del recibo 60 días, tolerancia de
  ingreso declarado ±5 %. Un Legajo sin Excepciones queda
  `listo_para_aprobacion`, nunca `aprobado` automáticamente; la aprobación
  humana crea el Snapshot aprobado inmutable y la Generación solo lee ese
  Snapshot.
- **Carga concurrente:** SQLite en WAL admite lectores concurrentes y un
  escritor; el procesamiento corre dentro del proceso de la app (ticket 08 / P3
  v1). No hay cola durable ni reintentos automáticos de red en P3.

## Pasos de despliegue en un servidor (deploy-ready, NO ejecutados)

> Estos pasos son un procedimiento para un humano. **No fueron ejecutados ni
> contratados en Fase B**; no hay servidor, dominio, TLS ni credenciales
> activas. No usar con documentos reales.

Prerrequisitos sugeridos: servidor Linux con Docker Engine y Docker Compose v2,
puertos 80/443 para el proxy inverso, salida HTTPS solo si se va a usar el
Proveedor real, y un usuario con acceso al volumen del proyecto.

1. **Copiar el repositorio** al servidor (clon o copia del árbol en la versión
   aprobada) y entrar al directorio del repo.
2. **Configurar variables no secretas** en un archivo `.env` del proyecto
   Compose (Compose lee `.env`; `.env.local` lo lee la app si el archivo está
   dentro de la app, no se monta por defecto). Para la demo alcanza con los
   defaults del compose. Si se cambia algo, revisar la tabla de variables.
3. **Construir y levantar** con `docker compose up --build -d`; esperar a que
   `docker compose ps` muestre `healthy` y verificar
   `curl -fsS http://127.0.0.1:8000/api/health` y `/api/ready`.
4. **Sembrar la demo** (síntética): `docker compose run --rm app docagent seed`
   o `docker compose exec app docagent seed`; confirmar que los cuatro Legajos
   semilla aparecen en `GET /api/legajos` y que los fixtures quedaron en
   `/app/var/datos/demo/`.
5. **Ejecutar el smoke E2E** sin clave desde un host con Python ≥ 3.12 y
   `httpx` (o el `.venv` del repo):
   `.venv/bin/python scripts/smoke_e2e.py --url http://127.0.0.1:8000`.
6. **Poner un proxy inverso con TLS** (por ejemplo Caddy o Nginx) delante del
   puerto 8000 y **restringir el acceso** (VPN, allowlist o Basic Auth en el
   proxy) mientras no exista autenticación real en la app. No publicar el
   puerto 8000 directamente a Internet en modo demo.
7. **Programar backups** del volumen (`docagent_docagent_var`) según «Backup y
   restore», con copia fuera del servidor y una prueba de restore periódica.
8. **Configurar monitoreo** de `/api/health`, `/api/ready` y del estado del
   contenedor/volumen; revisar logs JSON y alertas de disco.
9. **Actualizaciones:** bajar la versión aprobada, reconstruir con
   `docker compose build`, detener/levantar con `docker compose up -d`
   (las migraciones pendientes se aplican al arrancar; las ya aplicadas no se
   editan). Antes de actualizar, hacer backup. Rollback: volver al commit/tag
   anterior, reconstruir y, si la migración nueva es incompatible, restaurar el
   backup del volumen.
10. **Solo cuando la checklist de activación esté completa y aprobada por el
    owner**, evaluar el Proveedor real y el retiro de las restricciones de
    acceso. Nada de esto último forma parte de Fase B.

### Checklist de activación (paso humano — NO ejecutada)

Marcar solo cuando el owner lo apruebe y ejecute; en Fase B todo queda
pendiente:

- [ ] **Servidor:** provisionar y contratar el servidor/VM (decisión y costo
  humano; no contratado en Fase B).
- [ ] **Dominio y HTTPS:** registrar/apuntar dominio, emitir certificado TLS y
  configurar el proxy inverso (Caddy/Nginx) con renovación automática.
- [ ] **Restricción de acceso:** mientras no haya autenticación real, limitar
  el acceso por VPN/allowlist/Basic Auth en el proxy o mantener la instancia
  en red privada.
- [ ] **Secretos:** gestionar `OPENCODE_API_KEY` solo por entorno o
  `.env.local` con permisos restringidos; nunca commitearla ni loguearla;
  definir rotación y dueño del secreto.
- [ ] **Proveedor real:** definir `OPENCODE_API_KEY` y cambiar
  `DOCAGENT_PROVEEDOR=opencode-go` (mantener `OPENCODE_GO_BASE_URL` en el
  endpoint Go), revisar modelos y tabla de precios, y ejecutar la corrida real
  de evaluación (ticket 12) antes de usar el Proveedor real en producción.
- [ ] **Presupuestos:** validar `DOCAGENT_PRESUPUESTO_USD_CORRIDA` y
  `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (por defecto son cotas de demo) y acordar
  quién monitorea el gasto.
- [ ] **Reglas y límites de negocio:** revisar factor de ingreso, antigüedad
  del recibo, tolerancia y `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` con el owner
  (los defaults son de demo, ADR 0011).
- [ ] **Datos y privacidad:** decisión explícita del owner sobre datos reales
  (hoy prohibidos: solo datos sintéticos); si se habilita un piloto real, exige
  análisis de privacidad, autenticación/roles y política de retención/borrado
  (ADR 0005).
- [ ] **Backups:** configurar backup programado fuera del servidor y probar un
  restore completo con verificación de integridad de Auditoría.
- [ ] **Monitoreo:** alertas de `/api/health`, `/api/ready`, contenedor
  `unhealthy`, errores 5xx, `auditoria/integridad` inválida y uso de disco.
- [ ] **Autenticación real:** hoy no existe (un solo Operador por
  `DOCAGENT_OPERADOR`); decidir si se implementa antes de exponer la app.
- [ ] **P6 (PostgreSQL + modo durable/worker + OTel):** decidir si el deploy
  final espera a P6 (tickets 16–22, ADRs 0012–0016) o si se acepta la limitación
  de SQLite + ejecución en proceso de P3.
- [ ] **Cierre operativo:** responsable de guardia, retención de logs,
  procedimiento de incidentes y comunicación de que el contrato generado es
  una demostración sin validez legal.

## Limitaciones del modo demo

- **Sin autenticación real:** un único Operador configurado por
  `DOCAGENT_OPERADOR` (por defecto `operador-demo`) firma y figura en todas las
  resoluciones, aprobaciones, rechazos y contratos. Cualquier persona que
  alcance la UI/API actúa como ese Operador. No hay login, sesiones, roles ni
  separación de funciones. No exponer a Internet sin protección adicional.
- **Solo datos sintéticos:** la UI muestra el aviso «Solo datos sintéticos. No
  cargar documentos reales» y el Operador activo; el repo, los tests, el
  dataset y la demo usan exclusivamente datos ficticios con la leyenda
  «MUESTRA SINTÉTICA — SIN VALIDEZ». No cargar documentos de personas reales
  (ADR 0005). El contrato generado lleva «DOCUMENTO DE DEMOSTRACIÓN — SIN
  VALIDEZ LEGAL».
- **Modo sin clave:** por defecto `DOCAGENT_PROVEEDOR=falso` y
  `DOCAGENT_OCR=falso` responden desde los fixtures que escribe
  `docagent seed` (deterministas, costo 0, sin red). Un Documento sin fixture
  falla con `fixture_ausente` y deja el Legajo en `error_procesamiento`; el
  seed cubre todos los documentos de los legajos `dev` del dataset. Los
  fixtures de `dev-002` y `dev-003` alteran a propósito `ingreso_neto` del
  recibo (+2 %) para demostrar la discrepancia de fuentes; `dev-003` es el que
  sube el smoke con discrepancia y `dev-004` el limpio.
- **OCR real y LibreOffice:** aunque la imagen los incluye y los tests de
  integración los ejercitan, el compose de demo usa el OCR falso por fixtures.
  Activar `DOCAGENT_OCR=tesseract` es cambiar una variable; el recibo
  multicolumna puede mezclar columnas con Tesseract real y abrir Excepciones
  de confianza (comportamiento esperado, no un error de datos).
- **SQLite y proceso único:** sin alta disponibilidad, sin réplica ni
  failover; un solo escritor a la vez en SQLite; el pipeline corre dentro del
  proceso de la app y no hay cola durable, reintentos automáticos de errores
  transitorios ni recuperación automática tras reinicio (se reanuda con
  `POST /api/legajos/{id}/procesar` si el Legajo quedó en proceso/error). La
  Generación usa LibreOffice en el mismo contenedor.
- **Contenido de los logs:** Uvicorn conserva sus líneas en texto; la app
  loguea JSON sin valores de campos personales ni claves. No asumir cifrado en
  reposo del volumen: el disco del servidor debe estar protegido por el
  proveedor/OS.
- **Sin deploy real:** este repo no contrata servicios ni activa credenciales;
  los pasos de servidor, dominio, TLS y backups son responsabilidad humana.

## Relación con P6 (tickets 16–22, ADRs 0012–0016)

P3 (este repo, tickets 01–15) deja la base de dominio y el contrato para
que P6 agregue el modo durable sin reescribir el dominio:

- **Hoy (P3 v1):** SQLite en archivo con `DOCAGENT_DB_URL` (único backend
  aceptado por `Settings` en v1), pipeline en proceso, aprobación humana como
  estado persistido, Generación idempotente y Auditoría append-only con cadena
  de hashes. El `docker compose` de este repo es la demo de un solo servicio
  `app`.
- **P6 (NO implementado en Fase B):** modo durable con PostgreSQL como almacén
  único, worker propio con cola `FOR UPDATE SKIP LOCKED`, arriendo con
  heartbeat y fencing, aprobación humana persistida sin worker retenido,
  presupuesto con reservas conservadoras, reintentos con backoff y contexto
  OTel persistido por intento. El compose final con PostgreSQL + `api` +
  `worker` (y OTel opcional) se cierra en los tickets **16–22** (ADR 0012 a
  0016) sobre este repo. Hasta entonces, el presente runbook describe
  únicamente el despliegue deploy-ready de P3 sobre SQLite.

## Demo local y en Docker (comandos verificados en Windows sin `make`)

Requisitos: Docker Desktop con Compose v2. Para el smoke desde el host, Python
≥ 3.12 con las dependencias instaladas (`.venv` del repo). En PowerShell:

```powershell
# 1. Construir y levantar el servicio app (puerto 8000)
docker compose up --build -d
docker compose ps
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready

# 2. Sembrar la demo dentro del contenedor (idempotente)
docker compose exec app docagent seed
#    alternativa sin contenedor corriendo:
docker compose run --rm app docagent seed

# 3. Abrir la UI y ver la Bandeja de excepciones
Start-Process http://localhost:8000/

# 4. Smoke E2E sin clave contra el stack (desde la raíz del repo)
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000

# 5. Detener conservando el volumen, o resetear la demo por completo
docker compose down
docker compose down -v
```

Con `make` (Linux/macOS/WSL o Windows con `make`):

```bash
make up       # docker compose up --build -d
make seed     # docker compose run --rm app docagent seed
make smoke    # .venv/bin/python scripts/smoke_e2e.py --url http://localhost:8000
make demo     # up + seed
make down     # docker compose down
make test
make lint
```

Seed local (sin Docker, base SQLite y directorio de datos locales; por ejemplo
desde PowerShell):

```powershell
$env:DOCAGENT_DB_URL = "sqlite:///./var/docagent.db"
$env:DOCAGENT_DATA_DIR = "./var/datos"
$env:DOCAGENT_PROVEEDOR = "falso"
$env:DOCAGENT_OCR = "falso"
$env:DOCAGENT_FIXTURES_FALSO = "./var/datos/demo/fixtures_falso.json"
$env:DOCAGENT_FIXTURES_OCR = "./var/datos/demo/fixtures_ocr.json"
.\.venv\Scripts\python -m docagent seed --dataset data/sintetico/v1
.\.venv\Scripts\python -m docagent serve --host 127.0.0.1 --port 8000
```

Legajos semilla (ids deterministas, idempotentes) y estado esperado:

| Legajo | Origen | Estado | Excepciones abiertas |
|---|---|---|---|
| `demo-limpio` | `dev-001` | `listo_para_aprobacion` | 0 |
| `demo-discrepancia` | `dev-002` (+2 % en `ingreso_neto` del Proveedor) | `requiere_revision` | 1: `R10_confianza_minima` (`discrepancia_fuentes`) |
| `demo-regla-negocio` | `dev-019` (Ground truth con `R02`, `R04`, `R05`) | `requiere_revision` | 3 |
| `demo-documento-otro` | `dev-017` (Ground truth con `C03`, `R04`, `R05`, `R07`) | `requiere_revision` | 4 |

El seed escribe los fixtures en `DOCAGENT_FIXTURES_FALSO`/`DOCAGENT_FIXTURES_OCR`
si están definidas o, por defecto, en
`<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json` y `fixtures_ocr.json`. Formato en
[`.env.example`](../.env.example): `fixtures_falso.json` es
`{sha256: {clasificacion: {tipo, calidad, confianza}, extraccion?: {campos: {campo:
{valor, evidencia: {pagina, fragmento}}}}}}`; `fixtures_ocr.json` es
`{sha256: {paginas: [{numero, texto, ancho, alto}]}}`. Un archivo ausente se
trata como fixtures vacíos y se recarga apenas aparece o cambia (mtime/tamaño),
por eso `docker compose up -d` seguido de `docagent seed` no requiere reiniciar
la app.

## Pruebas reales dentro de Docker

Los tests de integración marcados `integracion` pueden correrse desde el host
(ellos mismos lanzan `docker run` con la imagen `docagent:local`) o directamente
dentro de la imagen (sin docker-in-docker), con Tesseract y LibreOffice reales.
El camino por defecto (`pytest` / `make test`) los excluye junto con los marcados
`real`; el smoke real pago además de `OPENCODE_API_KEY` exige
`DOCAGENT_RUN_REAL=1`:

```powershell
# Desde el host (requiere imagen construida)
.\.venv\Scripts\python -m pytest -m integracion tests/test_ocr_tesseract_integracion.py tests/test_contrato_integracion.py tests/test_pipeline_ocr_real_integracion.py

# Dentro de la imagen (montando tests, golden y dataset)
docker compose run --rm -e DOCAGENT_EJECUCION_EN_CONTENEDOR=1 `
  -v "${PWD}/tests:/app/tests:ro" -v "${PWD}/tests/golden:/golden:ro" -v "${PWD}/data:/data:ro" `
  --entrypoint python app -m pytest -q -m integracion `
  tests/test_ocr_tesseract_integracion.py tests/test_contrato_integracion.py tests/test_pipeline_ocr_real_integracion.py
```

- `test_ocr_tesseract_integracion.py`: Tesseract real extrae texto de DNI
  (frente y dorso) y contrato sintéticos y los parsers coinciden con el Ground
  truth (15/15 campos).
- `test_contrato_integracion.py`: LibreOffice headless convierte el DOCX del
  snapshot sintético a PDF y el texto normalizado de DOCX y PDF coincide con el
  golden `tests/golden/contrato_locacion_v1.txt`.
- `test_pipeline_ocr_real_integracion.py`: pipeline completo con
  `ProveedorFalso` (fixtures del Ground truth) y `TesseractOcr` real sobre
  `dev-004`: termina `listo_para_aprobacion` con 21 campos en Confianza alta y
  Auditoría íntegra.

## Referencias

- Especificación: [`.scratch/docagent/spec.md`](../.scratch/docagent/spec.md)
  («Demo y despliegue», «Preparación para P6»).
- Ticket: [`.scratch/docagent/issues/13-demo-compose-runbook-deploy.md`](../.scratch/docagent/issues/13-demo-compose-runbook-deploy.md).
- ADRs: [`docs/adr/`](adr/), en particular 0005 (solo datos sintéticos y
  redacción de PII), 0007 (SQLite demo portable a PostgreSQL), 0009 (Proveedor
  compatible OpenAI), 0011 (reglas configurables con defaults de demo), 0008
  (Auditoría append-only), 0012–0016 (P6, no implementados en P3).
- Configuración de ejemplo: [`.env.example`](../.env.example).
- README del repo: [`README.md`](../README.md).
