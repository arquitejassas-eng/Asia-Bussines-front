"""El tornillo con capuchón se vende en dos líneas: el tornillo y el capuchón.

Pasó (cotizaciones 4283 y 4145) que la línea decía «TORNILLO ... CAPUCHON
ROJO» pero solo tenía el tornillo: salieron los tornillos y los capuchones
nunca se descontaron. Si una línea habla de capuchón, la cotización tiene que
llevar un capuchón como producto. Se reconoce también mal escrito
(«capucjon», «kapuchon», «capuchom», «capuchnes»...)."""

import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.producto import Producto

# Los capuchones tienen códigos cortos CP + color (CPR rojo, CPA azul, CPT terracota…).
_CODIGO_CAPUCHON = re.compile(r"^CP[A-Z]{1,3}$")
_FORMAS = ("CAPUCHON", "CAPUCHO", "CAPUCHONES")


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.upper()) if unicodedata.category(c) != "Mn")


def _distancia(a: str, b: str) -> int:
    previa = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(previa[j] + 1, actual[j - 1] + 1, previa[j - 1] + (ca != cb)))
        previa = actual
    return previa[-1]


def _es_capuchon(palabra: str) -> bool:
    if "CAPUCH" in palabra:
        return True
    # Una o dos letras mal (o de más / de menos) en una palabra de 6 a 11 letras.
    if not 6 <= len(palabra) <= 11:
        return False
    return any(_distancia(palabra, forma) <= (1 if len(palabra) <= 7 else 2) for forma in _FORMAS)


def menciona_capuchon(texto: str) -> bool:
    """True si el texto pide capuchón (y no dice «sin capuchón»)."""
    palabras = re.findall(r"[A-Z]+", _sin_tildes(texto or ""))
    for i, palabra in enumerate(palabras):
        if _es_capuchon(palabra) and not (i > 0 and palabras[i - 1] == "SIN"):
            return True
    return False


def exigir_linea_de_capuchon(db: Session, items) -> None:
    ids = {l.producto_id for l in items if getattr(l, "producto_id", None)}
    productos = {i: (c or "", d or "") for i, c, d in
                 db.query(Producto.id, Producto.codigo, Producto.descripcion).filter(Producto.id.in_(ids)).all()} if ids else {}
    if any(_CODIGO_CAPUCHON.match(c.strip().upper()) or "CAPUCH" in _sin_tildes(d) for c, d in productos.values()):
        return
    for linea in items:
        texto = getattr(linea, "descripcion", "") or ""
        if menciona_capuchon(texto):
            raise HTTPException(
                status_code=400,
                detail=f"La línea «{texto.strip()[:70]}» dice capuchón, pero la cotización no tiene el capuchón: "
                       "agrégalo como otra línea (con su código y la misma cantidad).",
            )
