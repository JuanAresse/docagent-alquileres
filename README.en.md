# DocAgent — Agentic Document Intake for Rental Applications (English summary)

DocAgent turns a synthetic rental-applicant folder (national ID, payslip, rental contract) into a verified **Legajo** and a generated DOCX/PDF contract ready for human review. For rental agencies and document-AI teams. Docs (Spanish): [`README.md`](README.md).

**State:** v1 (Phase B), MIT license, CI configured for `JuanAresse/docagent-alquileres`. **Synthetic data only** — no real PII, no legal validity.

## Measured results (N = 30 synthetic cases, 122 documents, 582 expected fields)

- **Real run — OpenCode Go (`deepseek-v4.1-flash`):** field exact match 579/582 = 99.5% (95% Wilson CI 98.5–99.8%); type 122/122 = 100.0%; quality 115/122 = 94.3%; inconsistency precision/recall 79.4% / 99.1%; straight-through 0/30; leaks 0/20; 0 contracts evaluated (all 30 required review); cost USD 0.1477; 281,823 input / 83,303 output tokens; latency p50/p95 29,411.0 / 39,140.4 ms.
- **Deterministic run — `ProveedorFalso` + `OcrFalso` + seeded simulator:** field match 542/582 = 93.1% (90.8–94.9%); type 120/122 = 98.4%; quality 118/122 = 96.7%; precision/recall 72.9% / 100.0%; straight-through 2/30 = 6.7%; 2 contracts evaluated (0/2 exact, 24/26 markers correct); cost USD 0.00; latency p50/p95 738.2 / 1137.6 ms.

A deterministic verifier (`reglas@1`) grades against the Ground Truth oracle. The deterministic run measures pipeline, rules and harness, not LLM quality. The real run is one run, N=30, synthetic documents, reference OCR from Ground Truth without noise — **not a blind holdout**. Full report: [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md).

## Try it (5–10 minutes, no API key)

```bash
docker compose up --build -d
docker compose exec app docagent seed
# localhost:8000: demo-discrepancia -> resolve -> approve -> generate -> download
make smoke   # E2E; make eval regenerates deterministic report
```

On Windows without `make`, run the same `docker compose` commands, then `.\.venv\Scripts\python scripts\smoke_e2e.py` and `.\.venv\Scripts\python -m docagent eval --proveedor falso --split eval`. `make eval-real` needs `OPENCODE_API_KEY` and a bounded budget. Reset with `docker compose down -v`.

## Limits and links

No automatic approval; human approval creates an immutable snapshot, the only source for contract generation. v1 covers one document package, runs in-process on SQLite, has no real authentication, and omits P6 durable/PostgreSQL/OpenTelemetry work (tickets 16–22). **The 3-minute demo video is pending owner decision/recording** (script ready, not recorded). A real-data pilot is out of scope.

Links: [README](README.md) · [Guide](docs/guia-tecnica.md) · [Evaluation](docs/evaluacion-docagent.md) · [ADRs](docs/adr/) · [Video script](docs/guion-video.md) · [Annex A](docs/verificacion-anexo-a.md) · [Deploy runbook](docs/despliegue.md) · [Dataset](data/sintetico/v1/README.md) · [License](LICENSE).
