"""Configuración de DocAgent, validada al arrancar con pydantic-settings.

Las variables de entorno llevan el prefijo ``DOCAGENT_`` salvo las del
Proveedor OpenCode Go (``OPENCODE_GO_BASE_URL``, ``OPENCODE_API_KEY`` y
``OPENCODE_SESSION_ID``), que se leen tal cual las documenta la spec. La clave
es un ``SecretStr``: nunca aparece en ``repr``, ``str`` ni serializaciones.

Archivos de entorno (de menor a mayor prioridad): ``../.env.local`` (el
``.env.local`` del hub cuando el repo vive en ``portafolio-ai/docagent-alquileres``),
``.env`` del directorio actual y ``.env.local`` del directorio actual; las
variables de entorno del proceso ganan a todos. Los tests construyen Settings
con ``_env_file=None`` y trabajan en un directorio temporal aislado.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from docagent.db.url import (
    UrlBaseDatosInvalida,
    construir_url_postgresql,
    es_url_postgresql,
    validar_url_base_datos,
)

if TYPE_CHECKING:
    from docagent.verificacion.config import ConfigReglas

_RE_SESSION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
HOSTS_LOOPBACK: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def validar_url_base_proveedor(valor: str) -> str:
    """Valida ``OPENCODE_GO_BASE_URL`` y devuelve la URL normalizada sin ``/`` final.

    Exige ``https://`` salvo hosts loopback (``localhost``, ``127.0.0.1``,
    ``::1``) donde se permite ``http://`` para tests con servidor local; así la
    clave nunca viaja en claro a un host remoto. Rechaza la Console paga
    (``/inference/openai/v1``).
    """
    limpio = valor.strip().rstrip("/")
    partes = urlsplit(limpio)
    if partes.scheme not in {"http", "https"} or not partes.netloc or not partes.hostname:
        raise ValueError("OPENCODE_GO_BASE_URL debe ser una URL http(s) válida.")
    if partes.scheme == "http" and partes.hostname.lower() not in HOSTS_LOOPBACK:
        raise ValueError(
            "OPENCODE_GO_BASE_URL debe usar https:// para hosts remotos (solo se admite "
            "http:// en hosts loopback como localhost, 127.0.0.1 o [::1] para tests locales)."
        )
    if partes.path.rstrip("/").endswith("/inference/openai/v1"):
        raise ValueError(
            "OPENCODE_GO_BASE_URL debe usar el endpoint Go (/inference/go/openai/v1); "
            "/inference/openai/v1 es la Console paga por uso."
        )
    return limpio


class PrecioModelo(BaseModel):
    """Precio de lista de un modelo en USD por millón de tokens."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entrada: Decimal = Field(ge=0, allow_inf_nan=False)
    salida: Decimal = Field(ge=0, allow_inf_nan=False)


def _precios_por_defecto() -> dict[str, PrecioModelo]:
    return {
        "deepseek-v4.1-flash": PrecioModelo(
            entrada=Decimal("0.15"), salida=Decimal("0.60")
        )
    }


