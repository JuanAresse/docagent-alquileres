# 14: Cierre documental: README con resultados, guion del video de 3 min, ADRs y checklist del Anexo A

**What to build:** El repo queda presentable como pieza de portafolio: README en español con resumen en inglés que abre con qué es, tabla de resultados medidos (condiciones y N, separando corrida determinista y real o su estado pendiente), límites y «qué no prueba», diagrama, quickstart, enlaces a evaluación, dataset, ADRs y licencia; guion completo del video de 3 minutos (legajo → excepción → corrección → contrato → cómo se mide) con la demo reproducible y el estado de grabación explícito; ADRs actualizados si la implementación cambió decisiones; checklist del Anexo A del research verificada ítem por ítem. Contexto: `.scratch/docagent/spec.md`, `../research/portafolio-ai-engineer.md` (sección 6, Ficha 3, Anexo A) y ADR 0004 del hub.

**Blocked by:** 12, 13

**Status:** ready-for-agent

- [x] README (ES + resumen EN) con: qué es y para quién en dos líneas; tabla de resultados arriba tomada de `docs/evaluacion-docagent.md` con condiciones y N (determinista y real claramente separadas; si la real está pendiente, se dice); sección «Cómo se evalúa (y qué no prueba)» con grader determinístico, dataset sintético, N = 30 y límites; diagrama Mermaid de arquitectura; decisiones con enlaces a ADRs; quickstart verificable en 5–10 minutos (`docker compose up`, `make seed`, `make eval`); tests/CI; dataset y licencia MIT.
- [x] Guion del video de 3 minutos según la plantilla del research (problema y para quién → qué es → demo: cargar, procesar, excepción con evidencia, corrección, aprobación, contrato → cómo se mide con números en pantalla → decisión clave y trade-off → límites y próximos pasos), con comandos y pasos exactos. El ítem del Anexo A solo se declara cumplido si hay video grabado (archivo o URL enlazado en el README); si el owner no lo grabó ni autorizó una grabación automática, el guion queda con estado explícito «video pendiente de decisión/grabación del owner» y el informe de cierre lo lista como decisión pendiente, sin dar el ítem por cumplido.
- [x] Video de 3 min producido por el agente y aprobado por el owner el 27/12/2026 (`docs/demo/docagent-demo-3min.mp4`, 2:58,30; SRT ES/EN y portada en `docs/demo/`).
- [x] Checklist del Anexo A (DocAgent v1) verificada ítem por ítem con evidencia enlazada (dataset y generador, extracción con evidencia + verificación cruzada + HITL + generación + auditoría, evals de campos/clasificación/consistencia/straight-through/costo-latencia y análisis de fallas, video, README con resultados, ADRs de HITL y privacidad, licencia).
- [x] ADRs 0001–0011 revisados contra la implementación final: si una decisión cambió, se escribe el ADR nuevo o actualizado según el formato (sin dejar decisiones obsoletas); se verifica que existan ADRs de HITL/sin aprobación automática, privacidad, cross-check OCR, Pydantic, P6 y generación desde snapshot.
- [x] Todos los enlaces internos y comandos del README funcionan desde un clon limpio; sin claves, rutas locales de la máquina del autor ni PII real; números del README coinciden con el reporte (test o revisión que lo verifique).
- [x] Si el owner aprobó crear el repo público en Fase B: `origin` apuntando a `JuanAresse/docagent-alquileres` (o el nombre que decida), rama `main` con el historial de commits y CI en verde tras el push con `/code-review` aprobado. Sin push directo a `main` sin revisión y sin force-push.

## Comments

### 2026-12-22 — Implementación (Fase B)

Cerrado en la rama `ticket/14-cierre-doc` (basada en `feat/docagent-v1`, con tickets 01–13 mergeados). No hubo cambios de código de producto ni de tests existentes; solo documentación y verificación.

Commits:

- `0cd02f79ffac7a1015df1ed559e48bf134b522b8` — `docs: cierre documental con README, guion de video, Anexo A y ADRs revisados` (`README.md`, `README.en.md`, `docs/guia-tecnica.md`, `docs/guion-video.md`, `docs/verificacion-anexo-a.md`, ADRs 0003/0004/0007/0009/0010/0011 actualizados, ADRs 0017–0018 nuevos y `tests/test_documentacion.py`).
- Commit de cierre de este ticket (solo actualiza `.scratch/docagent/issues/14-cierre-readme-video-adrs.md`).

#### Qué se hizo

