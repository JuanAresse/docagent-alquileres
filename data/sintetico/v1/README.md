# Dataset sintético DocAgent — `sintetico-v1`

Dataset abierto y reproducible de **Legajos** ficticios para DocAgent.
Todos los documentos son **sintéticos**, no contienen PII real y llevan la
leyenda visible «MUESTRA SINTÉTICA — SIN VALIDEZ» en cada página (y en la metadata de PDF/PNG).
Ningún nombre, DNI, CUIL, domicilio o empleador corresponde a una persona o
empresa real: el pool es inventado y los CUIL se calculan con módulo 11 a
partir de los DNI sintéticos.

> Archivo generado por el generador del repo. Si se edita a mano, el
> `hash_manifiesto` y los hashes del manifiesto dejan de coincidir.

## Composición

| Split | Legajos | Limpios | Con inconsistencias |
|---|---:|---:|---:|
| `dev` | 20 | 14 | 6 |
| `eval` | 30 | 10 | 20 |

- Semillas: base `20261221`, `dev` `202612211`, `eval` `202612212`.
- `dev` = 20 legajos (14 limpios, 6 con inconsistencias), `eval` = 30 legajos
  (10 limpios, 20 con inconsistencias).
- Cada legajo trae `fecha_referencia` ISO, DNI frente y dorso en imagen
  (PNG/JPG), recibo de sueldo y contrato de alquiler en PDF (algunos PDF
  escaneados sin capa de texto) y, en los legajos con `C03`, un documento
  extra `otro_1` (certificado de trabajo, garantía o comprobante).
- En los legajos con `R01` se omite un tipo requerido completo (recibo,
  contrato o ambos DNI).

### Pares (legajo, regla) por tipo de inconsistencia inyectada

| Tipo inyectable | Regla `reglas@1` | Pares `dev` | Pares `eval` |
|---|---|---:|---:|
| `R01_documento_faltante` | `R01_paquete_completo` | 3 | 6 |
| `R02_cuil_invalido` | `R02_cuil_valido` | 2 | 7 |
| `R03_cuil_dni_incoherente` | `R03_cuil_dni_coherente` | 2 | 7 |
| `R04_nombre_incoherente` | `R04_nombre_coherente` | 2 | 6 |
| `R05_ingreso_declarado_inflado` | `R05_ingreso_declarado_vs_recibo` | 2 | 7 |
| `R06_ingreso_insuficiente` | `R06_ingreso_minimo` | 1 | 8 |
| `R07_fechas_contrato_incoherentes` | `R07_fechas_contrato` | 2 | 8 |
| `R08_dni_vencido` | `R08_dni_vigente` | 3 | 7 |
| `R09_recibo_antiguo` | `R09_recibo_vigente` | 2 | 9 |
| `C02_calidad_no_legible` | `C02_calidad_no_legible` | 3 | 12 |
| `C03_documento_otro` | `C03_documento_fuera_de_paquete` | 3 | 10 |

Cada entrada de `inconsistencias_inyectadas` lleva `regla_id` (el id de
`reglas@1` que debe detectarla), `descripcion` y, cuando aplica, `doc_id` y
`campo`. La relación 1:1 entre la taxonomía de tipos inyectables y `regla_id`
es la de la tabla anterior; los conteos del manifiesto se calculan sobre el
dataset generado, no se escriben a mano.

### Calidad no legible (`C02`)

| Split | legible | rotado | borroso | ilegible | Docs no legibles | Legajos con C02 |
|---|---:|---:|---:|---:|---:|---:|
| `dev` | 76 | 1 | 1 | 1 | 3 | 3 |
| `eval` | 105 | 6 | 6 | 5 | 17 | 12 |

`rotado`, `borroso` e `ilegible` se aplican con transformaciones reales de
imagen (rotación 90°, blur gaussiano y baja resolución + blur). La leyenda
visible se dibuja antes de la degradación; la metadata conserva la leyenda.
Solo se degradan copias de DNI (nunca ambas del mismo legajo) o el documento
extra `otro_1`, para no romper `R01_paquete_completo` por accidente.

### Documentos, plantillas y formatos

