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


# Teja: [2]T + modelo + color + RAL + ,espesor [-largo]  (2TAA50170,33-2,30).
CODIGO_TEJA = re.compile(r"^(2?)T([ASCM])([A-Z])(\d+),(\d+)(?:-(\d+(?:,\d+)?))?$")
COLOR_POR_LETRA = {"A": "AZUL", "R": "ROJO", "T": "TERRACOTA"}
# Cómo se escribe cada color en una descripción (ROJA/ROJO).
_COLOR_EN_TEXTO = {"A": "AZUL", "R": "ROJ", "T": "TERRACOTA"}
_RAL = re.compile(r"(?<![\d,.])(\d{4})(?![\d,.])")
_ESPESOR = re.compile(r"(?<![\d,.])0[,.](\d{2})(?!\d)")
_LARGO_AL_FINAL = re.compile(r"-\s*(\d+(?:[,.]\d+)?)\s*(?:M|MT|MTS)?\s*$")
_SEGUNDA = re.compile(r"\(2\)|SEGUNDA")


def descripcion_no_corresponde(codigo: str | None, descripcion: str | None) -> str | None:
    """Por qué la descripción de una teja no dice lo mismo que su código
    (otro modelo, color, RAL, espesor, calidad o largo); None si corresponde
    o si el código no es de teja. Formato: "TEJA (2) SUPERMIL AZUL 5017 0,24 - 2,60"."""
    codigo = (codigo or "").strip().upper()
    teja = CODIGO_TEJA.match(codigo)
    if teja is None:
        return None
    segunda, _, color, ral, espesor, largo = teja.groups()
    texto = normalizar_texto(descripcion).upper()
    modelo_codigo = modelo_desde_codigo(codigo)
    modelo_texto = modelo_en_descripcion(descripcion)
    if modelo_texto and modelo_texto != modelo_codigo:
        return f"La descripción dice {modelo_texto} y el código {codigo} es {modelo_codigo}."
    otros = [letra for letra, palabra in _COLOR_EN_TEXTO.items() if letra != color and palabra in texto]
    if otros and _COLOR_EN_TEXTO.get(color, "") not in texto:
        return (f"La descripción dice {COLOR_POR_LETRA[otros[0]]} y el código {codigo} es "
                f"{COLOR_POR_LETRA.get(color, color)} RAL {ral[:4]}.")
    rales = _RAL.findall(texto)
    if rales and ral[:4] not in rales:
        return f"La descripción dice RAL {rales[0]} y el código {codigo} es RAL {ral[:4]}."
    espesores = _ESPESOR.findall(texto)
    if espesores and espesor not in espesores:
        return f"La descripción dice espesor 0,{espesores[0]} y el código {codigo} es de 0,{espesor}."
    if bool(segunda) != bool(_SEGUNDA.search(texto)):
        return (f"El código {codigo} es de segunda: la descripción debe decir (2)." if segunda
                else f"La descripción dice que es de segunda y el código {codigo} es de primera (sin 2T).")
    al_final = _LARGO_AL_FINAL.search(texto)
    if largo and al_final and abs(float(al_final.group(1).replace(",", ".")) - float(largo.replace(",", "."))) > 0.005:
        return f"La descripción dice {al_final.group(1)} m y el código {codigo} es de {largo} m."
    return None