- **README principal reescrito y conciso (310 líneas, español):** abre con qué es/para quién, estado v1/Fase B, licencia MIT, badge CI de `JuanAresse/docagent-alquileres`, enlaces a demo/quickstart, resultados, reporte, guía y ADRs; aviso visible de solo datos sintéticos y **video pendiente de decisión/grabación del owner**; tabla «Qué es / Evidencia / Stack»; **Resultados medidos arriba** con la corrida real OpenCode Go `deepseek-v4.1-flash` y la determinista `ProveedorFalso`/`OcrFalso` separadas, N, IC 95 % Wilson, condiciones (fechas, commits, hash de manifiesto, modelo, presupuesto, semilla/tasas del simulador) y límites en la primera pantalla; sección «Cómo se evalúa (y qué no prueba)» (dataset `sintetico-v1` 50 Legajos/20 dev/30 eval, generador abierto y determinista, manifiesto/hash, cero PII, graders determinísticos con Verificador `reglas@1` y oráculo sobre Ground truth, `simulador@1`, Wilson 95 %, qué no prueba); quickstart verificable en 5–10 min con `docker compose up --build -d`, `docker compose exec app docagent seed`/`run --rm`, URL `http://localhost:8000`, recorrido de `demo-discrepancia` (candidatos `proveedor: 2092428.00`/`ocr: 2051400.00` → `Asignar valor` → `Aprobar Legajo` → `Generar contrato` → descargas), reset `docker compose down -v`, smoke `scripts/smoke_e2e.py`, equivalentes PowerShell sin `make`, `make eval` / `docagent eval --proveedor falso --split eval`, `make eval-real`/`docker run` con `OPENCODE_API_KEY`, tests/lint/CI; diagrama Mermaid actualizado (Recepción → Clasificación → Extracción con Proveedor+OCR+Cruce/Confianza+caché → Verificación `reglas@1` → HITL → Snapshot → Generación DOCX/PDF → Auditoría; SQLite, Docker Compose, Tesseract, LibreOffice, Proveedor real/Falso); 6 bullets de decisiones enlazando ADRs 0001–0018; dataset, limitaciones/próximos pasos (video pendiente, post ticket 15, P6 tickets 16–22, piloto real fuera de v1), documentación, estructura y licencia MIT.
- **Detalle técnico movido a `docs/guia-tecnica.md`:** 2.034 líneas con el contenido técnico acumulado de tickets 01–13 antes en el README; enlaces relativos ajustados (`../` para raíz, `despliegue.md`/`adr/`/`evaluacion-docagent.md` dentro de `docs/`) y ruta local del autor en el ejemplo de `docker run` reemplazada por `..\.env.local`.
- **Resumen en inglés:** `README.en.md` (383 palabras, enlazado desde el README y la guía): qué es, resultados clave reales/deterministas, demo/eval sin clave, límites (sin aprobación automática, SQLite en proceso, sin P6, video pendiente) y links.
- **Guion del video de 3 min (`docs/guion-video.md`):** escaleta 0:00–3:00 según el research (0:00–0:15 problema/público; 0:15–0:25 qué es/arquitectura; 0:25–1:50 demo real con `demo-discrepancia` de `dev-002`, evidencia y candidatos, corrección, aprobación, snapshot, contrato y descargas; 1:50–2:20 números reales/deterministas en pantalla; 2:20–2:40 decisión sin aprobación automática + Confianza por cruce y trade-off; 2:40–3:00 límites y próximos pasos), comandos y clics exactos, formato sugerido (MP4 1080p/30fps, subtítulos ES/EN) y estado explícito **VIDEO PENDIENTE DE DECISIÓN/GRABACIÓN DEL OWNER**; no hay video grabado ni URL.
- **Verificación del Anexo A (`docs/verificacion-anexo-a.md`):** checklist ítem por ítem con evidencia enlazada (código, tests, reporte/JSON, tickets); el ítem de video queda `[ ]` pendiente del owner y el resto `[x]`; criterio de terminado del research (README con resultados, ADRs, licencia, video) y artefactos de Ficha 3 (dataset/generador, reporte, ADRs, diagrama; **post pendiente del ticket 15**); revisión de ADRs 0001–0018 contra la implementación; sección «Decisiones pendientes del owner» (video; publicación del post 15 y del repo ya creado —`origin` configurado, push/`main`/`/code-review`/CI remota pendientes—; valores de reglas para cliente real; `OPENCODE_API_KEY` disponible pero activación/deploy real humana; PostgreSQL/compose final al integrar P6; datos reales/pilotos fuera de v1; autenticación/exposición; nota de consumo real del Proveedor **USD 0.14824034 ≈ USD 0.1482 ≤ tope USD 2.00**).
- **ADRs revisados contra el código/tests finales:** 0001, 0002, 0005, 0006, 0008 verificados sin cambios; actualizaciones mínimas de redacción/alineación en 0003 (campo ausente sin Confianza `campo_ausente`; reglas de confianza implementadas), 0004 (hasta 2 reintentos fijos de JSON, no configurables), 0007 (v1 solo acepta `sqlite:///`; PostgreSQL es P6/ADR 0012), 0009 (`x-opencode-session`, reintentos de JSON agregados en un `UsoProveedor`, sin reintento de transitorios, presupuesto secuencial, `usage.opencode`/costos), 0010 (triggers de inmutabilidad, escritura atómica/compensación, `dato_requerido_faltante`/`valor_en_conflicto`, `ConvertidorPdfFalso` en tests) y 0011 (`ConfigReglas`/`Settings`, defaults 3/60/0.05/20 MB/3.00/0.25 USD; formatos PDF/PNG/JPG fijos en v1). Se verificó que 0012–0016 siguen siendo P6 aceptados en Fase A y **no implementados** (sin renumerar). Se agregaron ADRs 0017 (simulador sembrado + oráculo sobre Ground truth + `OcrFalso` sin perturbaciones en la corrida real) y 0018 (fixtures JSON derivados del Ground truth, seed idempotente de 4 Legajos, recarga en caliente, smoke E2E).

