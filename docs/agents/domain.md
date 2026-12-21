# Domain Docs

Cómo consumir la documentación de dominio de este repo cuando las skills de
ingeniería exploran el código.

## Antes de explorar, leer

- **`GLOSSARY.md`** en la raíz del repo (contexto único).
- **`docs/adr/`**: leer los ADRs del área que se va a tocar.

Si alguno de estos archivos no existe, continuar en silencio: no marcarlo, no
sugerir crearlos de antemano. La skill `/domain-modeling` (a la que se llega
desde `/grill-with-docs` y `/improve-codebase-architecture`) los crea de forma
perezosa cuando un término o una decisión realmente se resuelven.

## Estructura de archivos

Repo de contexto único:

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-alcance-v1-paquete-documental.md
│   └── 0002-sin-aprobacion-automatica.md
└── src/
```

Un repo multi-contexto tendría `GLOSSARY-MAP.md` en la raíz apuntando a un
`GLOSSARY.md` por contexto. DocAgent es contexto único: no crear
`GLOSSARY-MAP.md`.

## Usar el vocabulario del glosario

Cuando un resultado nombre un concepto de dominio (título de ticket, propuesta
de refactor, hipótesis, nombre de test), usar el término tal como está definido
en `GLOSSARY.md` y no derivar a sinónimos que el glosario evita.

Si el concepto necesario no está en el glosario, es una señal: o se está
inventando lenguaje que el proyecto no usa (reconsiderar) o hay un hueco real
(anotarlo para `/domain-modeling`).

## Señalar conflictos con ADRs

Si un resultado contradice un ADR existente, señalarlo explícitamente en vez de
pisarlo en silencio:

> _Contradice el ADR 0002 (sin aprobación automática), pero vale reabrirlo porque…_
