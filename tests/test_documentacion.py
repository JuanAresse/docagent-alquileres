"""Verificación liviana de la documentación de cierre (tickets 14 y 15)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parents[1]

DOCS_PRINCIPALES = (
    "README.md",
    "README.en.md",
    "docs/guion-video.md",
    "docs/verificacion-anexo-a.md",
    "docs/post.md",
    "docs/post.en.md",
)

_RE_ENLACE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_RE_TOKEN_NUMERICO = re.compile(r"\d[\d.,/\u2013-]*\d|\d")


def _leer(relativo: str) -> str:
    return (RAIZ_REPO / relativo).read_text(encoding="utf-8")


def _normalizar_numeros(texto: str) -> str:
    """Uniforma guiones de rango y separadores de miles para comparar cifras."""
    texto = texto.replace("\u2013", "-")
    return re.sub(r"(?<=\d),(?=\d)", "", texto)


def _contar_palabras(texto: str) -> int:
    return len(re.findall(r"\b[\wÁÉÍÓÚÜÑáéíóúüñ]+\b", texto))


def _bloque_entre(texto: str, desde: str, hasta: str) -> str:
    inicio = texto.index(desde) + len(desde)
    return texto[inicio : texto.index(hasta, inicio)]


def _enlaces_relativos(archivo: str) -> list[str]:
    texto = _leer(archivo)
    destinos: list[str] = []
    for coincidencia in _RE_ENLACE.finditer(texto):
        destino = coincidencia.group(1).strip()
        if destino.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if "<" in destino or ">" in destino:
            continue
        destinos.append(destino.split("#", 1)[0])
    return [destino for destino in destinos if destino]


def _tablas_de_resultados(texto: str, desde: str, hasta: str) -> list[str]:
    inicio = texto.index(desde)
    fin = texto.index(hasta, inicio)
    return [
        linea
        for linea in texto[inicio:fin].splitlines()
        if linea.lstrip().startswith("|")
    ]


def _resultados_de_fila(fila: str) -> str:
    celdas = [celda.strip() for celda in fila.strip().strip("|").split("|")]
    assert len(celdas) >= 4, fila
    return celdas[1]


def _tokens_numericos(texto: str) -> list[str]:
    return [
        _normalizar_numeros(coincidencia.group(0))
        for coincidencia in _RE_TOKEN_NUMERICO.finditer(texto)
    ]


def test_enlaces_relativos_de_la_documentacion_existen() -> None:
    for archivo in (*DOCS_PRINCIPALES, "docs/guia-tecnica.md", "docs/demo-p6.md"):
        for destino in _enlaces_relativos(archivo):
            resuelto = (RAIZ_REPO / archivo).parent / destino
            assert resuelto.exists(), f"{archivo}: enlace roto -> {destino}"


def test_documentacion_sin_rutas_locales_de_la_maquina_del_autor() -> None:
    archivos = {
        *DOCS_PRINCIPALES,
        "docs/guia-tecnica.md",
        "GLOSSARY.md",
        ".env.example",
        "docker-compose.yml",
        "docker-compose.sqlite.yml",
        *[ruta.relative_to(RAIZ_REPO).as_posix() for ruta in (RAIZ_REPO / "docs").glob("*.md")],
        *[
            ruta.relative_to(RAIZ_REPO).as_posix()
            for ruta in (RAIZ_REPO / ".scratch" / "docagent" / "issues").glob("*.md")
        ],
    }
    patron_windows = re.compile(r"[A-Za-z]:[\\/]Users[\\/]", re.IGNORECASE)
    for archivo in sorted(archivos):
        texto = _leer(archivo)
        assert patron_windows.search(texto) is None, f"ruta local de Windows en {archivo}"
        assert "/Users/juana" not in texto, f"ruta local en {archivo}"


def test_readme_conciso_y_resumen_en_ingles_en_rango() -> None:
    lineas = _leer("README.md").splitlines()
    assert 200 <= len(lineas) <= 320, f"README.md tiene {len(lineas)} líneas"
    palabras_en = len(_leer("README.en.md").split())
    assert 250 <= palabras_en <= 400, f"README.en.md tiene {palabras_en} palabras"
    readme = _leer("README.md")
    for seccion in (
        "## Resultados medidos",
        "## Cómo se evalúa (y qué no prueba)",
        "## Demo y quickstart",
        "## Arquitectura y decisiones",
        "## Licencia",
    ):
        assert seccion in readme, seccion
    assert "Solo datos sintéticos" in readme
    assert "MIT" in readme
    assert "JuanAresse/docagent-alquileres" in readme
    assert "aprobado por el owner el 27/12/2026" in readme
    assert "docs/demo/docagent-demo-3min.mp4" in readme
    # P6 integrado en el README ES/EN y enlazado a su reporte, JSON y runbook.
    for fragmento in (
        "PostgreSQL 17",
        "worker",
        "OpenTelemetry",
        "docs/evaluacion-durabilidad-p6.md",
        "docs/eval/durabilidad-p6.json",
        "docs/adr/",
        "docs/despliegue.md",
        "docker-compose.sqlite.yml",
        "at-least-once",
        "exactly-once",
        "no SLA",
        "alta disponibilidad",
        "pendiente de clave OpenCode Go",
    ):
        assert fragmento in readme, f"README no menciona {fragmento}"
    for numero in ("0012", "0013", "0014", "0015", "0016", "0017", "0018"):
        assert numero in readme, f"README no menciona ADR {numero}"
    en = _leer("README.en.md")
    for fragmento in (
        "P6",
        "PostgreSQL 17",
        "durable",
        "at-least-once",
        "not exactly-once",
        "not high availability",
        "docker-compose.sqlite.yml",
        "produced by the agent and approved by the owner",
    ):
        assert fragmento in en, f"README.en no menciona {fragmento}"


def test_numeros_del_readme_coinciden_con_el_reporte_y_los_crudos() -> None:
    readme = _leer("README.md")
    readme_norm = _normalizar_numeros(readme)
    reporte = _leer("docs/evaluacion-docagent.md")
    reporte_norm = _normalizar_numeros(reporte)
    crudos = "\n".join(
        (
            _leer("docs/eval/determinista.json"),
            _leer("docs/eval/real-opencode.json"),
        )
    )

    # Cifras clave (con N e IC 95 % donde corresponde) presentes en README y reporte.
    claves = (
        "549/582 = 94.3 %",
        "92.1-95.9 %",
        "122/122 = 100.0 %",
        "96.9-100.0 %",
        "114/122 = 93.4 %",
        "87.6-96.6 %",
        "96/123 = 78.0 %",
        "69.9-84.5 %",
        "96/113 = 85.0 %",
        "77.2-90.4 %",
        "0/30 = 0.0 %",
        "0/20 = 0.0 %",
        "USD 0.07246586",
        "0.07246586",
        "0.08695874",
        "0.06499398",
        "278123",
        "81916",
        "271943",
        "69628",
        "21614.8",
        "36067.7",
        "1995.0",
        "4546.6",
        "17600.5",
        "23140.5",
        "542/582 = 93.1 %",
        "90.8-94.9 %",
        "120/122 = 98.4 %",
        "94.2-99.5 %",
        "118/122 = 96.7 %",
        "91.9-98.7 %",
        "113/155 = 72.9 %",
        "65.4-79.3 %",
        "113/113 = 100.0 %",
        "96.7-100.0 %",
        "2/30 = 6.7 %",
        "1.8-21.3 %",
        "24/26 = 92.3 %",
        "75.9-97.9 %",
        "0/2 = 0.0 %",
        "0.0-65.8 %",
        "725.3",
        "1064.2",
        "USD 0.00",
    )
    for clave in claves:
        assert clave in readme_norm, f"falta en README: {clave}"
        assert clave in reporte_norm, f"falta en el reporte: {clave}"

    # Toda cifra de las tablas de resultados P3 del README debe existir en el reporte P3.
    filas = _tablas_de_resultados(
        readme, '<a id="resultados"></a>', '<a id="resultados-p6"></a>'
    )
    assert filas
    celdas_resultado = [
        _resultados_de_fila(fila)
        for fila in filas
        if set(fila.replace("|", "").replace(":", "").replace("-", "").strip())
        and "Métrica" not in fila
    ]
    assert len(celdas_resultado) >= 15
    for celda in celdas_resultado:
        for token in _tokens_numericos(celda):
            assert token in reporte_norm, f"cifra del README ausente del reporte: {token}"

    # Valores medidos clave también en los JSON crudos versionados.
    for nombre in ("determinista.json", "real-opencode.json"):
        assert (RAIZ_REPO / "docs/eval" / nombre).is_file()
    for fragmento in ('"schema_version": "evaluacion@1"', '"hash_manifiesto"', '"metricas"'):
        assert fragmento in crudos

    resumen_en = _normalizar_numeros(_leer("README.en.md"))
    assert "549/582 = 94.3%" in resumen_en
    assert "542/582 = 93.1%" in resumen_en
    assert "USD 0.07246586" in resumen_en


def test_adrs_numerados_sin_huecos_duplicados_y_referencias_existentes() -> None:
    rutas = sorted((RAIZ_REPO / "docs/adr").glob("*.md"))
    numeros: list[int] = []
    adr_por_numero: dict[int, str] = {}
    for ruta in rutas:
        coincidencia = re.match(r"^(\d{4})-.+\.md$", ruta.name)
        assert coincidencia, f"nombre de ADR inválido: {ruta.name}"
        numero = int(coincidencia.group(1))
        numeros.append(numero)
        adr_por_numero[numero] = ruta.read_text(encoding="utf-8")

    assert len(numeros) == len(set(numeros)), "ADRs duplicados"
    assert numeros == list(range(1, len(numeros) + 1)), "huecos en la numeración de ADRs"
    assert set(adr_por_numero) >= set(range(1, 19))
    assert "aprobación automática" in adr_por_numero[2]
    assert "Cruce OCR" in adr_por_numero[3]
    assert "Pydantic" in adr_por_numero[4]
    assert "sintéticos" in adr_por_numero[5]
    assert "idempotencia" in adr_por_numero[6]
    assert "PostgreSQL" in adr_por_numero[7]
    assert "cadena de hashes" in adr_por_numero[8]
    assert "OpenCode Go" in adr_por_numero[9]
    assert "Snapshot aprobado" in adr_por_numero[10]
    assert "reglas@1" in adr_por_numero[11]
    for numero in range(12, 17):
        assert "P6" in adr_por_numero[numero]
        assert "no" in adr_por_numero[numero] and "implement" in adr_por_numero[numero].lower()
        assert "implementado en p6" in adr_por_numero[numero].lower()
    assert "oráculo" in adr_por_numero[17].lower()
    assert "OcrFalso" in adr_por_numero[17]
    assert "seed" in adr_por_numero[18]
    assert "fixtures" in adr_por_numero[18].lower()

    # Toda referencia relativa a un ADR desde la documentación de cierre existe.
    for archivo in (
        *DOCS_PRINCIPALES,
        "docs/guia-tecnica.md",
        "docs/despliegue.md",
        "docs/evaluacion-docagent.md",
    ):
        for destino in _enlaces_relativos(archivo):
            if "/adr/" in f"/{destino}" or destino.startswith("adr/"):
                resuelto = (RAIZ_REPO / archivo).parent / destino
                assert resuelto.exists(), f"{archivo}: ADR inexistente -> {destino}"
                if destino.endswith(".md"):
                    assert resuelto.is_file()
                    assert resuelto.parent == RAIZ_REPO / "docs" / "adr"
                else:
                    assert resuelto == RAIZ_REPO / "docs" / "adr"

    # El README enlaza ADRs representativos de todas las decisiones verificadas.
    readme = _leer("README.md")
    for numero in ("0001", "0002", "0003", "0004", "0005", "0006", "0007", "0008", "0009",
                   "0010", "0011", "0012", "0017", "0018"):
        assert numero in readme, f"README no menciona ADR {numero}"


def _mp4_meta(ruta: Path) -> tuple[float, int, int]:
    data = ruta.read_bytes()
    i = data.find(b"mvhd")
    assert i > 0, "sin mvhd"
    if data[i + 4] == 1:
        timescale = int.from_bytes(data[i + 24:i + 28], "big")
        duration = int.from_bytes(data[i + 28:i + 36], "big")
    else:
        timescale = int.from_bytes(data[i + 16:i + 20], "big")
        duration = int.from_bytes(data[i + 20:i + 24], "big")
    dims = None
    pos = 0
    while True:
        j = data.find(b"tkhd", pos)
        if j < 0:
            break
        base = j + 92 if data[j + 4] == 1 else j + 80
        w = int.from_bytes(data[base:base + 4], "big") // 65536
        h = int.from_bytes(data[base + 4:base + 8], "big") // 65536
        if w > 0 and h > 0:
            dims = (w, h)
            break
        pos = j + 4
    assert dims, "sin tkhd de video"
    width, height = dims
    return duration / timescale, width, height


def _srt_fin_max(texto: str) -> float:
    fines = re.findall(r"--> (\d\d):(\d\d):(\d\d),(\d\d\d)", texto)
    assert fines, "SRT sin marcas de tiempo"
    return max(
        int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
        for h, m, s, ms in fines
    )


def test_video_producido_y_aprobado_por_el_owner() -> None:
    readme = _leer("README.md")
    readme_en = _leer("README.en.md")
    guion = _leer("docs/guion-video.md")
    verificacion = _leer("docs/verificacion-anexo-a.md")
    demo_p6 = " ".join(_leer("docs/demo-p6.md").split())

    assert "producido por el agente y aprobado por el owner el 27/12/2026" in readme
    assert "docs/demo/docagent-demo-3min.mp4" in readme
    assert "[Spanish-captioned](docs/demo/docagent-demo-3min.mp4)" in readme_en
    assert "[English-captioned](docs/demo/docagent-demo-3min-en.mp4)" in readme_en
    assert "produced by the agent and approved by the owner (27/12/2026)" in readme_en
    assert "producido por el agente el 27/12/2026 y aprobado por el owner" in guion
    for texto in (readme, readme_en, guion, verificacion, demo_p6):
        assert "pendiente de producción por el agente" not in texto.lower()
        assert "pending production by the agent" not in texto.lower()
        assert "no hay video grabado" not in texto.lower()

    # El ítem de video del Anexo A queda cerrado con evidencia.
    assert "- [x] **Video de 3 minutos" in verificacion
    assert "- [ ] **Video de 3 minutos" not in verificacion
    pendientes = verificacion.split("## Decisiones pendientes del owner", 1)[1]
    assert "- [x] **Video de 3 minutos:" in pendientes
    assert "| Video de 3 min | `[x]`" in verificacion

    # Archivos de video, SRT y póster presentes, con metadatos verificables.
    demo_dir = RAIZ_REPO / "docs" / "demo"
    esperados = {
        "docagent-demo-3min.mp4": (
            "CA03F1DAAF864F26A216621F90EB0A70CC148049C0C2A8D61A11AAF8724801D8",
            24_451_098,
        ),
        "docagent-demo-3min-en.mp4": (
            "11D6F5771F1BE2A8CA811BED747DA9B2CC4B81B6A0E8D05ED73E0EF4918F241E",
            24_438_075,
        ),
    }
    duraciones: dict[str, float] = {}
    for nombre, (digest, tamano) in esperados.items():
        mp4 = demo_dir / nombre
        assert mp4.exists(), nombre
        data = mp4.read_bytes()
        assert len(data) == tamano, nombre
        assert hashlib.sha256(data).hexdigest().upper() == digest, nombre
        duracion, ancho, alto = _mp4_meta(mp4)
        assert abs(duracion - 179.4) < 0.25, (nombre, duracion)
        assert (ancho, alto) == (1920, 1080), nombre
        assert b"avc1" in data and b"mp4a" in data, nombre
        duraciones[nombre] = duracion
    subtitulos = {
        "docagent-demo-3min.mp4": ("docagent-demo-3min.srt", 35),
        "docagent-demo-3min-en.mp4": ("docagent-demo-3min.en.srt", 34),
    }
    for nombre_video, (nombre_srt, bloques) in subtitulos.items():
        texto = (demo_dir / nombre_srt).read_text(encoding="utf-8")
        assert texto.count("-->") == bloques, nombre_srt
        assert _srt_fin_max(texto) <= duraciones[nombre_video], nombre_srt
    poster = demo_dir / "docagent-demo-3min-poster.png"
    assert poster.exists() and poster.stat().st_size > 10_000
    png = poster.read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(png[16:20], "big") == 1920
    assert int.from_bytes(png[20:24], "big") == 1080

    srt_es = (demo_dir / "docagent-demo-3min.srt").read_text(encoding="utf-8")
    srt_en = (demo_dir / "docagent-demo-3min.en.srt").read_text(encoding="utf-8")
    assert "2.092.428" in srt_es and "2.051.400" in srt_es
    assert "2,092,428" in srt_en and "2,051,400" in srt_en
    assert "fixture inyectado del ProveedorFalso" in srt_es
    assert "injected ProveedorFalso fixture" in srt_en
    assert "fixture inyectado del ProveedorFalso" in guion
    assert "OCR es texto del Ground truth, no OCR real" in srt_es
    assert "its OCR is text from Ground Truth, not real OCR" in srt_en

    # El README enlaza el video local real; sin URLs externas de video.
    destinos_video = [
        d for d in _enlaces_relativos("README.md")
        if d.lower().endswith((".mp4", ".webm", ".mov"))
    ]
    assert destinos_video
    assert set(destinos_video) == {
        "docs/demo/docagent-demo-3min.mp4",
        "docs/demo/docagent-demo-3min-en.mp4",
    }
    for texto in (readme, readme_en, guion, verificacion):
        assert not re.search(
            r"https?://[^\s)]*(?:youtube|youtu\.be|vimeo|\.mp4|\.webm)", texto
        )


def _resumen_reporte(reporte: str, encabezado: str, siguiente: str | None) -> str:
    inicio = reporte.index(encabezado)
    fin = reporte.index(siguiente, inicio) if siguiente else len(reporte)
    seccion = reporte[inicio:fin]
    marca = (
        "### Resumen de resultados"
        if "### Resumen de resultados" in seccion
        else "## Resumen de resultados"
    )
    inicio_resumen = seccion.index(marca)
    resto = seccion[inicio_resumen:]
    nivel = marca.split()[0]
    fin_resumen = resto.find(f"\n{nivel} ", len(marca))
    return resto if fin_resumen == -1 else resto[:fin_resumen]


def _celda_resultado(seccion: str, etiqueta: str) -> str:
    filas = [
        linea
        for linea in seccion.splitlines()
        if linea.startswith("|") and f"| {etiqueta} |" in linea
    ]
    assert len(filas) == 1, f"fila de métrica ausente o duplicada: {etiqueta}"
    celdas = [celda.strip() for celda in filas[0].strip("|").split("|")]
    assert len(celdas) >= 2
    return celdas[1]


def _sin_formato_reporte(texto: str) -> str:
    return _normalizar_numeros(texto.replace("**", "").replace("`", ""))


def _contiene_frase(texto: str, frase: str) -> bool:
    if not frase:
        return False
    if frase[-1].isdigit():
        final = r"(?!\d|\.\d)"
    elif frase[-1].isalpha() or frase[-1] == "_":
        final = r"\b"
    else:
        final = ""
    return (
        re.search(rf"(?<![\d.]){re.escape(frase)}{final}", texto) is not None
    )


def _conteo_contratos_evaluados(
    texto: str, etiqueta: str = "contratos evaluados"
) -> str:
    conteos = re.findall(rf"(?<![\d.])(\d+) {etiqueta}\b", texto)
    assert len(conteos) == 1, f"conteo de contratos ausente o duplicado: {texto!r}"
    return conteos[0]


def _tamanos_muestra_reporte(seccion: str) -> tuple[str, str, str]:
    patrones = (
        r"N legajos evaluados: (\d+)\.",
        r"- Documentos: \*\*(\d+)\*\*",
        r"- Campos esperados del Ground truth[^:]*: \*\*(\d+)\*\*",
    )
    valores: list[str] = []
    for patron in patrones:
        coincidencia = re.search(patron, seccion)
        assert coincidencia is not None, f"falta tamaño de muestra en el reporte: {patron}"
        valores.append(coincidencia.group(1))
    return valores[0], valores[1], valores[2]


def _errores_por_paso(reporte_real: str) -> dict[str, int]:
    inicio = reporte_real.index("#### Legajos con error_procesamiento")
    seccion = reporte_real[inicio:]
    fin = seccion.find("\n### ", len("#### Legajos con error_procesamiento"))
    if fin != -1:
        seccion = seccion[:fin]
    conteo: dict[str, int] = {}
    for linea in seccion.splitlines():
        if not linea.startswith("|"):
            continue
        celdas = [celda.strip() for celda in linea.strip("|").split("|")]
        if len(celdas) < 2:
            continue
        legajo = celdas[0]
        if legajo in {"", "Legajo"} or set(legajo) <= {"-", ":"}:
            continue
        paso = celdas[1].strip("` ")
        conteo[paso] = conteo.get(paso, 0) + 1
    return conteo


def test_guion_video_cifras_coinciden_con_el_reporte() -> None:
    guion = _leer("docs/guion-video.md")
    reporte = _leer("docs/evaluacion-docagent.md")
    fila_slide = next(
        linea for linea in guion.splitlines() if linea.startswith("| **1:50")
    )
    celdas_slide = [celda.strip() for celda in fila_slide.strip("|").split("|")]
    assert len(celdas_slide) == 4
    celda_visual = celdas_slide[1]
    narracion_es = celdas_slide[2]
    subtitulo_en = celdas_slide[3]
    assert _contar_palabras(narracion_es) <= 75

    real_guion = _sin_formato_reporte(
        celda_visual[
            celda_visual.index("**Real OpenCode Go") :
            celda_visual.index("**Determinista ProveedorFalso + simulador**")
        ]
    )
    det_guion = _sin_formato_reporte(
        celda_visual[
            celda_visual.index("**Determinista ProveedorFalso + simulador**") :
        ]
    )

    reporte_real = reporte[reporte.index("## Corrida real — OpenCode Go") :]
    reporte_det = reporte[
        reporte.index("## Corrida determinista — ProveedorFalso") :
        reporte.index("## Corrida real — OpenCode Go")
    ]
    resumen_real = _resumen_reporte(reporte, "## Corrida real — OpenCode Go", None)
    resumen_det = _resumen_reporte(
        reporte,
        "## Corrida determinista — ProveedorFalso",
        "## Corrida real — OpenCode Go",
    )

    def prefijo(valor: str) -> str:
        return _sin_formato_reporte(valor.split(" (IC 95 %")[0]).strip()

    # Real: cada cifra se contrasta contra la fila de su métrica en el reporte.
    campo_real = _sin_formato_reporte(
        _celda_resultado(resumen_real, "Exactitud por campo (micro)")
    )
    assert f"exactitud por campo {campo_real}" in real_guion
    tipo_real = prefijo(
        _celda_resultado(resumen_real, "Exactitud de clasificación (tipo)")
    )
    assert f"tipo {tipo_real}" in real_guion
    calidad_real = prefijo(_celda_resultado(resumen_real, "Exactitud de calidad"))
    assert f"calidad {calidad_real}" in real_guion
    precision_real = prefijo(
        _celda_resultado(
            resumen_real, "Precisión de detección de inconsistencias (micro)"
        )
    )
    recall_real = prefijo(
        _celda_resultado(resumen_real, "Recall de detección de inconsistencias (micro)")
    )
    assert f"detección P/R {precision_real} / {recall_real}" in real_guion
    straight_real = prefijo(
        _celda_resultado(resumen_real, "Tasa straight-through (listo_para_aprobacion)")
    )
    assert f"straight-through {straight_real}" in real_guion
    fugas_real = prefijo(_celda_resultado(resumen_real, "Tasa de fugas (objetivo 0)"))
    assert f"fugas {fugas_real}" in real_guion
    latencia_real = _sin_formato_reporte(
        _celda_resultado(
            resumen_real, "Latencia de pared total por legajo (p50 / p95)"
        )
    )
    assert f"latencia p50/p95 {latencia_real}" in real_guion
    patron_costo = r"(\d+(?:\.\d+)?)"
    costo_reporte = re.search(
        r"`list_cost` \*\*USD " + patron_costo + r"\*\*",
        reporte_real,
    )
    assert costo_reporte is not None, "falta el costo list_cost real en el reporte"
    costo_guion = re.search(
        r"\blist_cost USD " + patron_costo + r"(?!\d|\.\d)", real_guion
    )
    assert costo_guion is not None, "falta list_cost en la slide del guion"
    assert costo_guion.group(1) == costo_reporte.group(1)
    assert _contiene_frase(real_guion, "reportado por el proveedor")
    assert _contiene_frase(real_guion, "no es factura")
    revision_real = prefijo(
        _celda_resultado(resumen_real, "Tasa de requiere_revision")
    ).split(" = ")[0]
    error_real = prefijo(
        _celda_resultado(resumen_real, "Tasa de error_procesamiento")
    ).split(" = ")[0]
    assert _contiene_frase(real_guion, f"{revision_real} requieren revisión")
    assert _contiene_frase(real_guion, f"{error_real} error_procesamiento")
    contratos_real_reporte = re.findall(
        r"Legajos evaluados con contrato generado: \*\*(\d+)\*\*",
        reporte_real,
    )
    assert len(contratos_real_reporte) == 1, (
        "falta el conteo de contratos evaluados de la corrida real en el reporte"
    )
    assert (
        _conteo_contratos_evaluados(real_guion) == contratos_real_reporte[0]
    )

    # Determinista: mismas comprobaciones etiqueta -> valor.
    campo_det = prefijo(
        _celda_resultado(resumen_det, "Exactitud por campo (micro)")
    )
    assert f"campo {campo_det}" in det_guion
    tipo_det = prefijo(
        _celda_resultado(resumen_det, "Exactitud de clasificación (tipo)")
    )
    assert f"tipo {tipo_det}" in det_guion
    precision_det = prefijo(
        _celda_resultado(
            resumen_det, "Precisión de detección de inconsistencias (micro)"
        )
    )
    recall_det = prefijo(
        _celda_resultado(resumen_det, "Recall de detección de inconsistencias (micro)")
    )
    assert f"P/R {precision_det} / {recall_det}" in det_guion
    straight_det = prefijo(
        _celda_resultado(resumen_det, "Tasa straight-through (listo_para_aprobacion)")
    )
    assert f"straight-through {straight_det}" in det_guion
    contratos_det_reporte = re.findall(
        r"Legajos evaluados con contrato generado: \*\*(\d+)\*\*",
        reporte_det,
    )
    assert len(contratos_det_reporte) == 1, (
        "falta el conteo de contratos evaluados de la corrida determinista en el reporte"
    )
    assert (
        _conteo_contratos_evaluados(det_guion) == contratos_det_reporte[0]
    )

    # Narración y subtítulo usan las mismas cifras del reporte vigente.
    legajos, documentos, campos = _tamanos_muestra_reporte(reporte_real)
    assert (
        _tamanos_muestra_reporte(reporte_det)
        == (legajos, documentos, campos)
    )
    assert _contiene_frase(
        real_guion,
        f"N={legajos} Legajos, {documentos} Documentos, {campos} campos",
    )
    assert _contiene_frase(
        narracion_es,
        f"{legajos} legajos sintéticos, {documentos} documentos y {campos} campos",
    )
    assert _contiene_frase(
        subtitulo_en,
        f"{legajos} synthetic cases, {documentos} documents and {campos} fields",
    )
    porcentaje_real = campo_real.split(" = ")[1].split(" %")[0]
    aciertos_real, n_campos_real = campo_real.split(" = ")[0].split("/")
    assert _contiene_frase(
        narracion_es,
        f"{aciertos_real} de {n_campos_real} campos correctos ({porcentaje_real} %)",
    )
    assert _contiene_frase(
        subtitulo_en,
        f"{aciertos_real} of {n_campos_real} fields correct ({porcentaje_real}%)",
    )
    assert _contiene_frase(
        narracion_es,
        f"{revision_real.replace('/', ' de ')} legajos requirieron revisión",
    )
    errores_por_paso = _errores_por_paso(reporte_real)
    assert sum(errores_por_paso.values()) == int(error_real.split("/")[0])
    errores_extraccion = errores_por_paso.get("extraccion", 0)
    assert _contiene_frase(
        narracion_es, f"{errores_extraccion} fallaron en Extracción"
    )
    assert _contiene_frase(
        subtitulo_en,
        f"{revision_real.replace('/', ' of ')} cases needed review",
    )
    assert _contiene_frase(
        subtitulo_en, f"{errores_extraccion} failed in Extraction"
    )
    contratos_real = contratos_real_reporte[0]
    assert _conteo_contratos_evaluados(real_guion) == contratos_real
    assert _conteo_contratos_evaluados(narracion_es) == contratos_real
    assert (
        _conteo_contratos_evaluados(subtitulo_en, "contracts evaluated")
        == contratos_real
    )
    fila_tradeoff = next(
        linea for linea in guion.splitlines() if linea.startswith("| **2:20")
    )
    assert _contiene_frase(fila_tradeoff, revision_real.replace("/", " de "))
    assert _contiene_frase(fila_tradeoff, revision_real.replace("/", " of "))

    # El cierre grabado habla de límites/próximos pasos del proyecto, no del
    # estado de producción del video (que vive solo en el encabezado).
    fila_cierre = next(
        linea for linea in guion.splitlines() if linea.startswith("| **2:40")
    )
    assert _contiene_frase(
        narracion_es,
        "El costo list_cost del proveedor está en pantalla, no es una factura.",
    )
    assert _contiene_frase(
        subtitulo_en,
        "The provider's list_cost is on screen, not an invoice.",
    )
    assert _contiene_frase(fila_cierre, f"N={legajos} sintéticos")
    for estado_video in (
        re.compile(
            r"pendiente de (?:producción|grabación|aprobación|decisión)",
            re.IGNORECASE,
        ),
        re.compile(
            r"pending (?:owner|production|recording|approval|decision)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:aprobación|decisión|grabación|producción) del owner",
            re.IGNORECASE,
        ),
        re.compile(
            r"owner (?:approval|decision|production|recording)",
            re.IGNORECASE,
        ),
    ):
        assert estado_video.search(fila_cierre) is None, (
            f"estado de producción del video en el cierre grabado: {estado_video.pattern}"
        )


def test_contiene_frase_permite_puntuacion_final_y_rechaza_digitos_extra() -> None:
    assert _contiene_frase(
        "2 failed in Extraction. No contracts were evaluated.",
        "2 failed in Extraction",
    )
    assert _contiene_frase(
        "2 failed in Extraction, and no contracts were evaluated.",
        "2 failed in Extraction",
    )
    assert not _contiene_frase("12 failed in Extraction.", "2 failed in Extraction")
    assert _contiene_frase("en la corrida real, 28 de 30.", "28 de 30")
    assert _contiene_frase("en la corrida real, 28 de 30 — trade-off", "28 de 30")
    assert not _contiene_frase("en la corrida real, 28 de 300.", "28 de 30")
    assert _contiene_frase("costo USD 0.07246586.", "costo USD 0.07246586")
    assert _contiene_frase(
        "costo USD 0.07246586, no factura", "costo USD 0.07246586"
    )
    assert not _contiene_frase("costo USD 0.072465869", "costo USD 0.07246586")
    assert not _contiene_frase("costo USD 0.07246586.9", "costo USD 0.07246586")


def test_post_publicado_en_rango_con_estado_y_notas_de_publicacion() -> None:
    post = _leer("docs/post.md")
    post_en = _leer("docs/post.en.md")

    palabras_es = _contar_palabras(post)
    assert 800 <= palabras_es <= 1500, f"docs/post.md tiene {palabras_es} palabras"
    palabras_en = _contar_palabras(post_en)
    assert 150 <= palabras_en <= 200, f"docs/post.en.md tiene {palabras_en} palabras"

    # Estado explícito de publicado (26/12/2026): ya no figura como borrador.
    assert "Publicado en LinkedIn el 26/12/2026 (ADR 0004 del hub)" in post
    assert "Borrador — publicar requiere OK del owner" not in post
    assert "## Notas de publicación" in post
    assert "Spanish post published on LinkedIn (26/12/2026)" in post_en
    assert "not published" not in post_en.lower()
    assert "Draft" not in post_en
    assert "https://github.com/JuanAresse/docagent-alquileres" in post_en
    assert "Canales propuestos (no ejecutados)" not in post
    assert "**Canales:** LinkedIn publicado el 26/12/2026" in post
    assert "Dev.to" in post

    # 2-3 títulos alternativos, canales e imágenes/diagramas sugeridos (sin generar).
    titulos = _bloque_entre(post, "**Títulos alternativos:**", "**Resumen / excerpt:**")
    assert 2 <= len(re.findall(r"(?m)^- .+$", titulos)) <= 3
    assert "LinkedIn" in post and "Dev.to" in post
    assert "Imágenes y diagramas sugeridos (sin generar)" in post

    # Contenido mínimo del write-up y sin nombres de clientes.
    for termino in (
        "Recepción",
        "Clasificación",
        "Extracción",
        "Verificación",
        "Generación",
        "Cruce OCR",
        "Confianza",
        "reglas@1",
        "Snapshot aprobado",
        "Auditoría",
        "R01_paquete_completo",
        "R10_confianza_minima",
        "R11_campo_requerido_faltante",
        "Dataset sintético",
        "50 Legajos",
    ):
        assert termino in post, f"falta en el post: {termino}"
    for nombre_cliente in ("Padilla", "Nillo", "SUC"):
        assert not re.search(rf"\b{nombre_cliente}\b", post)
        assert not re.search(rf"\b{nombre_cliente}\b", post_en)


def test_numeros_del_post_coinciden_con_el_reporte_y_los_crudos() -> None:
    post_norm = _normalizar_numeros(_leer("docs/post.md"))
    reporte_norm = _normalizar_numeros(_leer("docs/evaluacion-docagent.md"))

    claves = (
        # Corrida real r2 (N=30 Legajos, 122 Documentos, 582 Campos extraídos esperados).
        "549/582 = 94.3 %",
        "92.1-95.9 %",
        "122/122 = 100.0 %",
        "96.9-100.0 %",
        "114/122 = 93.4 %",
        "87.6-96.6 %",
        "96/123 = 78.0 %",
        "69.9-84.5 %",
        "96/113 = 85.0 %",
        "77.2-90.4 %",
        "0/30 = 0.0 %",
        "0.0-11.4 %",
        "28/30",
        "2/30",
        "123",
        "4.1",
        "3.5",
        "12",
        "0/20 = 0.0 %",
        "0.0-16.1 %",
        "USD 0.07246586",
        "0.07246586",
        "0.06499398",
        "8/12 = 66.7 %",
        "39.1-86.2 %",
        # Corrida determinista.
        "542/582 = 93.1 %",
        "90.8-94.9 %",
        "2/30 = 6.7 %",
        "1.8-21.3 %",
        "USD 0.00",
        # Topes de presupuesto de la corrida real y P6.
        "USD 1.8",
        "USD 0.25",
    )
    for clave in claves:
        assert clave in post_norm, f"falta en el post: {clave}"
        assert clave in reporte_norm, f"falta en el reporte: {clave}"

    # Cifras clave también en los JSON crudos versionados.
    real = json.loads(_leer("docs/eval/real-opencode.json"))
    determinista = json.loads(_leer("docs/eval/determinista.json"))
    rm = real["metricas"]
    dm = determinista["metricas"]

    assert rm["extraccion"]["global"]["aciertos"] == 549
    assert rm["extraccion"]["global"]["n"] == 582
    assert rm["clasificacion"]["tipo"]["accuracy"]["k"] == 122
    assert rm["clasificacion"]["calidad"]["accuracy"]["k"] == 114
    assert rm["deteccion"]["micro"]["tp"] == 96
    assert rm["deteccion"]["micro"]["fp"] == 27
    assert rm["deteccion"]["micro"]["fn"] == 17
    assert rm["deteccion"]["micro"]["precision"]["k"] == 96
    assert rm["deteccion"]["micro"]["precision"]["n"] == 123
    assert rm["deteccion"]["micro"]["recall"]["k"] == 96
    assert rm["deteccion"]["micro"]["recall"]["n"] == 113
    assert rm["deteccion"]["por_regla"]["R10_confianza_minima"]["emitidos"] == 27
    assert rm["flujo"]["estados"]["listo_para_aprobacion"]["proporcion"]["k"] == 0
    assert rm["flujo"]["estados"]["requiere_revision"]["conteo"] == 28
    assert rm["flujo"]["estados"]["error_procesamiento"]["conteo"] == 2
    assert rm["flujo"]["excepciones_abiertas_por_legajo"]["total"] == 123
    assert rm["flujo"]["tasa_fugas"]["k"] == 0
    assert rm["flujo"]["tasa_fugas"]["n"] == 20
    assert rm["documento_generado"]["evaluados"] == 0
    assert rm["costo_latencia"]["por_llamada"]["n"] == 230
    assert rm["costo_latencia"]["por_llamada"]["latencia_proveedor_ms_p50"] is not None
    assert real["corrida_parcial"]["costo_total_usd"] == "0.07246586"
    assert real["corrida_parcial"]["costo_uso_proveedor_usd"] == "0.06499398"
    assert real["condiciones"]["sesion_opencode"] == "eval-real-20261222-r2"
    assert real["condiciones"]["commit"] == "b334faf7daa3b747a94f72298959b2301bdbcb83"
    errores = {
        legajo["legajo_id"]: legajo["error_codigo"]
        for legajo in real["legajos"]
        if legajo["estado_procesamiento"] == "error_procesamiento"
    }
    assert errores == {"eval-013": "respuesta_invalida", "eval-018": "respuesta_invalida"}

    assert dm["extraccion"]["global"]["aciertos"] == 542
    assert dm["extraccion"]["global"]["n"] == 582
    assert dm["flujo"]["estados"]["listo_para_aprobacion"]["proporcion"]["k"] == 2
    assert dm["flujo"]["estados"]["listo_para_aprobacion"]["proporcion"]["n"] == 30
    assert dm["flujo"]["tasa_fugas"]["k"] == 0
    assert dm["documento_generado"]["docx"]["texto_exacto"]["k"] == 0
    assert dm["documento_generado"]["docx"]["texto_exacto"]["n"] == 2
    assert determinista["condiciones"]["commit"] == "b334faf7daa3b747a94f72298959b2301bdbcb83"
    assert dm["costo_latencia"]["por_llamada"]["n"] == 233

    # Composición del Dataset sintético (50 Legajos: 20 dev + 30 eval; 122 Documentos en eval).
    manifiesto = json.loads(_leer("data/sintetico/v1/manifiesto.json"))
    conteos = manifiesto["conteos"]
    assert conteos["legajos_por_split"] == {"dev": 20, "eval": 30}
    assert sum(conteos["legajos_por_split"].values()) == 50
    assert conteos["documentos_por_split"]["eval"] == 122
    assert "50 Legajos (20 `dev`, 30 `eval`)" in post_norm
    assert "122 Documentos" in post_norm
    assert "582 Campos extraídos" in post_norm


def test_numeros_del_readme_p6_coinciden_con_reporte_y_json() -> None:
    readme = _normalizar_numeros(_leer("README.md"))
    reporte = _normalizar_numeros(_leer("docs/evaluacion-durabilidad-p6.md"))
    datos = json.loads(_leer("docs/eval/durabilidad-p6.json"))

    # Cifras P6 clave (N, condiciones e IC Wilson) presentes en README y reporte P6.
    claves = (
        "75/75 = 100.0 %",
        "95.1-100.0 %",
        "6/6 = 100.0 %",
        "61.0-100.0 %",
        "1823.8 / 1874.8",
        "3929.6 / 4099.5",
        "1741.6 / 1859.8",
        "2121.3 / 3419.2",
        "771.9 / 1628.4",
        "3325.7 / 4214.3",
        "3658.2 / 4910.3",
        "30/30 legajos comparados sin diferencias",
        "diferencias_total=0",
        "0.24 / 0.03 / 0",
        "llamadas_proveedor=6",
        "2026-12-22T14:11:12Z",
        "12eebaeaf8761dce6af362a43bbf169556e13711",
    )
    for clave in claves:
        assert clave in readme, f"falta en README (P6): {clave}"
        assert clave in reporte, f"falta en el reporte P6: {clave}"

    # Toda cifra de las tablas de resultados P6 del README debe existir en el reporte P6.
    filas = _tablas_de_resultados(
        readme, '<a id="resultados-p6"></a>', '<a id="evaluacion"></a>'
    )
    assert filas
    celdas_resultado = [
        _resultados_de_fila(fila)
        for fila in filas
        if set(fila.replace("|", "").replace(":", "").replace("-", "").strip())
        and "Métrica" not in fila
    ]
    assert len(celdas_resultado) >= 6
    for celda in celdas_resultado:
        for token in _tokens_numericos(celda):
            assert token in reporte, f"cifra P6 del README ausente del reporte: {token}"

    # El JSON crudo versionado respalda las cifras y condiciones del reporte.
    assert datos["schema_version"] == "durabilidad-p6@1"
    assert datos["condiciones"]["commit"] == "12eebaeaf8761dce6af362a43bbf169556e13711"
    assert datos["condiciones"]["fecha_corrida"] == "2026-12-22T14:11:12Z"
    escenarios = datos["escenarios"]
    assert escenarios["n_por_escenario"] == 3
    assert escenarios["resumen"]["escenarios"] == 25
    assert escenarios["resumen"]["completadas"] == 75
    assert escenarios["resumen"]["repeticiones_totales"] == 75
    assert len(escenarios["escenarios"]) == 25
    no_regresion = datos["no_regresion"]["tasas_0"]
    assert no_regresion["diferencias_total"] == 0
    assert no_regresion["comparados"]["legajos"] == 30
    assert len(no_regresion["detalle_legajos"]) == 30
    assert no_regresion["resumen_funcional"]["contratos"] == 10
    assert datos["sigkill"]["disponible"] is True
    assert datos["sigkill"]["resumen"]["completadas"] == 6
    assert len(datos["sigkill"]["escenarios"]) == 2
    assert [brazo["nombre"] for brazo in datos["benchmark"]["brazos"]] == [
        "A_en_proceso_sqlite",
        "B_en_proceso_postgresql",
        "C_durable_postgresql_worker",
    ]
    assert datos["smoke_real"]["estado"] == "pendiente de clave OpenCode Go"


def test_documentacion_p6_glosario_runbook_adrs_y_guia() -> None:
    glosario = _leer("GLOSSARY.md")
    assert "Durabilidad (P6)" in glosario
    for termino in (
        "Tarea durable",
        "Modo durable",
        "Modo en proceso",
        "Checkpoint",
        "Intento",
        "Arriendo",
        "Época de arriendo",
        "Compuerta de aprobación",
        "Presupuesto por legajo",
        "Reserva de presupuesto",
        "Liquidación",
        "Reserva no liquidada",
        "Reserva liberada",
        "Efecto idempotente",
        "Contexto de traza del legajo",
    ):
        assert termino in glosario, f"falta término en GLOSSARY: {termino}"

    guia = _leer("docs/guia-tecnica.md")
    for fragmento in (
        "Extensión P6",
        "DOCAGENT_EJECUCION=durable",
        "en_proceso",
        "PostgreSQL",
        "tareas_durables",
        "intentos_tarea",
        "reservas_presupuesto",
        "FOR UPDATE SKIP LOCKED",
        "Época",
        "Heartbeat",
        "Fencing",
        "Checkpoints = Pasos P3",
        "Full Jitter",
        "Retry-After",
        "generar_contrato",
        "fecha_emision",
        "normalizar_pdf",
        "NUMERIC(12,6)",
        "no_liquidada",
        "gen_ai.client.inference",
        "NO_CONTENT",
        "harness_durabilidad.py",
        "que no es SLA",
        "no reemplaza",
    ):
        assert fragmento.lower() in guia.lower(), f"falta en guía técnica: {fragmento}"
    for obsoleto in (
        "Hoy una URL que no sea `sqlite:///` falla",
        "PostgreSQL queda para más adelante",
    ):
        assert obsoleto not in guia, f"afirmación obsoleta en guía: {obsoleto}"

    despliegue = _leer("docs/despliegue.md")
    for fragmento in (
        "postgres:17-alpine",
        "worker",
        "otel-collector",
        "observabilidad",
        "DOCAGENT_EJECUCION=durable",
        "DOCAGENT_EJECUCION=durable",
        "pg_dump",
        "pg_restore",
        "docagent_pg",
        "docagent_var",
        "/api/legajos/{id}/ejecucion",
        "docker compose kill worker",
        "docker compose start worker",
        "presupuesto_agotado",
        "no_liquidada",
        "reintento explícito",
        "POST /api/legajos/{id}/procesar",
        "POST /api/legajos/{id}/contrato",
        "docker-compose.sqlite.yml",
        "pendiente de clave OpenCode Go",
        "no se ejecutaron ni se contrataron",
        "0012",
        "0016",
    ):
        assert fragmento.lower() in despliegue.lower(), f"falta en despliegue: {fragmento}"
    assert "P6 no está implementado" not in despliegue
    assert "P6 no implementado" not in despliegue
    assert "P6 (NO implementado" not in despliegue
    assert "P6 no implementado" not in guia
    assert "P6 no implementado" not in glosario

    verificacion = _leer("docs/verificacion-anexo-a.md")
    assert "Implementado en P6" in verificacion
    assert "no implementados" not in verificacion.split("## Decisiones pendientes del owner")[0]
    assert "- [x] **Video de 3 minutos" in verificacion

    for numero in ("0012", "0013", "0014", "0015", "0016"):
        ruta = next((RAIZ_REPO / "docs" / "adr").glob(f"{numero}-*.md"))
        texto = ruta.read_text(encoding="utf-8")
        assert "implementado en p6" in texto.lower()


def test_guion_demo_p6_operativo_sin_video_propio() -> None:
    demo = _leer("docs/demo-p6.md")
    for fragmento in (
        "docker compose up --build -d",
        "make seed",
        "demo-discrepancia",
        "Asignar valor",
        "Aprobar Legajo",
        "Generar contrato",
        "docker compose kill worker",
        "docker compose start worker",
        "/ejecucion",
        "fencing",
        "observabilidad",
        "docker-compose.sqlite.yml",
        "Solo datos sintéticos",
        "no es un video grabado",
        "demo/docagent-demo-3min.mp4",
        "aprobado por el owner el 27/12/2026",
        "no producción",
    ):
        assert fragmento.lower() in demo.lower(), f"falta en demo-p6: {fragmento}"
    assert "docs/demo-p6.md" in _leer("README.md")
    assert "demo-p6.md" in _leer("docs/despliegue.md")
    assert "demo-p6.md" in _leer("docs/guia-tecnica.md")
    for destino in _enlaces_relativos("docs/demo-p6.md"):
        assert ((RAIZ_REPO / "docs") / destino).exists(), f"enlace roto en demo: {destino}"


def test_documentacion_p6_sin_secretos_ni_credenciales_reales() -> None:
    archivos = (
        "README.md",
        "README.en.md",
        "GLOSSARY.md",
        "docs/guia-tecnica.md",
        "docs/despliegue.md",
        "docs/demo-p6.md",
        "docs/evaluacion-durabilidad-p6.md",
        "docs/verificacion-anexo-a.md",
        ".env.example",
        "docker-compose.yml",
        "docker-compose.sqlite.yml",
        ".github/workflows/ci.yml",
    )
    for archivo in archivos:
        texto = _leer(archivo)
        assert re.search(r"sk-[A-Za-z0-9_-]{16,}", texto) is None, f"clave en {archivo}"
        assert (
            re.search(r"OPENCODE_API_KEY\s*=\s*[A-Za-z0-9_-]{8,}", texto) is None
        ), f"OPENCODE_API_KEY con valor en {archivo}"
        assert (
            re.search(
                r"postgres(?:ql)?://(?!docagent:docagent@)[A-Za-z0-9_.-]+:[^@\s$]+@",
                texto,
            )
            is None
        ), f"URL PostgreSQL con credenciales no-demo en {archivo}"
    for archivo in ("README.md", "docs/despliegue.md", "docs/guia-tecnica.md"):
        texto = _leer(archivo)
        for coincidencia in re.finditer(
            r"postgresql://[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+@", texto
        ):
            assert coincidencia.group(0) == "postgresql://docagent:docagent@", archivo
    env = _leer(".env.example")
    for linea in env.splitlines():
        if linea.strip().startswith("OPENCODE_API_KEY="):
            assert linea.split("=", 1)[1].strip() == ""
    # El post está publicado.
    assert "## Notas de publicación" in _leer("docs/post.md")


def test_documentacion_refleja_post_publicado() -> None:
    readme = _leer("README.md")
    readme_en = _leer("README.en.md")
    demo = " ".join(_leer("docs/demo-p6.md").split())
    verificacion = _leer("docs/verificacion-anexo-a.md")
    post = _leer("docs/post.md")
    post_en = _leer("docs/post.en.md")

    assert "El post se publicó en LinkedIn el 26/12/2026" in readme
    assert "publicación pendiente de OK del owner" not in readme
    assert "[Borrador del post]" not in readme
    assert "post published on LinkedIn (26/12/2026)" in readme_en
    assert "post draft pending owner OK" not in readme_en
    assert "El post se publicó en LinkedIn el 26/12/2026." in demo
    assert "El post sigue como borrador" not in demo
    assert "no implica video grabado ni publicación del video." in demo
    assert "| Publicación del repo/demo/post | `[x]`" in verificacion
    assert "| Post/write-up «De OCR + formularios a un pipeline agéntico…» | `[x]`" in verificacion
    assert "**Post publicado en LinkedIn el 26/12/2026**" in verificacion
    assert "quedan como referencias en el repo" in verificacion
    assert "publicación pendiente de OK del owner" not in verificacion
    assert "no se publicó ni anunció" not in verificacion
    # Sin URL inventada del post de LinkedIn.
    assert "linkedin.com" not in (post + post_en).lower()