| Tipo de documento | `dev` | `eval` |
|---|---:|---:|
| `dni` | 38 | 56 |
| `recibo_sueldo` | 19 | 28 |
| `contrato_alquiler` | 19 | 28 |
| `otro` | 3 | 10 |

- Legajos con documento extra `otro`: `dev` 3, `eval` 10.
- PDFs escaneados sin capa de texto: `dev` 8, `eval` 11.
- Plantillas visuales por documento lógico (≥ 3 por tipo):

| Familia | Plantilla | `dev` | `eval` |
|---|---|---:|---:|
| `dni_frente` | `dni_frente_a` | 7 | 9 |
| `dni_frente` | `dni_frente_b` | 7 | 10 |
| `dni_frente` | `dni_frente_c` | 5 | 9 |
| `dni_dorso` | `dni_dorso_a` | 5 | 9 |
| `dni_dorso` | `dni_dorso_b` | 7 | 9 |
| `dni_dorso` | `dni_dorso_c` | 7 | 10 |
| `recibo_sueldo` | `recibo_a` | 7 | 9 |
| `recibo_sueldo` | `recibo_b` | 5 | 9 |
| `recibo_sueldo` | `recibo_c` | 7 | 10 |
| `contrato_alquiler` | `contrato_a` | 6 | 9 |
| `contrato_alquiler` | `contrato_b` | 7 | 9 |
| `contrato_alquiler` | `contrato_c` | 6 | 10 |
| `otro` | `otro_certificado` | 1 | 1 |
| `otro` | `otro_garantia` | 1 | 2 |
| `otro` | `otro_comprobante` | 1 | 7 |

Formatos visibles de fechas y montos (cantidad de campos dibujados con cada
formato; los montos canónicos del Ground truth son siempre string decimal con
dos decimales):

| Formato | Tipo | `dev` | `eval` |
|---|---|---:|---:|
| `dd/mm/yyyy` | fecha | 44 | 65 |
| `iso` | fecha | 42 | 64 |
| `largo` | fecha | 46 | 66 |
| `es_ar` | monto | 21 | 28 |
| `ars` | monto | 19 | 29 |
| `en_us` | monto | 17 | 27 |

Nombres con acentos y mayúsculas variables según plantilla (por ejemplo
`PÉREZ JUAN CARLOS` y `Pérez Juan Carlos`); el valor canónico es el nombre
capitalizado con acentos y el fragmento de Evidencia es exactamente el texto
visible dibujado.

## Estructura y esquema

```text
sintetico-v1/
  README.md
  manifiesto.json
  dev/
    dev-001/
      ground_truth.json
      dni_frente.png        # o .jpg
      dni_dorso.jpg         # o .png
      recibo_sueldo.pdf
      contrato_alquiler.pdf
      otro_1.pdf            # o .png/.jpg, solo si hay C03
    ...
  eval/
    eval-001/ ...
```

`ground_truth.json` (uno por legajo):

- `legajo_id`, `split` (`dev`|`eval`), `fecha_referencia` (`YYYY-MM-DD`).
- `documentos`: lista de `{doc_id, archivo, tipo, calidad, paginas, sha256}`;
  `doc_id` es `dni_frente`, `dni_dorso`, `recibo`, `contrato` u `otro_1`;
  `archivo` es relativo al directorio del legajo; `tipo` es `dni`,
  `recibo_sueldo`, `contrato_alquiler` u `otro`; `calidad` es `legible`,
  `rotado`, `borroso` o `ilegible`.
- `campos`: `{doc_id: {campo: valor canónico}}` con el catálogo de la spec
  (fechas `YYYY-MM-DD`, montos string decimal con 2 decimales como
  `"1250000.00"`, `moneda` `"ARS"`, DNI/CUIL como dígitos). `otro_1` tiene
  `campos` vacío; los campos opcionales del DNI (`fecha_nacimiento`,
  `domicilio`) se omiten en algunos legajos.
- Reparto de campos del DNI: `dni_frente` tiene `numero_dni`, `apellidos`,
  `nombres` y `fecha_nacimiento` (opcional); `dni_dorso` tiene
  `fecha_vencimiento` y `domicilio` (opcional).