#### Verificación de números (contra `docs/evaluacion-docagent.md` y JSON crudos)

- **Real (`docs/eval/real-opencode.json`, 30/30 Legajos, commit `9e536722`, 2026-12-22T03:17:07Z, modelo `deepseek-v4.1-flash`):** extracción 579/582 = 99.5 % (IC 95 % 98.5–99.8 %); tipo 122/122 = 100.0 % (96.9–100.0 %); calidad 115/122 = 94.3 % (88.6–97.2 %); detección TP=112, FP=29, FN=1 → P 112/141 = 79.4 % (72.0–85.3 %), R 112/113 = 99.1 % (95.2–99.8 %), instancias 86/87 = 98.9 %; straight-through 0/30 = 0.0 % (0.0–11.4 %), `requiere_revision` 30/30, fugas 0/20 = 0.0 % (0.0–16.1 %), 0 contratos evaluados (N=0); costo USD 0.14770694 (reporte USD 0.1477; allowance USD 0.17724725); tokens 281.823/83.303; 237 llamadas HTTP vs 234 filas `uso_proveedor` (3 reintentos de JSON); latencia pared p50/p95 29.411,0/39.140,4 ms y Proveedor 25.950,0/35.850,7 ms; matriz de calidad con 7 errores del modelo; 29 FP de `R10`, 1 FN `C02` en `eval-029`.
- **Determinista (`docs/eval/determinista.json`, 30 Legajos, commit `df138c29`, 2026-12-22T02:32:44Z, semilla `20261222`, tasas 5 %):** extracción 542/582 = 93.1 % (90.8–94.9 %); tipo 120/122 = 98.4 % (94.2–99.5 %); calidad 118/122 = 96.7 % (91.9–98.7 %); detección TP=113, FP=42, FN=0 → P 113/155 = 72.9 % (65.4–79.3 %), R 113/113 = 100.0 % (96.7–100.0 %), instancias 87/87 = 100.0 %; straight-through 2/30 = 6.7 % (1.8–21.3 %), `requiere_revision` 28/30 = 93.3 %, fugas 0/20; contrato: 2 evaluados (`eval-003`, `eval-007`), exact-match 0/2 = 0.0 % (0.0–65.8 %), marcadores 24/26 = 92.3 % (75.9–97.9 %); costo USD 0.00/0 tokens; latencia pared p50/p95 697.1/1010.8 ms.
- **Test automático:** `tests/test_documentacion.py` verifica que todos los enlaces relativos de README/README.en/guion/Anexo A/guía técnica existen, que no hay rutas locales del autor, que cada cifra de las tablas de resultados del README aparece en el reporte (y claves contra los crudos), que los ADRs no tienen huecos/duplicados y sus enlaces existen, y que el video sigue declarado pendiente sin prometer archivo/URL.

#### Evidencia real (Windows PowerShell, Python 3.13.0 en `.venv` del worktree, 2026-12-22)

