"""Saldo del kardex: cuánto quedó de un código en una bodega justo después de
cada movimiento.

No se guarda: se calcula hacia atrás desde lo que hay HOY (stock de los
productos, metros disponibles de los rollos), deshaciendo uno a uno los
movimientos más nuevos. Así el saldo de los movimientos recientes siempre
cuadra con el inventario; si alguna vez el stock cambió sin dejar
movimiento, solo los saldos más viejos que ese cambio quedan corridos.
"""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.services.venta_entre_empresas import MOTIVO_COMPRA_OTRA_EMPRESA

# Solo deja constancia (las unidades ya entraron con los movimientos del código provisional).
_SIN_EFECTO = {"codigo_asignado"}


def _efectos(m: Movimiento, es_rollo: bool) -> list[tuple[int, float]]:
    """(bodega, cambio) que este movimiento le hizo al stock de su código."""
    cantidad = float(m.cantidad or 0)
    if not cantidad or m.motivo in _SIN_EFECTO:
        return []
    # Rollo vendido a la otra empresa: cambia de dueño, no sale de la bodega.
    if es_rollo and m.motivo == MOTIVO_COMPRA_OTRA_EMPRESA:
        return []
    origen, destino = m.bodega_origen_id, m.bodega_destino_id
    if m.tipo == TipoMovimiento.TRANSFERENCIA and origen is not None and destino is not None:
        # Traslado en pasos: el producto sale al despacharlo y entra al
        # recibirlo; el rollo sigue en su bodega hasta que lo reciben.
        texto = m.observaciones or ""
        if "despachado" in texto:
            return [] if es_rollo else [(origen, -cantidad)]
        if "recibido" in texto and not es_rollo:
            return [(destino, cantidad)]
    efectos = []
    if origen is not None:
        efectos.append((origen, -cantidad))
    if destino is not None:
        efectos.append((destino, cantidad))
    return efectos


def saldos_despues(db: Session, movimientos: list[Movimiento], bodega_id: int | None = None) -> dict[int, dict[int, float]]:
    """{movimiento_id: {bodega_id: saldo}} con lo que quedó en la(s) bodega(s)
    del movimiento (solo `bodega_id` si se da). Unidades para productos,
    metros para rollos."""
    if not movimientos:
        return {}
    codigos = {m.producto_codigo for m in movimientos if m.producto_codigo}
    if not codigos:
        return {}
    desde: datetime = min(m.fecha for m in movimientos)

    codigos_rollo = {c for (c,) in db.query(Rollo.codigo_interno).filter(Rollo.codigo_interno.in_(codigos)).distinct()}
    saldo: dict[tuple[str, int], float] = defaultdict(float)
    for codigo, bodega, total in (
        db.query(Producto.codigo, Producto.bodega_id, func.sum(Producto.stock))
        .filter(Producto.codigo.in_(codigos - codigos_rollo), Producto.bodega_id.isnot(None))
        .group_by(Producto.codigo, Producto.bodega_id)
    ):
        saldo[(codigo, bodega)] = float(total or 0)
    for codigo, bodega, total in (
        db.query(Rollo.codigo_interno, Rollo.bodega_id, func.sum(Rollo.metros_disponibles))
        .filter(Rollo.codigo_interno.in_(codigos_rollo), Rollo.bodega_id.isnot(None))
        .group_by(Rollo.codigo_interno, Rollo.bodega_id)
    ):
        saldo[(codigo, bodega)] = float(total or 0)

    pedidos = {m.id for m in movimientos}
    resultado: dict[int, dict[int, float]] = {}
    # Del más nuevo al más viejo: el saldo después de cada uno es el de ahora
    # menos lo que hicieron los que vinieron después.
    for m in (
        db.query(Movimiento)
        .filter(Movimiento.producto_codigo.in_(codigos), Movimiento.fecha >= desde)
        .order_by(Movimiento.fecha.desc(), Movimiento.id.desc())
    ):
        codigo = m.producto_codigo
        if m.id in pedidos:
            bodegas = [b for b in dict.fromkeys((m.bodega_origen_id, m.bodega_destino_id)) if b is not None]
            if bodega_id is not None:
                bodegas = [b for b in bodegas if b == bodega_id]
            resultado[m.id] = {b: round(saldo[(codigo, b)], 2) + 0.0 for b in bodegas}
        for bodega, cambio in _efectos(m, codigo in codigos_rollo):
            saldo[(codigo, bodega)] -= cambio
    return resultado


