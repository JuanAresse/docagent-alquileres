# DocAgent — Agentic Document Intake for Rental Applications (English summary)

DocAgent turns a synthetic rental-applicant folder (ID, payslip, rental contract) into a verified **Legajo** and a DOCX/PDF contract ready for human review. **Synthetic data only** — no real PII, no legal validity. Docs (Spanish): [`README.md`](README.md).

**State:** v1 + P6 (tickets 16–22): durable PostgreSQL 17 + worker, budget reservations, optional OTel. CI: ruff, mypy, pytest with PostgreSQL 17 and Linux `harness-p6`.

## Measured results

- **P3 real run — OpenCode Go (`deepseek-v4.1-flash`, N=30 cases, 582 fields):** field match 549/582 = 94.3% (95% Wilson CI 92.1–95.9%); straight-through 0/30; leaks 0/20; cost USD 0.07246586. One run, one model, no blind holdout.
- **P3 deterministic (`ProveedorFalso`/`OcrFalso`):** field match 542/582 = 93.1%; straight-through 2/30; USD 0.00; measures pipeline/rules/harness, not LLM quality: [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md).
- **P6 durability (`ProveedorFalso` + real PostgreSQL 17, N=3 per scenario):** 75/75 = 100.0% deterministic scenarios (IC 95% 95.1–100.0%); 0 duplicate domain rows; 6 duplicate provider calls in 2 scenarios (at-least-once window); budget invariant holds before calls (cost above estimate is a visible contract anomaly that cuts the task); no regression 30/30 eval cases; SIGKILL Linux 6/6 = 100.0% (IC 95% 61.0–100.0%). Report: [`docs/evaluacion-durabilidad-p6.md`](docs/evaluacion-durabilidad-p6.md).
- **P6 limits:** at-least-once, **not exactly-once** (crash between paid call and checkpoint may duplicate it; fencing prevents double domain writes); small N; `ProveedorFalso` does not measure real LLM quality/cost/latency; overhead is no SLA; single PostgreSQL/worker, **not high availability**; SIGKILL Linux/POSIX only; defaults are demo; does not replace P3 evaluations; paid smoke pending OpenCode Go key.

## Try it (5–10 minutes, no API key)

```bash
docker compose up --build -d            # PostgreSQL 17 + api + worker
docker compose exec api docagent seed   # fixtures + 4 synthetic seed cases
make smoke                              # E2E smoke
```

UI: `http://localhost:8000/` (resolve→approve→generate→download). SQLite alternative: `docker compose -f docker-compose.sqlite.yml up --build -d`. `make test` runs offline tests (plus P6 PostgreSQL suites with `DOCAGENT_TEST_POSTGRES_URL`). `make eval` regenerates P3 reports; `make eval-real` needs `OPENCODE_API_KEY`; `make smoke-real-p6` prints "pending OpenCode Go key" without one.

## Limits and links

No automatic approval: human approval creates the immutable snapshot, the only source for contract generation. v1: one package, one Operator, no auth, synthetic-only. Deploy-ready, **not activated**; real-client values need owner decisions. **3-minute video: produced by the agent and approved by the owner (27/12/2026): [Spanish-captioned](docs/demo/docagent-demo-3min.mp4), [English-captioned](docs/demo/docagent-demo-3min-en.mp4)**; post published on LinkedIn (26/12/2026).

Links: [README](README.md) · [Guide](docs/guia-tecnica.md) · [P3 Evaluation](docs/evaluacion-docagent.md) · [P6 Durability](docs/evaluacion-durabilidad-p6.md) · [P6 JSON](docs/eval/durabilidad-p6.json) · [ADRs](docs/adr/) · [Runbook](docs/despliegue.md).
