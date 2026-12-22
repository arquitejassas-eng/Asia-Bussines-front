"""Nombre oficial del modelo de una teja a partir de lo que se escribe.

"arqui", "Arq.", "arquitectónica" -> ARQUITECTONICA; "super", "Super Mil"
-> SUPERMIL; "master" -> MASTERMIL; "colonial" -> COLONIAL. Lo demás queda tal cual, en
mayúsculas. Así el stock de un mismo modelo cae siempre en la misma tarjeta
aunque cada quien lo escriba distinto. Misma lista en src/Utils/teja.ts.
"""

import re

from app.services.clasificacion import normalizar_texto

# Nombre oficial -> cómo puede empezar lo que se escribe (sin tildes ni espacios).
MODELOS_TEJA: dict[str, tuple[str, ...]] = {
    "ARQUITECTONICA": ("arq",),
    "SUPERMIL": ("super",),
    "MASTERMIL": ("master",),
    "COLONIAL": ("colon",),
}


def modelo_en_descripcion(texto: str | None) -> str:
    """El modelo que trae escrito una línea de cotización, ej. "11 TEJAS DE
    5.10 MTR ARQUITECTONICA CAL 31..." -> ARQUITECTONICA; "60 UNIDADES MASTER
    MIL..." -> MASTERMIL. "" si no nombra ningún modelo conocido."""
    for palabra in normalizar_texto(texto).split():
        compacta = "".join(c for c in palabra if c.isalnum())
        for nombre, comienzos in MODELOS_TEJA.items():
            if compacta.startswith(comienzos):
                return nombre
    return ""


def normalizar_modelo_teja(texto: str | None) -> str:
    compacto = "".join(c for c in normalizar_texto(texto) if c.isalnum())
    if not compacto:
        return ""
    for nombre, comienzos in MODELOS_TEJA.items():
        if compacto.startswith(comienzos):
            return nombre
    return " ".join(str(texto).split()).upper()


# Código de teja: [2]T + letra del modelo + letra del color + RAL...
# (TAR30020 = arquitectónica roja; 2TCR30020 = colonial roja de segunda).
_MODELO_EN_CODIGO = re.compile(r"^2?T([ASCM])[A-Z]\d")
_MODELO_POR_LETRA = {"A": "ARQUITECTONICA", "S": "SUPERMIL", "C": "COLONIAL", "M": "MASTERMIL"}


def modelo_desde_codigo(codigo: str | None) -> str:
    """2TAA50030,25-1,40 -> ARQUITECTONICA; 2TCR30020,34-1,50 -> COLONIAL. "" si el código no lo dice."""
    m = _MODELO_EN_CODIGO.match((codigo or "").strip().upper())
    return _MODELO_POR_LETRA[m.group(1)] if m else ""


def modelo_de_teja(codigo: str | None, descripcion: str | None) -> str:
    """El modelo de una teja que llegó sin él: por su código o, si no, por su descripción."""
    return modelo_desde_codigo(codigo) or modelo_en_descripcion(descripcion)
