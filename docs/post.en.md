# DocAgent — English summary

A rental Legajo arrives as mixed ID pages, payslips and contracts. OCR and forms miss the bottleneck: discrepancies. DocAgent is an open, synthetic-data pipeline: extracts Documents with page-level Evidence via a multimodal provider, cross-checks extraction against OCR, derives Confidence from that cross-check, not the model, and applies deterministic `reglas@1`. No Legajo is auto-approved: an Operador resolves Exceptions, approval creates the immutable Snapshot aprobado feeding contracts, and audit is append-only.

On 50 synthetic Legajos (30 eval, 582 fields, one model, no blind holdout), `deepseek-v4.1-flash` scored 549/582 = 94.3% fields (95% Wilson CI 92.1–95.9%), 122/122 types, 114/122 = 93.4% quality, 78.0%/85.0% precision/recall, 0/30 straight-through, 0/20 leaks, USD 0.07246586 cost. 28/30 needed review; 2/30 failed (`respuesta_invalida`). All 27 false positives were R10: derived Confidence and review, not extraction, are the bottleneck.

Limits: noise-free `OcrFalso` from Ground Truth (no real Tesseract), deterministic run, N=30. Next: review effort, real OCR noise, privacy-reviewed pilot; PostgreSQL, reservations and OpenTelemetry: P6.

Spanish post published on LinkedIn (26/12/2026).

Repo: https://github.com/JuanAresse/docagent-alquileres
