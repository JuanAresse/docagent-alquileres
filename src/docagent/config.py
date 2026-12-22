"""Configuración de DocAgent, validada al arrancar con pydantic-settings.

Las variables de entorno llevan el prefijo ``DOCAGENT_`` salvo las del
Proveedor OpenCode Go (``OPENCODE_GO_BASE_URL`` y ``OPENCODE_API_KEY``), que
se leen tal cual las documenta la spec. La clave es un ``SecretStr``: nunca
aparece en ``repr``, ``str`` ni serializaciones.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from docagent.db.url import UrlBaseDatosInvalida, parsear_url_sqlite

if TYPE_CHECKING:
    from docagent.verificacion.config import ConfigReglas


class Settings(BaseSettings):
    """Configuración inmutable de la aplicación."""

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        populate_by_name=True,
    )

    db_url: str = Field(
        default="sqlite:///./var/docagent.db",
        validation_alias="DOCAGENT_DB_URL",
        description="URL de la base. En v1 solo sqlite:///<ruta-a-archivo>.",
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
    opencode_go_base_url: str = Field(
        default="https://opencode.ai/inference/go/openai/v1",
        validation_alias="OPENCODE_GO_BASE_URL",
    )
    opencode_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="OPENCODE_API_KEY",
        description="Secreto opcional del Proveedor real; nunca se imprime ni persiste.",
    )
    modelo_clasificacion: str = Field(
        default="deepseek-v4.1-flash",
        validation_alias="DOCAGENT_MODELO_CLASIFICACION",
    )
    modelo_extraccion: str = Field(
        default="deepseek-v4.1-flash",
        validation_alias="DOCAGENT_MODELO_EXTRACCION",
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

    @field_validator("db_url")
    @classmethod
    def _validar_db_url(cls, valor: str) -> str:
        try:
            parsear_url_sqlite(valor)
        except UrlBaseDatosInvalida as exc:
            raise ValueError(str(exc)) from exc
        return valor

    @field_validator("data_dir", mode="before")
    @classmethod
    def _validar_data_dir(cls, valor: object) -> object:
        if isinstance(valor, str) and not valor.strip():
            raise ValueError("DOCAGENT_DATA_DIR no puede estar vacío.")
        return valor

    @field_validator("opencode_go_base_url")
    @classmethod
    def _validar_url_proveedor(cls, valor: str) -> str:
        partes = urlsplit(valor)
        if partes.scheme not in {"http", "https"} or not partes.netloc:
            raise ValueError("OPENCODE_GO_BASE_URL debe ser una URL http(s) válida.")
        return valor

    @field_validator("opencode_api_key", mode="before")
    @classmethod
    def _normalizar_clave(cls, valor: object) -> object:
        if isinstance(valor, str) and not valor.strip():
            return None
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
        return self

    def secretos_conocidos(self) -> tuple[str, ...]:
        """Valores secretos a redactar en logs (nunca serializar ni exponer)."""
        if self.opencode_api_key is None:
            return ()
        valor = self.opencode_api_key.get_secret_value()
        return (valor,) if valor else ()