class Settings(BaseSettings):
    """Configuración inmutable de la aplicación."""

    model_config = SettingsConfigDict(
        env_file=("../.env.local", ".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        populate_by_name=True,
    )

    db_url: str = Field(
        default="sqlite:///./var/docagent.db",
        validation_alias="DOCAGENT_DB_URL",
        description=(
            "URL de la base. En proceso: sqlite:///<ruta>; durable: postgresql://... "
            "Si falta en modo durable se construye desde DOCAGENT_DB_HOST/PORT/NAME/USER/PASSWORD."
        ),
    )
    db_host: str = Field(
        default="localhost",
        validation_alias="DOCAGENT_DB_HOST",
        description=(
            "Host PostgreSQL para construir DOCAGENT_DB_URL cuando no está definida "
            "(el Compose fija db)."
        ),
    )
    db_port: int = Field(
        default=5432,
        validation_alias="DOCAGENT_DB_PORT",
        description="Puerto PostgreSQL para construir DOCAGENT_DB_URL cuando no está definida.",
    )
    db_name: str = Field(
        default="docagent",
        validation_alias="DOCAGENT_DB_NAME",
        description="Nombre de la base PostgreSQL usada al construir la URL (default demo).",
    )
    db_user: str = Field(
        default="docagent",
        validation_alias="DOCAGENT_DB_USER",
        description="Usuario PostgreSQL usado al construir la URL (default demo).",
    )
    db_password: SecretStr = Field(
        default=SecretStr("docagent"),
        validation_alias="DOCAGENT_DB_PASSWORD",
        description=(
            "Contraseña PostgreSQL (default demo) usada al construir la URL; se "
            "percent-encodea y se redacta en logs."
        ),
    )
    ejecucion: Literal["en_proceso", "durable"] = Field(
        default="en_proceso",
        validation_alias="DOCAGENT_EJECUCION",
        description=(
            "Modo de ejecución del pipeline: en_proceso (SQLite) o durable "
            "(PostgreSQL + worker)."
        ),
    )
    durable_arriendo_segundos: float = Field(
        default=30.0,
        validation_alias="DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS",
        description="Duración del arriendo de una tarea durable (segundos).",
    )
    durable_heartbeat_segundos: float = Field(
        default=10.0,
        validation_alias="DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS",
        description="Intervalo del heartbeat del worker durable (segundos).",
    )
    durable_sondeo_segundos: float = Field(
        default=1.0,
        validation_alias="DOCAGENT_DURABLE_SONDEO_SEGUNDOS",
        description="Espera entre sondeos del worker cuando no hay tareas (segundos).",
    )
    durable_espera_segundos: float = Field(
        default=60.0,
        validation_alias="DOCAGENT_DURABLE_ESPERA_SEGUNDOS",
        description="Timeout de la API esperando una tarea durable (segundos).",
    )
    durable_espera_intervalo_segundos: float = Field(
        default=0.05,
        validation_alias="DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS",
        description="Intervalo de sondeo de la API esperando una tarea durable (segundos).",
    )
    durable_max_intentos_paso: int = Field(
        default=5,
        validation_alias="DOCAGENT_DURABLE_MAX_INTENTOS_PASO",
        description=(
            "Máximo de intentos de un Paso durable ante errores transitorios "
            "(incluye intentos abandonados por vencimiento de arriendo)."
        ),
    )
    durable_backoff_base_segundos: float = Field(
        default=1.0,
        validation_alias="DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS",
        description="Base del backoff exponencial Full Jitter de reintentos (segundos).",
    )
    durable_backoff_tope_segundos: float = Field(
        default=60.0,
        validation_alias="DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS",
        description="Tope máximo del delay de reintentos y del piso Retry-After (segundos).",
    )
    data_dir: Path = Field(
        default=Path("var/datos"),
        validation_alias="DOCAGENT_DATA_DIR",
        description="Directorio de datos (originales direccionados por hash y artefactos).",
    )
    proveedor: Literal["falso", "opencode-go"] = Field(
        default="falso",
        validation_alias="DOCAGENT_PROVEEDOR",
        description="Proveedor de clasificación/extracción: falso | opencode-go.",
    )
    ocr: Literal["tesseract", "falso"] = Field(
        default="tesseract",
        validation_alias="DOCAGENT_OCR",
        description="Motor OCR del Paso Extracción: tesseract | falso.",
    )
    ocr_idioma: str = Field(
        default="spa",
        validation_alias="DOCAGENT_OCR_IDIOMA",
        description="Idioma de Tesseract (p. ej. spa, spa+eng).",
    )
    fixtures_falso: Path | None = Field(
        default=None,
        validation_alias="DOCAGENT_FIXTURES_FALSO",
        description=(
            "Ruta opcional a un JSON de fixtures de ProveedorFalso (clave SHA-256). "
            "Vacío = comportamiento actual sin fixtures."
        ),
    )
    fixtures_ocr: Path | None = Field(
        default=None,
        validation_alias="DOCAGENT_FIXTURES_OCR",
        description=(
            "Ruta opcional a un JSON de fixtures de OcrFalso (clave SHA-256). "
            "Vacío = comportamiento actual sin fixtures."
        ),
    )
    opencode_go_base_url: str = Field(
        default="https://opencode.ai/inference/go/openai/v1",
        validation_alias="OPENCODE_GO_BASE_URL",
    )
    opencode_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="OPENCODE_API_KEY",
        description="Secreto opcional del Proveedor real; nunca se imprime ni persiste.",
    )
    opencode_session_id: str | None = Field(
        default=None,
        validation_alias="OPENCODE_SESSION_ID",
        description="Id estable opcional para el header x-opencode-session (no es secreto).",
    )
    modelo_clasificacion: str = Field(
        default="deepseek-v4.1-flash",
        validation_alias="DOCAGENT_MODELO_CLASIFICACION",
    )
    modelo_extraccion: str = Field(
        default="deepseek-v4.1-flash",
        validation_alias="DOCAGENT_MODELO_EXTRACCION",
    )
    max_paginas_envio: int = Field(
        default=5,
        validation_alias="DOCAGENT_MAX_PAGINAS_ENVIO",
        description="Máximo de páginas de un documento que se envían al Proveedor por llamada.",
    )
    max_tokens_respuesta: int = Field(
        default=2048,
        validation_alias="DOCAGENT_MAX_TOKENS",
        description="Máximo de tokens de salida pedido al Proveedor (max_tokens).",
    )
    precios_usd_por_millon: Annotated[dict[str, PrecioModelo], NoDecode] = Field(
        default_factory=_precios_por_defecto,
        validation_alias="DOCAGENT_PRECIOS_USD_POR_MILLON",
        description="Tabla de precios USD por millón de tokens (entrada/salida) por modelo.",
    )
    operador: str = Field(
        default="operador-demo",
        validation_alias="DOCAGENT_OPERADOR",
        description="Operador activo en modo demo (sin autenticación real en v1).",
    )
    presupuesto_usd_corrida: Decimal = Field(
        default=Decimal("3.00"),
        validation_alias="DOCAGENT_PRESUPUESTO_USD_CORRIDA",
    )
    presupuesto_usd_legajo: Decimal = Field(
        default=Decimal("0.25"),
        validation_alias="DOCAGENT_PRESUPUESTO_USD_LEGAJO",
    )
    max_tamano_archivo_mb: int = Field(
        default=20,
        validation_alias="DOCAGENT_MAX_TAMANO_ARCHIVO_MB",
    )
    factor_ingreso_minimo: Decimal = Field(
        default=Decimal("3"),
        validation_alias="DOCAGENT_FACTOR_INGRESO_MINIMO",
        description="Factor mínimo de ingreso neto sobre el monto del alquiler (reglas@1).",
    )
    max_antiguedad_recibo_dias: int = Field(
        default=60,
        validation_alias="DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS",
        description="Antigüedad máxima del recibo de sueldo en días (reglas@1).",
    )
    tolerancia_ingreso_declarado: Decimal = Field(
        default=Decimal("0.05"),
        validation_alias="DOCAGENT_TOLERANCIA_INGRESO_DECLARADO",
        description="Tolerancia relativa entre ingreso declarado y recibo (reglas@1).",
    )
    otel_habilitado: bool = Field(
        default=False,
        validation_alias="DOCAGENT_OTEL_HABILITADO",
        description=(
            "Habilita la exportación OTLP por lotes de trazas hacia un colector "
            "OpenTelemetry opcional. Deshabilitado no exporta ni requiere colector."
        ),
    )
    otel_endpoint: str = Field(
        default="http://localhost:4318/v1/traces",
        validation_alias="DOCAGENT_OTEL_ENDPOINT",
        description="Endpoint HTTP(S) OTLP/traces del colector (p. ej. .../v1/traces).",
    )
    otel_service_name_api: str = Field(
        default="docagent-api",
        validation_alias="DOCAGENT_OTEL_SERVICE_NAME_API",
        description="Valor de service.name para los spans de la API.",
    )
    otel_service_name_worker: str = Field(
        default="docagent-worker",
        validation_alias="DOCAGENT_OTEL_SERVICE_NAME_WORKER",
        description="Valor de service.name para los spans del worker durable.",
    )
    otel_timeout_segundos: float = Field(
        default=2.0,
        validation_alias="DOCAGENT_OTEL_TIMEOUT_SEGUNDOS",
        description="Timeout de exportación OTLP por lotes (no bloquea el dominio).",
    )

    @model_validator(mode="before")
    @classmethod
    def _componer_db_url(cls, data: Any) -> Any:
        """Construye la URL PostgreSQL desde componentes si ``DOCAGENT_DB_URL`` falta.

        ``DOCAGENT_DB_URL`` explícita siempre tiene prioridad (comportamiento P3).
        Sin ella: en modo durable la URL se arma con
        ``DOCAGENT_DB_HOST/PORT/NAME/USER/PASSWORD`` percent-encodeando las
        credenciales; en modo en_proceso se conserva el default SQLite.
        """
        if not isinstance(data, dict):
            return data
        if data.get("DOCAGENT_DB_URL") is not None or data.get("db_url") is not None:
            return data
        datos = dict(data)

        def _componente(campo: str, alias: str, defecto: object) -> object:
            if data.get(alias) is not None:
                return data[alias]
            if data.get(campo) is not None:
                return data[campo]
            return defecto

        ejecucion = _componente("ejecucion", "DOCAGENT_EJECUCION", "en_proceso")
        if ejecucion == "durable":
            password_crudo = _componente("db_password", "DOCAGENT_DB_PASSWORD", "docagent")
            password = (
                password_crudo.get_secret_value()
                if isinstance(password_crudo, SecretStr)
                else str(password_crudo)
            )
            host = _componente("db_host", "DOCAGENT_DB_HOST", "localhost")
            puerto = _componente("db_port", "DOCAGENT_DB_PORT", 5432)
            nombre = _componente("db_name", "DOCAGENT_DB_NAME", "docagent")
            usuario = _componente("db_user", "DOCAGENT_DB_USER", "docagent")
            try:
                datos["db_url"] = construir_url_postgresql(
                    host=str(host),
                    puerto=puerto if isinstance(puerto, int | str) else str(puerto),
                    nombre=str(nombre),
                    usuario=str(usuario),
                    password=password,
                )
            except UrlBaseDatosInvalida as exc:
                raise ValueError(str(exc)) from exc
        else:
            datos["db_url"] = "sqlite:///./var/docagent.db"
        return datos

    @field_validator("db_host", "db_name", "db_user")
    @classmethod
    def _db_componente_no_vacio(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("Los componentes de conexión PostgreSQL no pueden estar vacíos.")
        return limpio

    @field_validator("db_port")
    @classmethod
    def _db_puerto_valido(cls, valor: int) -> int:
        if not 1 <= valor <= 65535:
            raise ValueError("DOCAGENT_DB_PORT debe ser un entero entre 1 y 65535.")
        return valor

    @field_validator("db_password")
    @classmethod
    def _db_password_no_vacia(cls, valor: SecretStr) -> SecretStr:
        if valor.get_secret_value() == "":
            raise ValueError("DOCAGENT_DB_PASSWORD no puede estar vacía.")
        return valor

    @field_validator("db_url")
    @classmethod
    def _validar_db_url(cls, valor: str) -> str:
        try:
            validar_url_base_datos(valor)
        except UrlBaseDatosInvalida as exc:
            raise ValueError(str(exc)) from exc
        return valor

    @field_validator(
        "durable_arriendo_segundos",
        "durable_heartbeat_segundos",
        "durable_sondeo_segundos",
        "durable_espera_segundos",
        "durable_espera_intervalo_segundos",
        "durable_backoff_base_segundos",
        "durable_backoff_tope_segundos",
    )
    @classmethod
    def _durable_positivo(cls, valor: float) -> float:
        if not (valor > 0):
            raise ValueError("Los tiempos durables deben ser mayores que cero.")
        return valor

    @field_validator("durable_max_intentos_paso")
    @classmethod
    def _durable_intentos_positivo(cls, valor: int) -> int:
        if valor <= 0:
            raise ValueError(
                "DOCAGENT_DURABLE_MAX_INTENTOS_PASO debe ser un entero mayor que cero."
            )
        return valor

    @field_validator("data_dir", mode="before")
    @classmethod
    def _validar_data_dir(cls, valor: object) -> object:
        if isinstance(valor, str) and not valor.strip():
            raise ValueError("DOCAGENT_DATA_DIR no puede estar vacío.")
        return valor

    @field_validator("fixtures_falso", "fixtures_ocr", mode="before")
    @classmethod
    def _normalizar_ruta_fixtures(cls, valor: object) -> object:
        if valor is None:
            return None
        if isinstance(valor, str):
            limpio = valor.strip()
            return Path(limpio) if limpio else None
        return valor

    @field_validator("opencode_go_base_url")
    @classmethod
    def _validar_url_proveedor(cls, valor: str) -> str:
        return validar_url_base_proveedor(valor)

    @field_validator("otel_endpoint")
    @classmethod
    def _validar_otel_endpoint(cls, valor: str) -> str:
        limpio = valor.strip()
        partes = urlsplit(limpio)
        if partes.scheme not in {"http", "https"} or not partes.netloc or not partes.hostname:
            raise ValueError(
                "DOCAGENT_OTEL_ENDPOINT debe ser una URL http(s) válida con host "
                "(por ejemplo http://localhost:4318/v1/traces)."
            )
        return limpio

    @field_validator("otel_service_name_api", "otel_service_name_worker")
    @classmethod
    def _validar_otel_service_name(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("Los nombres de servicio OTel no pueden estar vacíos.")
        if len(limpio) > 128:
            raise ValueError("Los nombres de servicio OTel no pueden superar 128 caracteres.")
        return limpio

    @field_validator("otel_timeout_segundos")
    @classmethod
    def _validar_otel_timeout(cls, valor: float) -> float:
        if not (valor > 0) or not math.isfinite(valor):
            raise ValueError(
                "DOCAGENT_OTEL_TIMEOUT_SEGUNDOS debe ser un número finito mayor que cero."
            )
        return valor

    @field_validator("opencode_api_key", mode="before")
    @classmethod
    def _normalizar_clave(cls, valor: object) -> object:
        if isinstance(valor, str) and not valor.strip():
            return None
        return valor

    @field_validator("opencode_session_id", mode="before")
    @classmethod
    def _normalizar_session_id(cls, valor: object) -> object:
        if valor is None:
            return None
        if isinstance(valor, str):
            limpio = valor.strip()
            if not limpio:
                return None
            if not _RE_SESSION_ID.fullmatch(limpio):
                raise ValueError(
                    "OPENCODE_SESSION_ID solo admite letras, dígitos, '.', '_', ':', '-' "
                    "(1 a 128 caracteres, sin espacios)."
                )
            return limpio
        raise ValueError("OPENCODE_SESSION_ID debe ser texto.")

    @field_validator("max_paginas_envio", "max_tokens_respuesta")
    @classmethod
    def _entero_positivo(cls, valor: int) -> int:
        if valor <= 0:
            raise ValueError("El valor debe ser un entero mayor que cero.")
        return valor

    @field_validator("precios_usd_por_millon", mode="before")
    @classmethod
    def _parsear_tabla_precios(cls, valor: object) -> object:
        if isinstance(valor, str):
            limpio = valor.strip()
            if not limpio:
                return {}
            try:
                valor = json.loads(limpio)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "DOCAGENT_PRECIOS_USD_POR_MILLON debe ser un objeto JSON válido "
                    '({"modelo": {"entrada": 0.15, "salida": 0.60}}).'
                ) from exc
        if isinstance(valor, dict):
            normalizada: dict[str, object] = {}
            for modelo, precio in valor.items():
                if not isinstance(modelo, str) or not modelo.strip():
                    raise ValueError(
                        "Los nombres de modelo de la tabla de precios no pueden estar vacíos."
                    )
                normalizada[modelo.strip()] = precio
            return normalizada
        return valor

    @field_validator("modelo_clasificacion", "modelo_extraccion", "operador", "ocr_idioma")
    @classmethod
    def _texto_no_vacio(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("El valor no puede estar vacío.")
        return limpio

    @field_validator("ocr_idioma")
    @classmethod
    def _idioma_ocr_valido(cls, valor: str) -> str:
        permitido = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_+.-")
        if any(caracter not in permitido for caracter in valor):
            raise ValueError(
                "DOCAGENT_OCR_IDIOMA solo admite letras, dígitos, '_', '+', '.' y '-'."
            )
        return valor

    @field_validator("presupuesto_usd_corrida", "presupuesto_usd_legajo")
    @classmethod
    def _presupuesto_positivo(cls, valor: Decimal) -> Decimal:
        if not valor.is_finite() or valor <= 0:
            raise ValueError("El presupuesto debe ser un monto decimal finito mayor que cero.")
        return valor

    @field_validator("max_tamano_archivo_mb")
    @classmethod
    def _tamano_positivo(cls, valor: int) -> int:
        if valor <= 0:
            raise ValueError("DOCAGENT_MAX_TAMANO_ARCHIVO_MB debe ser un entero mayor que cero.")
        return valor

    @field_validator("factor_ingreso_minimo")
    @classmethod
    def _factor_ingreso_valido(cls, valor: Decimal) -> Decimal:
        if not valor.is_finite() or valor <= 0:
            raise ValueError(
                "DOCAGENT_FACTOR_INGRESO_MINIMO debe ser un decimal finito mayor que cero."
            )
        return valor

    @field_validator("max_antiguedad_recibo_dias")
    @classmethod
    def _antiguedad_recibo_valida(cls, valor: int) -> int:
        if valor < 0:
            raise ValueError(
                "DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS debe ser un entero mayor o igual a cero."
            )
        return valor

    @field_validator("tolerancia_ingreso_declarado")
    @classmethod
    def _tolerancia_ingreso_valida(cls, valor: Decimal) -> Decimal:
        if not valor.is_finite() or valor < 0:
            raise ValueError(
                "DOCAGENT_TOLERANCIA_INGRESO_DECLARADO debe ser un decimal finito "
                "mayor o igual a cero."
            )
        return valor

    def config_reglas(self) -> ConfigReglas:
        """Configuración versionada de reglas ``reglas@1`` derivada de Settings."""
        from docagent.verificacion.config import ConfigReglas

        return ConfigReglas(
            factor_ingreso_minimo=self.factor_ingreso_minimo,
            max_antiguedad_recibo_dias=self.max_antiguedad_recibo_dias,
            tolerancia_ingreso_declarado=self.tolerancia_ingreso_declarado,
        )

    @model_validator(mode="after")
    def _legajo_no_supera_corrida(self) -> Settings:
        if self.presupuesto_usd_legajo > self.presupuesto_usd_corrida:
            raise ValueError(
                "DOCAGENT_PRESUPUESTO_USD_LEGAJO no puede superar DOCAGENT_PRESUPUESTO_USD_CORRIDA."
            )
        if not (self.durable_heartbeat_segundos < self.durable_arriendo_segundos):
            raise ValueError(
                "DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS debe ser estrictamente menor que "
                "DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS para no perder el arriendo antes del "
                "primer latido."
            )
        if self.ejecucion == "durable":
            if not es_url_postgresql(self.db_url):
                raise ValueError(
                    "En modo durable DOCAGENT_DB_URL debe ser una URL PostgreSQL "
                    "(postgresql://... o postgres://...)."
                )
        elif not self.db_url.startswith("sqlite:///"):
            raise ValueError(
                "En modo en_proceso DOCAGENT_DB_URL debe usar sqlite:///<ruta-de-archivo>; "
                "PostgreSQL requiere DOCAGENT_EJECUCION=durable."
            )
        return self

    def secretos_conocidos(self) -> tuple[str, ...]:
        """Valores secretos a redactar en logs (nunca serializar ni exponer)."""
        secretos: list[str] = []
        if self.opencode_api_key is not None:
            valor = self.opencode_api_key.get_secret_value()
            if valor:
                secretos.append(valor)
        password_db = self.db_password.get_secret_value()
        if password_db and password_db != "docagent":
            secretos.append(password_db)
        try:
            password_url_crudo = urlsplit(self.db_url).password
        except ValueError:
            password_url_crudo = None
        if password_url_crudo:
            for candidato in (password_url_crudo, unquote(password_url_crudo)):
                if candidato and candidato != "docagent" and candidato not in secretos:
                    secretos.append(candidato)
        return tuple(secretos)
