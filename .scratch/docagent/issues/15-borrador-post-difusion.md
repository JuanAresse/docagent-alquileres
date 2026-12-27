# 15: Borrador del post/write-up y resumen para difusión (publicación pendiente de OK del owner)

**What to build:** Un borrador de write-up en español (800–1.500 palabras) que cuente el problema y las decisiones del proyecto —de OCR + formularios a un pipeline agéntico con verificación determinística y revisión humana— con los números reales del reporte de evaluación (o su estado pendiente), un hallazgo incómodo o límite y qué se haría distinto, más un resumen en inglés para difusión. Se apoya en la experiencia de dominio de Padilla/Nillo sin revelar datos de clientes. El borrador queda en el repo; publicarlo o anunciarlo requiere OK del owner (ADR 0004 del hub) y no se hace en este ticket. Contexto: `.scratch/docagent/spec.md`, `../research/portafolio-ai-engineer.md` (Ficha 3 — artefactos; sección 6.5) y `docs/evaluacion-docagent.md`.

**Blocked by:** 14

**Status:** resolved

- [x] Borrador en español (800–1.500 palabras) con: problema y para quién; qué se delegó al modelo y qué no (cruce OCR, reglas determinísticas, sin aprobación automática); cómo se mide (dataset sintético, N, intervalos de confianza y condiciones reales del reporte); una decisión difícil o hallazgo incómodo (por ejemplo, por qué la confianza no es la del modelo o por qué un legajo sin excepciones no se aprueba solo); límites y qué haría distinto; sin datos de clientes ni PII.
- [x] Resumen en inglés (150–200 palabras) para difusión, en el mismo documento o en un archivo hermano enlazado.
- [x] Todos los números del post coinciden con `docs/evaluacion-docagent.md`; si la corrida real está pendiente de clave OpenCode Go, el post no presenta números simulados como si fueran medidos con un modelo real.
- [x] Estado de publicación explícito («borrador; publicar requiere OK del owner»), con 2–3 títulos alternativos y canales propuestos (por ejemplo, LinkedIn y Dev.to); ningún envío, anuncio ni publicación se ejecuta en este ticket.
- [x] Enlaces internos al README, al reporte de evaluación y a los ADRs relevantes; revisión de consistencia con el glosario (sin sinónimos que el glosario evita).

## Comments

### 2026-12-22 — Implementación (Fase B)

Cerrado en la rama `ticket/15-post` (basada en `feat/docagent-v1`, con tickets 01–14 mergeados). Solo documentación y tests de documentación; sin cambios de código de producto, sin tocar tickets 16–22, sin publicar, sin abrir PRs ni anuncios, y sin tocar el hub.

Commits:

- `86ffe29d9bb2ca51f7082df367f6a28815fe3b81` — `docs: borrador del post, resumen EN y verificacion de numeros (ticket 15)` (`docs/post.md`, `docs/post.en.md`, `README.md`, `docs/verificacion-anexo-a.md`, `tests/test_documentacion.py`).
- Commit de cierre de este ticket (solo actualiza `.scratch/docagent/issues/15-borrador-post-difusion.md`).

#### Qué se hizo

