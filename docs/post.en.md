# DocAgent — English summary

A rental Legajo arrives as mixed ID pages, payslips and contracts. OCR and forms miss the real bottleneck: discrepancies. DocAgent is an open, synthetic-data pipeline: extracts Documents with page-level Evidence via a multimodal provider, cross-checks extraction against OCR, derives Confidence from that cross-check, not the model, and applies deterministic `reglas@1`. No Legajo is auto-approved: an Operador resolves Exceptions, approval creates the immutable Snapshot aprobado feeding contracts, and audit is append-only.

On 50 synthetic Legajos (30 eval, 582 fields, one run, one model, no blind holdout), `deepseek-v4.1-flash` scored 579/582 = 99.5% fields (95% Wilson CI 98.5–99.8%), 122/122 = 100.0% types, 115/122 = 94.3% quality, 79.4% precision / 99.1% recall, 0/30 straight-through, 0/20 leaks, USD 0.1477 cost. All 29 false positives came from rule R10: derived Confidence and review, not extraction, are the bottleneck.

Limits: noise-free `OcrFalso` from Ground Truth (no real Tesseract), deterministic run, N=30. Next: review effort, real OCR noise, privacy-reviewed pilot; PostgreSQL, reservations and OpenTelemetry: P6.

Draft — not published (hub ADR 0004).

Repo: https://github.com/JuanAresse/docagent-alquileres
