# Issue tracker: Local Markdown

Issues and specs for this repo live as markdown files in `.scratch/`.

## Conventions

- One feature per directory: `.scratch/<feature-slug>/`
- The spec is `.scratch/<feature-slug>/spec.md`
- Implementation issues are one file per ticket at `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01`, never a single combined tickets file
- Triage state is recorded as a `Status:` line near the top of each issue file (see `triage-labels.md` for the role strings)
- Comments and conversation history append to the bottom of the file under a `## Comments` heading

## When a skill says "publish to the issue tracker"

Create a new file under `.scratch/<feature-slug>/` (creating the directory if needed).

## When a skill says "fetch the relevant ticket"

Read the file at the referenced path. The user will normally pass the path or the issue number directly.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a file with one **child** file per ticket.

- **Map**: `.scratch/<effort>/map.md` (the Notes / Decisions-so-far / Fog body).
- **Child ticket**: `.scratch/<effort>/issues/NN-<slug>.md`, numbered from `01`, with the question in the body. A `Type:` line records the ticket type (`research`/`prototype`/`grilling`/`task`); a `Status:` line records `claimed`/`resolved`.
- **Blocking**: a `Blocked by: NN, NN` line near the top. A ticket is unblocked when every file it lists is `resolved`.
- **Frontier**: scan `.scratch/<effort>/issues/` for files that are open, unblocked, and unclaimed; first by number wins.
- **Claim**: set `Status: claimed` and save before any work.
- **Resolve**: append the answer under an `## Answer` heading, set `Status: resolved`, then add a context pointer (gist + link) under the `## Decisions so far` heading in `map.md`.

## Notas de este repo

- El tracker de DocAgent es local porque el repo todavía no tiene remoto en
  GitHub (se crea en Fase B con OK del owner; ver ADR 0002 del hub). El slug de
  la feature es `docagent`: spec en `.scratch/docagent/spec.md` y tickets en
  `.scratch/docagent/issues/`.
- Además de `Status:`, cada ticket lleva `**Blocked by:**` con los números de
  los tickets que lo bloquean (los bloqueadores primero en la numeración).
- Un ticket se cierra cuando todos sus criterios de aceptación están marcados
  `[x]`, el commit queda registrado y se agrega una entrada en `## Comments`
  con fecha, commit y evidencia (tests/CI). El frontier son los tickets en
  `ready-for-agent` cuyos bloqueadores ya están cerrados.