- **`docs/post.md` (español, primera persona):** estado visible arriba y en `## Notas de publicación`: «Borrador — publicar requiere OK del owner (ADR 0004 del hub); no publicado». Secciones: problema y para quién (inmobiliarias, gestorías y equipos documentales; experiencia previa en automatización documental inmobiliaria mencionada de forma genérica, sin nombres de clientes ni PII); qué se delegó al Proveedor multimodal (OpenCode Go, `deepseek-v4.1-flash`) y qué no (Cruce OCR + Tesseract/`OcrFalso`, Confianza derivada, Verificación determinística `reglas@1`, HITL sin aprobación automática, waiver no admitido para `R01`/`R10`/`R11`, Snapshot aprobado inmutable, Generación solo desde el Snapshot, Auditoría append-only con ancla); cómo se midió (Dataset sintético `sintetico-v1`, 50 Legajos: 20 `dev` + 30 `eval`, 122 Documentos y 582 Campos extraídos esperados en `eval`, dos corridas del 22/12/2026 con N e IC 95 % Wilson); hallazgo incómodo; decisiones difíciles y trade-offs; límites honestos y qué haría distinto. Sin afirmar video grabado, usuarios reales, deploy público ni publicación; el video queda fuera del post.
- **Hallazgo incómodo elegido (verificable en el reporte):** en la corrida real el modelo acertó 99.5 % de Campos extraídos y 100.0 % de tipos, pero la Tasa straight-through fue 0/30, los 30/30 Legajos quedaron en `requiere_revision` (141 Excepciones abiertas; media 4.7, mediana 4.5, máximo 12), la calidad cayó a 94.3 % y los 29 falsos positivos fueron todos de `R10_confianza_minima`. El post explica que `R10` no tiene positivos del oráculo por construcción (el oráculo asume Confianza alta sobre el Ground truth) y que la Confianza derivada y la revisión humana son el cuello de botella, no la Extracción.
- **Trade-offs desarrollados:** por qué no auto-aprobar (umbral sobre Confianza sería falsa garantía), por qué el waiver no aplica a `R01`/`R10`/`R11`, por qué el presupuesto v1 se controla secuencialmente sin reservas (tope USD 2 de corrida / USD 0.25 por Legajo; gasto real USD 0.1477) y qué falta para P6 (reservas atómicas, PostgreSQL, cola durable, fencing, OTel; ADRs 0012–0016 no implementados), y por qué `OcrFalso` derivado del Ground truth sin ruido es un límite (no mide Tesseract real ni Documentos reales; PDF con `ConvertidorPdfFalso`).
- **`docs/post.en.md` (inglés):** resumen de difusión con hook, qué se construyó, números reales con condiciones (N=30 en `eval`, 582 campos esperados, una corrida, un modelo, sin holdout ciego, `OcrFalso` sin ruido), lección principal, límites, estado borrador y link `https://github.com/JuanAresse/docagent-alquileres`. Enlazado desde `docs/post.md` y `README.md`.
- **`## Notas de publicación` en `docs/post.md`:** estado explícito de borrador/no publicado; 3 títulos alternativos; resumen/excerpt; canales propuestos (LinkedIn y Dev.to; boletín opcional) sin ejecutar; 3 sugerencias de imagen/diagrama sin generar; enlaces internos a README, reporte de evaluación, dataset, `docs/post.en.md` y ADRs 0002, 0003, 0005, 0008, 0009, 0010, 0011, 0017 y 0012–0016 (P6).
- **`README.md`:** «Próximos pasos» y «Documentación y estructura» enlazan `docs/post.md` y `docs/post.en.md` como borrador con publicación pendiente de OK del owner; se mantiene en 312 líneas (límite del test: 200–320) y sin tocar resultados ni el texto de video pendiente.
- **`docs/verificacion-anexo-a.md`:** fila del post en Artefactos de Ficha 3 actualizada a «Borrador listo…; publicación pendiente de OK del owner (ADR 0004 del hub); no publicado ni anunciado», con la fila de publicación en `[ ]`; se actualizó la decisión pendiente del owner y la nota final sin declarar publicado nada.
- **Verificación en `tests/test_documentacion.py`:** se agregaron `docs/post.md` y `docs/post.en.md` a `DOCS_PRINCIPALES` (enlaces relativos y rutas locales) y 2 tests nuevos: (1) rango de palabras, estado borrador/no publicado, 3 títulos alternativos, canales, sugerencias de imagen, términos mínimos del write-up y ausencia de nombres de clientes; (2) números clave del post presentes en el reporte y en los JSON crudos (`real-opencode.json`, `determinista.json`) y composición del dataset contra `data/sintetico/v1/manifiesto.json`. Revisión de glosario: sin sinónimos evitados (Legajo, Documento, Paso, Extracción, Verificación, Confianza, Evidencia, Hallazgo, Excepción, Operador, Snapshot aprobado, Contrato generado, Auditoría, Proveedor, Ground truth, Dataset sintético).

#### Conteo de palabras

- `docs/post.md`: **1.486 palabras** con el contador del test (`\b[\w...]+\b`, incluye `## Notas de publicación`) y **1.377** por `split()`; solo cuerpo sin notas: 1.185 / 1.150. Dentro de 800–1.500.
- `docs/post.en.md`: **197 palabras** con el contador del test y **171** por `split()`. Dentro de 150–200.

