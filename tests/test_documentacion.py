"""Verificación liviana de la documentación de cierre (tickets 14 y 15)."""

from __future__ import annotations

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
    assert "`pendiente de decisión/grabación del owner`" in readme.lower() or (
        "pendiente de decisión/grabación del owner" in readme
    )
    assert "pending" in _leer("README.en.md").lower()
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
        "pending owner decision/recording",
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


def test_video_pendiente_de_owner_y_no_se_declara_grabado() -> None:
    readme = _leer("README.md")
    readme_en = _leer("README.en.md")
    guion = _leer("docs/guion-video.md")
    verificacion = _leer("docs/verificacion-anexo-a.md")

    assert "pendiente" in readme.lower()
    assert "pendiente de decisión/grabación del owner" in readme
    assert "pending owner decision/recording" in readme_en
    assert "VIDEO PENDIENTE DE DECISIÓN/GRABACIÓN DEL OWNER" in guion
    assert "no hay video grabado" in guion
    assert "pendiente de decisión/grabación del owner" in verificacion

    # El ítem de video del Anexo A queda explícitamente abierto.
    assert "- [ ] **Video de 3 minutos" in verificacion
    assert not re.search(r"- \[x\][^\n]*[Vv]ideo", verificacion)
    pendientes = verificacion.split("## Decisiones pendientes del owner", 1)[1]
    assert "Video de 3 minutos" in pendientes
    assert "- [ ] **Video de 3 minutos" in pendientes

    # No se promete un video existente ni se enlazan archivos/URLs de video.
    for texto in (readme, readme_en, guion, verificacion):
        assert not re.search(r"https?://[^\s)]*(?:youtube|youtu\.be|vimeo|\.mp4|\.webm)", texto)
    for destino in _enlaces_relativos("README.md"):
        assert not destino.lower().endswith((".mp4", ".webm", ".mov"))


def test_post_borrador_en_rango_con_estado_y_notas_de_publicacion() -> None:
    post = _leer("docs/post.md")
    post_en = _leer("docs/post.en.md")

    palabras_es = _contar_palabras(post)
    assert 800 <= palabras_es <= 1500, f"docs/post.md tiene {palabras_es} palabras"
    palabras_en = _contar_palabras(post_en)
    assert 150 <= palabras_en <= 200, f"docs/post.en.md tiene {palabras_en} palabras"

    # Estado explícito de borrador: no se declara publicado.
    assert "Borrador — publicar requiere OK del owner (ADR 0004 del hub); no publicado" in post
    assert "## Notas de publicación" in post
    assert "Draft" in post_en and "not published" in post_en
    assert "https://github.com/JuanAresse/docagent-alquileres" in post_en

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
    assert "- [ ] **Video de 3 minutos" in verificacion

    for numero in ("0012", "0013", "0014", "0015", "0016"):
        ruta = next((RAIZ_REPO / "docs" / "adr").glob(f"{numero}-*.md"))
        texto = ruta.read_text(encoding="utf-8")
        assert "implementado en p6" in texto.lower()


def test_guion_demo_p6_operativo_sin_declarar_video_grabado() -> None:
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
        "pendiente de decisión/grabación del owner",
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
    # El post/guion/video no se tocaron en el cierre P6: siguen siendo borradores.
    assert "## Notas de publicación" in _leer("docs/post.md")
    assert "VIDEO PENDIENTE DE DECISIÓN/GRABACIÓN DEL OWNER" in _leer("docs/guion-video.md")