# Lo que se movió de un código que en esa bodega es de las dos empresas y el
# movimiento no dice de cuál: queda aparte, sin repartir.
SIN_SEPARAR = "AMBAS"


def inventario_a_fecha(db: Session, hasta: datetime) -> tuple[dict[tuple[str, int, str], float], dict[int, tuple[float, int | None, bool]]]:
    """Cómo estaba el inventario en `hasta`, deshaciendo desde lo de HOY los
    movimientos posteriores (mismas reglas que el saldo del kardex).

    Devuelve ({(código, bodega, empresa): stock} de los productos,
    {rollo_id: (metros, bodega, cambió_de_empresa)} de los rollos). Un rollo que
    después se vendió completo a la otra empresa vuelve a su dueña de entonces.
    Un movimiento de un código que en esa bodega es de las dos empresas va a la
    empresa que dice el movimiento; si no dice, a SIN_SEPARAR."""
    productos: dict[tuple[str, int, str], float] = defaultdict(float)
    empresas_de: dict[tuple[str, int], set[str]] = defaultdict(set)
    for codigo, bodega, empresa, total in (
        db.query(Producto.codigo, Producto.bodega_id, Producto.empresa, func.sum(Producto.stock))
        .filter(Producto.bodega_id.isnot(None), Producto.familia != "Rollos de acero")
        .group_by(Producto.codigo, Producto.bodega_id, Producto.empresa)
    ):
        productos[(codigo, bodega, empresa or "")] = float(total or 0)
        empresas_de[(codigo, bodega)].add(empresa or "")
    rollos: dict[int, dict[int | None, float]] = {
        r.id: defaultdict(float, {r.bodega_id: float(r.metros_disponibles or 0)})
        for r in db.query(Rollo.id, Rollo.bodega_id, Rollo.metros_disponibles)
    }
    compras: dict[int, int] = defaultdict(int)
    for m in db.query(Movimiento).filter(Movimiento.fecha > hasta).order_by(Movimiento.fecha.desc(), Movimiento.id.desc()):
        if m.rollo_id is not None and m.rollo_id in rollos:
            if m.motivo == MOTIVO_COMPRA_OTRA_EMPRESA:
                compras[m.rollo_id] += 1
            for bodega, cambio in _efectos(m, True):
                rollos[m.rollo_id][bodega] -= cambio
            continue
        if not m.producto_codigo:
            continue
        for bodega, cambio in _efectos(m, False):
            empresas = empresas_de.get((m.producto_codigo, bodega), set())
            if len(empresas) == 1:
                empresa = next(iter(empresas))
            elif (m.empresa or "") in empresas or not empresas:
                empresa = m.empresa or ""
            else:
                empresa = SIN_SEPARAR
            productos[(m.producto_codigo, bodega, empresa)] -= cambio
    resultado_rollos: dict[int, tuple[float, int | None, bool]] = {}
    for rollo_id, por_bodega in rollos.items():
        con_metros = {b: v for b, v in por_bodega.items() if v > 0.005}
        bodega = max(con_metros, key=con_metros.get) if con_metros else None
        resultado_rollos[rollo_id] = (round(sum(con_metros.values()), 2), bodega, compras[rollo_id] % 2 == 1)
    return {k: round(v, 2) for k, v in productos.items()}, resultado_rollos
