"""Revisar un código en una bodega (o en todas juntas: bodega_id None): su historial con el saldo de cada empresa
después de cada movimiento, y lo que parece error (para Admin Inventario).

El saldo se calcula hacia atrás desde el stock de HOY con las mismas reglas
del kardex (services/saldos_movimientos.py): un traslado cuenta una sola vez.
Lo que había antes del primer movimiento es lo que dejó la carga del Excel
(o un cambio de stock que no dejó movimiento)."""

from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.apartado import Apartado
from app.models.bodega import Bodega
from app.models.movimiento import Movimiento
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.services.saldos_movimientos import _efectos
from app.services.venta_entre_empresas import MOTIVO_COMPRA_OTRA_EMPRESA

OTRA_EMPRESA = {"AR": "ABG", "ABG": "AR"}

SIN_EMPRESA = ""
_MOTIVOS_AJUSTE = {"ajuste", "ajuste_inventario", "correccion_empresa", "conteo_fisico"}


def es_ajuste(m: Movimiento) -> bool:
    return (m.usuario or "").strip().lower() == "correccion manual" or m.motivo in _MOTIVOS_AJUSTE


def _alertas(m: Movimiento, empresa: str, efecto: float, saldo: float, dos_empresas: bool) -> list[str]:
    alertas = []
    # Ajuste: avisa hasta que Admin Inventario responda «¿Fuiste tú?». Con «Sí»
    # deja de avisar; con «No» avisa que nadie lo reconoce.
    if es_ajuste(m) and m.confirmacion == "no":
        alertas.append("Nadie reconoce este ajuste")
    elif es_ajuste(m) and m.confirmacion != "si":
        alertas.append("Ajuste que sumó stock: ¿esas unidades estaban en físico?" if efecto > 0 else "Ajuste que restó stock")
    if m.motivo == "cancelacion_apartado" and efecto > 0:
        alertas.append("Anulación que devolvió material: ¿había salido de la bodega?")
    if empresa and saldo < -0.005:
        alertas.append("Esta empresa quedó en negativo: salió material de la otra empresa")
    if dos_empresas and not empresa:
        alertas.append("El movimiento no dice de qué empresa")
    return alertas