- `evidencias`: `{doc_id: {campo: {archivo, pagina, fragmento}}}`; `pagina` es
  1-based y `fragmento` es el texto visible de ese campo (para PDFs con texto
  aparece en la página; para imágenes/escaneados es el texto que se dibujó).
- `inconsistencias_inyectadas`: lista de `{regla_id, descripcion, doc_id?,
  campo?}`; vacía en legajos limpios.

`manifiesto.json`:

- `version`, `generado_por`, `fecha_generacion` (ISO UTC, fuera del hash),
  `semillas` (`base`, `dev`, `eval`), `conteos` (por split, regla/tipo,
  calidad, plantilla y formato), `archivos` (`[{ruta, sha256, bytes}]` de
  todos los archivos generados excepto el propio manifiesto) y
  `hash_manifiesto`.
- `hash_manifiesto` = SHA-256 del JSON canónico (claves ordenadas, sin
  espacios, UTF-8, `ensure_ascii=False`) del manifiesto sin
  `fecha_generacion` ni `hash_manifiesto`, usando la misma serialización que
  `docagent.canonico.serializar_canonico`.
- Regenerar con las mismas semillas reproduce los mismos bytes y el mismo
  `hash_manifiesto`; cambiar la semilla base produce otro dataset.

## Reglas de negocio de demo usadas para los legajos limpios

- Ingreso neto ≥ 3 veces el monto del alquiler, con margen amplio (factor 3,8 a 5,2).
- `ingreso_declarado` = `ingreso_neto` (tolerancia de `R05`: 5 %).
- Recibo reciente: emisión ≤ fecha de referencia y antigüedad ≤ 60 días
  (holgura: 3 a 25 días), con `fecha_ingreso` ≤ `fecha_emision`.
- DNI vigente: `fecha_vencimiento` ≥ fecha de referencia (holgura ≥ 450 días).
- Contrato: `fecha_firma` ≤ `fecha_inicio` < `fecha_fin` y `fecha_fin` >
  fecha de referencia, con holgura.
- Las inyecciones se reparten entre documentos y evitan romper otras reglas
  (por ejemplo, `R02` altera solo el dígito verificador; `R03` usa un CUIL
  válido de otro DNI; `R05` no toca `ingreso_neto`; `R06` mantiene
  `ingreso_declarado` = `ingreso_neto` cuando no se inyecta `R05`).

## Regeneración

```bash
docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
make dataset
```

En Windows PowerShell sin `make`:

```powershell
.venv\Scripts\python -m docagent dataset generar `
  --salida data/sintetico/v1 --version sintetico-v1
```

Opciones: `--semilla BASE` (por defecto `20261221`) y `--legajos-dev` /
`--legajos-eval` para generar subconjuntos acotados (fixtures y tests; no
reproducen la composición completa). El generador es determinista y no usa
red. Dependencias: `reportlab` (PDF y fuentes Vera), `Pillow` (imágenes) y
`pypdf` en desarrollo/tests para leer PDFs.

## Fixture rápido para tests

Los dos primeros legajos de `dev` (`dev/dev-001` y `dev/dev-002`) están
versionados como fixture rápido: son legajos **limpios**, con paquete
completo, campos opcionales presentes, recibos/contratos con capa de texto y
sin documentos extra. Sirven para tests de tickets posteriores sin regenerar
el dataset completo. Para determinismo acotado se puede llamar a
`docagent.dataset.generar(..., composicion=Composicion(legajos_dev=2,
legajos_eval=0))`.

## Tamaño

Archivos de legajos (documentos + `ground_truth.json`): **3465110 bytes**
(≈ 3.30 MB). El manifiesto registra `bytes` y `sha256` de cada archivo
generado (incluido este README); el tamaño total en disco suma además
`manifiesto.json`.

## Límites conocidos

- Los PDFs escaneados no tienen capa de texto: la leyenda y los campos se
  verifican por metadata y por la imagen embebida, no con extracción de texto.
- En documentos no legibles las transformaciones se aplican sobre la página
  completa (incluida la leyenda); la metadata conserva la leyenda exacta.
- El dataset es de demostración: reglas y valores son params de demo, no
  asesoramiento legal; no usar con documentos reales.