- `.\.venv\Scripts\python -m pytest -q -m "not integracion"` → **`636 passed, 1 skipped, 3 deselected, 1 warning in 262.53s`** (los 633 tests previos + skip se mantienen; se suman 6 tests nuevos en `tests/test_documentacion.py`; el skip es `test_proveedor_opencode_real.py` sin `OPENCODE_API_KEY` en el entorno y los 3 deseleccionados son los de integración Docker).
- `.\.venv\Scripts\python -m pytest -q tests/test_documentacion.py tests/test_evals_cli.py` → **`13 passed, 1 warning in 13.35s`** (verificación posterior a los últimos ajustes del README).
- `.\.venv\Scripts\ruff check .` → **`All checks passed!`**
- `.\.venv\Scripts\mypy` → **`Success: no issues found in 92 source files`** (sin cambios de código productivo).

#### Pendientes / notas

- **Video:** guion completo en `docs/guion-video.md`; sigue **pendiente de decisión/grabación del owner** y el ítem del Anexo A queda `[ ]`.
- **Checkbox final del ticket (repo público):** `origin` ya apunta a `https://github.com/JuanAresse/docagent-alquileres.git`, pero este worktree no hizo push, no abrió red, no tocó `main` ni ejecutó `/code-review`/CI remota; queda `[ ]` para el cierre humano. El post es del ticket 15 y no se escribió.
- **Decisiones pendientes del owner:** video; publicación del post 15 y del repo ya creado; valores de reglas para un cliente real; activación/deploy real con `OPENCODE_API_KEY` (consumo real actual USD 0.14824034 ≤ tope USD 2.00); PostgreSQL/compose final al integrar P6 (tickets 16–22); datos reales/pilotos y autenticación fuera de v1.

#### 2026-12-22 — Cierre del checkbox de repo/CI (orquestador P3)

- `/code-review` (Standards + Spec) ejecutado sobre `feat/docagent-v1` con punto fijo `main`; informe y resolución en `docs/code-review-fase-b.md`, fixes en `b334faf` (rama `fix/code-review`, merge `87b7d6e`), corrida real r2 registrada en `docs/eval/real-opencode.json` y ticket 12.
- `main` mergeada con `--no-ff` (`0cc8cc0`) y pusheada a `origin` (`https://github.com/JuanAresse/docagent-alquileres`); `feat/docagent-v1` en `87b7d6e`. Sin force-push.
- CI de GitHub Actions en verde en `main`: run `50984422914` (push `0cc8cc0`, 2026-12-22T05:49:20Z, 1m29s, conclusion `success`: ruff, mypy, pytest determinista 653 passed / 4 deselected). `feat/docagent-v1`: run `50984423103` `success`.
- Con esto los 6 checkboxes del ticket 14 quedan `[x]`; siguen pendientes del owner el video (ítem `[ ]` del Anexo A), la publicación/difusión del post/repo y la activación/deploy.

### 2026-12-24 — Ticket abierto: video pendiente de producción/aprobación

Se restaura el estado `ready-for-agent`: README, ADRs y el guion de 3 minutos
están listos (con los comandos del guion corregidos para usar el servicio
`api` del compose por defecto, `docker compose exec api docagent seed`), pero
el video sigue pendiente de producción por el agente (pedido por el owner el
22/12/2026) y de aprobación del owner al recibirlo. No hay video grabado y el
ítem del Anexo A sigue `[ ]`; el ticket no se cierra hasta que el video exista
y sea aprobado. Se mantienen `[x]` los criterios de README/ADRs/guion y se
agrega el criterio explícito `[ ]` «Video de 3 min producido por el agente y
aprobado por el owner (pendiente al 24/12/2026)».

### 2026-12-27 - Video producido, aprobado por el owner y sincronizado

El agente produjo el video de 3 minutos (`docs/demo/docagent-demo-3min.mp4`, 2:58,30, 1920×1080, 30 fps, H.264/AAC; subtítulos ES incrustados + `docagent-demo-3min.srt` y `docagent-demo-3min.en.srt`; portada `docagent-demo-3min-poster.png`) y el owner lo aprobó el 27/12/2026. Se actualizaron `README.md`, `README.en.md`, `docs/guion-video.md`, `docs/demo-p6.md`, `docs/verificacion-anexo-a.md`, este ticket y `tests/test_documentacion.py`; el ítem del Anexo A queda `[x]`. Sin publicación ni difusión fuera del repo.