def revisar_codigo(db: Session, codigo: str, bodega_id: int | None) -> dict:
    codigo = " ".join((codigo or "").split()).upper()
    if not codigo:
        raise HTTPException(status_code=400, detail="Escribe el código.")
    nombres = {b.id: b.nombre for b in db.query(Bodega).all()}
    if bodega_id is not None and bodega_id not in nombres:
        raise HTTPException(status_code=404, detail="Bodega no encontrada.")
    # Todas: el total de todas las bodegas; un traslado sale de una y entra a otra.
    todas = bodega_id is None
    nombre_bodega = "Todas las bodegas" if todas else nombres[bodega_id]

    q_productos = db.query(Producto).filter(func.upper(func.trim(Producto.codigo)) == codigo)
    if not todas:
        q_productos = q_productos.filter(Producto.bodega_id == bodega_id)
    productos = q_productos.all()
    stock_hoy: dict[str, float] = defaultdict(float)
    descripcion = ""
    for p in productos:
        stock_hoy[p.empresa or SIN_EMPRESA] += float(p.stock or 0)
        descripcion = descripcion or p.descripcion or ""
    # Lámina (código de rollo): lo de hoy son los metros de sus rollos en la
    # bodega. Antes solo se miraban productos y un código como LA50170,29
    # arrancaba en 0 aunque hubiera un rollo con 625 m.
    q_rollos = db.query(Rollo.empresa, func.sum(Rollo.metros_disponibles)).filter(
        func.upper(func.trim(Rollo.codigo_interno)) == codigo)
    if not todas:
        q_rollos = q_rollos.filter(Rollo.bodega_id == bodega_id)
    rollos = q_rollos.group_by(Rollo.empresa).all()
    for empresa, metros in rollos:
        stock_hoy[empresa or SIN_EMPRESA] += float(metros or 0)
    empresas = set(stock_hoy)

    q_movimientos = db.query(Movimiento).filter(func.upper(func.trim(Movimiento.producto_codigo)) == codigo)
    if not todas:
        q_movimientos = q_movimientos.filter(
            or_(Movimiento.bodega_origen_id == bodega_id, Movimiento.bodega_destino_id == bodega_id))
    movimientos = q_movimientos.order_by(Movimiento.fecha.asc(), Movimiento.id.asc()).all()
    if not productos and not rollos and not movimientos:
        raise HTTPException(status_code=404, detail=f"{codigo} no está en {'ninguna bodega' if todas else nombre_bodega}.")

    # Empresa de cada movimiento: la única que tiene el código en la bodega, la
    # que dice el movimiento o la de su cotización; si nada lo dice, «sin empresa».
    numeros = {m.cotizacion for m in movimientos if m.cotizacion and not (m.empresa or "").strip()}
    empresa_cotizacion = {
        numero: empresa for numero, empresa in
        db.query(Apartado.numero_cotizacion, Apartado.empresa).filter(Apartado.numero_cotizacion.in_(numeros))
        if empresa
    } if numeros else {}

    def empresa_de(m: Movimiento) -> str:
        if len(empresas) == 1:
            return next(iter(empresas))
        if (m.empresa or "").strip():
            return m.empresa.strip()
        de_la_cotizacion = empresa_cotizacion.get(m.cotizacion or "", "")
        # Venta a la otra empresa: la entrada es de la que compra, no de la
        # que hizo la cotización (antes de 2026-12-15 no guardaba la empresa).
        if m.motivo == MOTIVO_COMPRA_OTRA_EMPRESA and de_la_cotizacion in OTRA_EMPRESA:
            return OTRA_EMPRESA[de_la_cotizacion]
        return de_la_cotizacion or SIN_EMPRESA

    efectos = []
    bodegas_de: dict[int, str] = {}
    for m in movimientos:
        partes = [(b, c) for b, c in _efectos(m, False) if todas or b == bodega_id]
        cambio = sum(c for _, c in partes)
        bodegas_de[m.id] = ", ".join(dict.fromkeys(nombres.get(b, "") for b, _ in partes if b in nombres))
        efectos.append((m, empresa_de(m), round(cambio, 2)))
        empresas.add(empresa_de(m))
        descripcion = descripcion or m.producto_descripcion or ""

    # Hacia atrás: el saldo después de cada movimiento.
    saldo = {e: stock_hoy.get(e, 0.0) for e in empresas}
    despues: list[dict[str, float]] = [{}] * len(efectos)
    for i in range(len(efectos) - 1, -1, -1):
        despues[i] = {e: round(v, 2) for e, v in saldo.items()}
        _, empresa, cambio = efectos[i]
        saldo[empresa] -= cambio
    inicial = {e: round(v, 2) for e, v in saldo.items()}

    dos_empresas = len([e for e in empresas if e]) > 1
    filas = []
    for (m, empresa, cambio), saldos in zip(efectos, despues):
        filas.append({
            "id": m.id, "fecha": m.fecha, "tipo": m.tipo.value if hasattr(m.tipo, "value") else str(m.tipo),
            "motivo": m.motivo or "", "cotizacion": m.cotizacion or "", "empresa": empresa,
            "bodega": bodegas_de.get(m.id, ""),
            "cantidad": float(m.cantidad or 0), "efecto": cambio, "saldos": saldos,
            "usuario": m.usuario or "", "observaciones": m.observaciones or "",
            "alertas": _alertas(m, empresa, cambio, saldos.get(empresa, 0.0), dos_empresas) if cambio else [],
            "es_ajuste": es_ajuste(m), "confirmacion": m.confirmacion or "",
            "confirmado_por": m.confirmado_por or "", "fecha_confirmado": m.fecha_confirmado,
        })
    orden = sorted(empresas, key=lambda e: (e == SIN_EMPRESA, e))
    return {
        "codigo": codigo, "descripcion": descripcion, "bodega": nombre_bodega, "todas": todas, "empresas": orden,
        "stock_hoy": {e: round(stock_hoy.get(e, 0.0), 2) for e in orden},
        "inicial": {e: inicial.get(e, 0.0) for e in orden},
        "movimientos": filas,
    }


def responder_fuiste_tu(db: Session, movimiento_id: int, respuesta: str, correo: str) -> Movimiento:
    """Admin Inventario responde «¿Fuiste tú?» a un ajuste. No toca stock. No hace commit."""
    if respuesta not in ("si", "no"):
        raise HTTPException(status_code=400, detail="La respuesta es sí o no.")
    m = db.get(Movimiento, movimiento_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Ese movimiento no existe.")
    if not es_ajuste(m):
        raise HTTPException(status_code=400, detail="Solo se pregunta en los ajustes.")
    m.confirmacion, m.confirmado_por, m.fecha_confirmado = respuesta, correo, datetime.now(timezone.utc)
    return m