#### Números citados y fuente (verificados)

- **Real (`docs/eval/real-opencode.json`, `deepseek-v4.1-flash`, 2026-12-22, commit `9e536722`, N=30 Legajos, 122 Documentos, 582 Campos extraídos esperados):** extracción 579/582 = 99.5 % (IC 95 % 98.5–99.8 %); tipo 122/122 = 100.0 % (96.9–100.0 %); calidad 115/122 = 94.3 % (88.6–97.2 %); detección P 112/141 = 79.4 % (72.0–85.3 %) con TP=112, FP=29, FN=1 y R 112/113 = 99.1 % (95.2–99.8 %); 29 FP de `R10_confianza_minima`; straight-through 0/30 = 0.0 % (0.0–11.4 %) y `requiere_revision` 30/30; 141 Excepciones abiertas (media 4.7, mediana 4.5, máximo 12); 0 Contratos generados evaluados (N=0); fugas 0/20 = 0.0 % (0.0–16.1 %); costo USD 0.1477 (0.14770694 medido; topes USD 2 / USD 0.25); `C02_calidad_no_legible` recall 11/12 = 91.7 % (64.6–98.5 %). Errores de calidad del modelo: `ilegible`→`borroso` y `borroso`→`legible` (matriz de confusión del reporte).
- **Determinista (`docs/eval/determinista.json`, `ProveedorFalso` + `OcrFalso` + `simulador@1`, semilla `20261222`, tasas 5 %):** extracción 542/582 = 93.1 % (90.8–94.9 %); straight-through 2/30 = 6.7 % (1.8–21.3 %); costo USD 0.00. Sin presentarlo como calidad de un LLM.
- **Dataset (`data/sintetico/v1/manifiesto.json` y README):** 50 Legajos (20 `dev` + 30 `eval`), 122 Documentos y 582 Campos extraídos esperados en `eval`; sin PII real.
- **Test:** las claves numéricas anteriores se verifican contra `docs/evaluacion-docagent.md` y los JSON crudos; el escaneo de tokens numéricos del post no encontró cifras ajenas al reporte/JSON/manifiesto salvo referencias a ADRs (`0012–0016`, `0017`) y la dimensión sugerida de imagen (`1200×630`).

#### Evidencia real (Windows PowerShell, `.venv` del worktree con Python 3.13.0, 2026-12-22)

- `.\.venv\Scripts\python -m pytest -q tests/test_documentacion.py` → **`8 passed in 0.21s`** (6 tests previos + 2 nuevos; `test_documentacion.py` pasa de 6 a 8 tests).
- `.\.venv\Scripts\ruff check .` → **`All checks passed!`**
- `.\.venv\Scripts\mypy` → **`Success: no issues found in 92 source files`**
- Entorno: `python -m venv .venv` + `.\.venv\Scripts\python -m pip install -e ".[dev]"` (pytest 9.2.0, ruff 0.17.8, mypy 2.5.0).

#### Pendientes / notas

- **Publicación:** no ejecutada. El post queda como borrador en el repo; publicar o difundir requiere OK del owner (ADR 0004 del hub). No hubo anuncios, envíos, PRs, push ni force-push.
- **Video y repo:** video sigue pendiente de decisión/grabación del owner (ítem abierto del Anexo A); el repo remoto y su CI quedan para cierre humano.
- **Checkboxes:** los 5 ítems del ticket quedaron `[x]`; el estado de publicación sigue pendiente del owner y no se declara publicado.

### 2026-12-26 - Publicado y sincronizado

El owner confirmó la publicación del post en LinkedIn el 26/12/2026. Sincronización en la rama `docs/post-publicado-20261226` (commit base `1f827d8` más los ajustes de revisión): `docs/post.md`, `docs/post.en.md`, `README.md`, `README.en.md`, `docs/demo-p6.md`, `docs/verificacion-anexo-a.md` y `tests/test_documentacion.py`. Evidencia local (26/12/2026): `pytest tests/test_documentacion.py -q` → 15 passed; `ruff check` OK. CI remota: ver PR de la rama.
