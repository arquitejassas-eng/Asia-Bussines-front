"""El tornillo con capuchón se vende en dos líneas: el tornillo y el capuchón.

Pasó (cotizaciones 4283 y 4145) que la línea decía «TORNILLO ... CAPUCHON
ROJO» pero solo tenía el tornillo: salieron los tornillos y los capuchones
nunca se descontaron. Si una línea habla de capuchón, la cotización tiene que
llevar un capuchón como producto."""

import re

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.producto import Producto

_MENCIONA = re.compile(r"CAPUCH", re.IGNORECASE)
_SIN = re.compile(r"\bSIN\s+CAPUCH", re.IGNORECASE)
# Los capuchones tienen códigos cortos CP + color (CPR rojo, CPA azul, CPT terracota…).
_CODIGO_CAPUCHON = re.compile(r"^CP[A-Z]{1,3}$")


def exigir_linea_de_capuchon(db: Session, items) -> None:
    ids = {l.producto_id for l in items if getattr(l, "producto_id", None)}
    productos = {i: (c or "", d or "") for i, c, d in
                 db.query(Producto.id, Producto.codigo, Producto.descripcion).filter(Producto.id.in_(ids)).all()} if ids else {}
    if any(_CODIGO_CAPUCHON.match(c.strip().upper()) or _MENCIONA.search(d) for c, d in productos.values()):
        return
    for linea in items:
        texto = getattr(linea, "descripcion", "") or ""
        if _MENCIONA.search(texto) and not _SIN.search(texto):
            raise HTTPException(
                status_code=400,
                detail=f"La línea «{texto.strip()[:70]}» dice capuchón, pero la cotización no tiene el capuchón: "
                       "agrégalo como otra línea (con su código y la misma cantidad).",
            )
