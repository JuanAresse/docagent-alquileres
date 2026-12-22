# DocAgent — Agentic Document Intake for Rental Applications (English summary)

DocAgent turns a synthetic rental-applicant folder (national ID, payslip, rental contract) into a verified **Legajo** and a generated DOCX/PDF contract ready for human review. For rental agencies and document-AI teams. Docs (Spanish): [`README.md`](README.md).

**State:** v1 (Phase B), MIT license, CI configured for `JuanAresse/docagent-alquileres`. **Synthetic data only** — no real PII, no legal validity.

## Measured results (N = 30 synthetic cases, 122 documents, 582 expected fields)

- **Real run — OpenCode Go (`deepseek-v4.1-flash`, `eval-real-20261222-r2`):** field match 549/582 = 94.3% (95% Wilson CI 92.1–95.9%); type 122/122 = 100.0%; quality 114/122 = 93.4%; precision/recall 78.0% / 85.0%; straight-through 0/30; 28/30 review, 2/30 processing error (`respuesta_invalida`); leaks 0/20; 0 contracts; cost USD 0.07246586 (`list_cost`); 278,123 input / 81,916 output tokens; latency p50/p95 21,614.8 / 36,067.7 ms; provider/call p50/p95 1,995.0 / 4,546.6 ms.
- **Deterministic run — `ProveedorFalso` + `OcrFalso` + seeded simulator:** field match 542/582 = 93.1% (90.8–94.9%); type 120/122 = 98.4%; quality 118/122 = 96.7%; precision/recall 72.9% / 100.0%; straight-through 2/30 = 6.7%; 2 contracts evaluated (0/2 exact, 24/26 markers correct); cost USD 0.00; latency p50/p95 725.3 / 1064.2 ms.

A deterministic verifier (`reglas@1`) grades against the Ground Truth oracle. Deterministic run measures pipeline, rules and harness, not LLM quality. The real run is one run, N=30, synthetic documents, reference OCR from Ground Truth without noise — **not a blind holdout**. Full report: [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md).

## Try it (5–10 minutes, no API key)

```bash
docker compose up --build -d
docker compose exec app docagent seed
# localhost:8000: demo-discrepancia -> resolve -> approve -> generate -> download
make smoke   # E2E; make eval regenerates deterministic report
```

On Windows without `make`: the same `docker compose` commands, `.\.venv\Scripts\python scripts\smoke_e2e.py`, `.\.venv\Scripts\python -m docagent eval --proveedor falso --split eval`. `make test` runs only deterministic offline tests (`integracion`/`real` excluded); integration needs Docker; `DOCAGENT_RUN_REAL=1 pytest -m real` is the paid smoke (`OPENCODE_API_KEY` required). `make eval-real` needs `OPENCODE_API_KEY` and a bounded budget.

## Limits and links

No automatic approval; human approval creates an immutable snapshot, the only source for contract generation. v1 covers one document package, runs in-process on SQLite, has no real authentication, and omits P6 durable/PostgreSQL/OpenTelemetry work (tickets 16–22). **The 3-minute demo video is pending owner decision/recording** (script ready, not recorded). Real-data pilot out of scope.

Links: [README](README.md) · [Guide](docs/guia-tecnica.md) · [Evaluation](docs/evaluacion-docagent.md) · [ADRs](docs/adr/) · [Video script](docs/guion-video.md) · [Annex A](docs/verificacion-anexo-a.md) · [Deploy runbook](docs/despliegue.md) · [Dataset](data/sintetico/v1/README.md) · [License](LICENSE).
