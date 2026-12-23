"""Productos que Planta mandó al stock sin que existieran en el inventario.

Cuando una producción deja stock de algo que no está creado (una teja de una
medida nueva, un caballete, lámina lisa...), el producto nace con un código
provisional sacado del código de la producción ("PROD-20261110...-1"). Ese
código no sirve para vender ni para Siigo: Admin Inventario recibe el aviso y
le pone el código real desde Inventario total.

Un mismo código provisional puede estar en varias bodegas (si ya se trasladó):
se cambia en todas a la vez, y también en el historial (movimientos,
traslados, envíos y préstamos) para que el producto no quede con dos nombres.
"""

import re
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.apartado import ApartadoItem
from app.models.bodega import Bodega
from app.models.envio import EnvioItem
from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.prestamo import PrestamoEmpresa
from app.models.producto import Producto
from app.models.solicitud import Solicitud
from app.models.usuario import Usuario
from app.services.empresas import EMPRESAS_CONOCIDAS
from app.services.modelos_teja import (
    CODIGO_TEJA, COLOR_POR_LETRA, descripcion_no_corresponde, modelo_de_teja, modelo_desde_codigo,
    modelo_en_descripcion, normalizar_modelo_teja,
)
from app.services.productos import calidad_efectiva, filtro_misma_calidad

PREFIJO_PROVISIONAL = "PROD-"
MAX_SUGERENCIAS = 5


def es_provisional(codigo: str | None) -> bool:
    return (codigo or "").upper().startswith(PREFIJO_PROVISIONAL)


def _parecidos(db: Session, producto: Producto) -> list[dict]:
    """Productos ya codificados que parecen el mismo: misma familia, medida,
    calidad y empresa (y mismo color y calibre si los tiene). Son la
    sugerencia de un clic; Admin Inventario decide. Un 2T del catálogo
    (sin calidad guardada) cuenta como de segunda."""
    consulta = db.query(Producto).filter(
        Producto.familia == producto.familia, ~Producto.codigo.ilike(f"{PREFIJO_PROVISIONAL}%"),
        Producto.empresa == (producto.empresa or ""),
        filtro_misma_calidad(calidad_efectiva(producto.calidad, producto.codigo)),
    )
    if producto.metros_por_unidad:
        consulta = consulta.filter(Producto.metros_por_unidad.between(
            float(producto.metros_por_unidad) - 0.005, float(producto.metros_por_unidad) + 0.005))
    if producto.color:
        consulta = consulta.filter(Producto.color == producto.color)
    if producto.calibre:
        consulta = consulta.filter(Producto.calibre == producto.calibre)
    vistos: dict[str, dict] = {}
    for otro in consulta.order_by(Producto.stock.desc()).limit(40):
        if otro.codigo not in vistos:
            vistos[otro.codigo] = {"codigo": otro.codigo, "descripcion": otro.descripcion}
        if len(vistos) == MAX_SUGERENCIAS:
            break
    return list(vistos.values())


def _origen(db: Session, codigo: str) -> dict | None:
    """De dónde salió: la producción que lo dejó en el stock, qué cotización
    (u orden interna) se estaba produciendo, con qué rollo y quién. El código
    provisional es el de la producción + "-<línea>" (la copia trasladada a otra
    bodega no guarda produccion_id, el código sí)."""
    from app.models.produccion import Produccion

    produccion = db.query(Produccion).filter(Produccion.codigo_unico == codigo.rsplit("-", 1)[0]).first()
    if produccion is None:
        return None
    item = produccion.apartado_item
    apartado = item.apartado if item is not None else None
    rollos = [f"{r.identificador_rollo} ({round(float(r.metros_consumidos or 0), 2):g} m)" for r in produccion.rollos_utilizados]
    # El rollo que escogió Planta para este stock (queda en su entrada): solo ese.
    from app.models.movimiento import Movimiento

    escogido = (
        db.query(Movimiento.identificador_rollo)
        .filter(Movimiento.motivo == "produccion_excedente", Movimiento.producto_codigo == codigo,
                Movimiento.rollo_id.isnot(None), Movimiento.identificador_rollo != "")
        .order_by(Movimiento.id.asc()).first()
    )
    if escogido is not None:
        rollos = [r for r in rollos if r.split(" (")[0] == escogido[0]] or [escogido[0]]
    return {
        "produccion": produccion.codigo_unico, "fecha": produccion.fecha,
        "bodega": (db.get(Bodega, produccion.bodega_id).nombre if db.get(Bodega, produccion.bodega_id) else ""),
        "cotizacion": produccion.cotizacion or "", "cliente": apartado.cliente if apartado else "",
        "orden_interna": bool(apartado.orden_interna) if apartado else False,
        "linea": item.descripcion if item is not None else "",
        "fabricado": " ".join(x for x in (produccion.producto_fabricado, produccion.modelo, produccion.medida_producto) if x),
        "responsable": produccion.responsable or "", "registro": produccion.usuario or "",
        "rollos": rollos,
    }


def productos_sin_codigo(db: Session) -> list[dict]:
    """Uno por código provisional con existencias, con las bodegas donde está."""
    productos = (
        db.query(Producto)
        .filter(Producto.codigo.ilike(f"{PREFIJO_PROVISIONAL}%"), Producto.stock > 0)
        .order_by(Producto.fecha_produccion.desc().nullslast(), Producto.id.desc())
        .all()
    )
    bodegas = {b.id: b.nombre for b in db.query(Bodega).all()}
    grupos: dict[str, dict] = {}
    for p in productos:
        grupo = grupos.get(p.codigo)
        if grupo is None:
            grupo = grupos[p.codigo] = {
                "codigo": p.codigo, "descripcion": p.descripcion, "familia": p.familia or "",
                "empresa": p.empresa or "", "calidad": p.calidad or "", "fecha": p.fecha_produccion,
                "stock": 0.0, "bodegas": [], "sugerencias": _parecidos(db, p), "origen": _origen(db, p.codigo),
            }
        grupo["stock"] = round(grupo["stock"] + float(p.stock), 2)
        grupo["bodegas"].append({"nombre": bodegas.get(p.bodega_id, "Admin Inventario"), "stock": float(p.stock)})
    return list(grupos.values())


def descripcion_del_codigo(db: Session, codigo: str) -> str | None:
    """La descripción que ya tiene ese código en el inventario (la de la fila
    con más stock si hubiera varias), o None si el código no existe."""
    fila = (
        db.query(Producto.descripcion)
        .filter(Producto.codigo == codigo, func.coalesce(Producto.descripcion, "") != "")
        .order_by(Producto.stock.desc(), Producto.id.desc())
        .first()
    )
    return fila[0] if fila else None


def _completar_modelo(producto: Producto, modelo_produccion: str | None) -> None:
    """Teja sin modelo: el de la producción o, si no, el que dice su código o su descripción."""
    if (producto.referencia or "").strip() or (producto.familia or "").strip().upper() != "TEJA":
        return
    producto.referencia = ((modelo_produccion or "").strip() or modelo_de_teja(producto.codigo, producto.descripcion))[:50]


# Rollo de donde salió: L + color + RAL + ,espesor  (LA50170,33).
_CODIGO_ROLLO = re.compile(r"^L([A-Z])(\d+),(\d+)$")


def _codigo_no_corresponde(producto: Producto, nuevo: str) -> str | None:
    """Por qué el código no es de esta teja (otro color, espesor, modelo,
    calidad o largo); None si corresponde o no se puede saber."""
    if (producto.familia or "").strip().upper() != "TEJA":
        return None
    teja = CODIGO_TEJA.match(nuevo)
    if teja is None:
        return None
    segunda, _, color, ral, espesor, largo = teja.groups()
    rollo = _CODIGO_ROLLO.match((producto.codigo_rollo_origen or "").strip().upper())
    if rollo is not None:
        color_rollo, ral_rollo, espesor_rollo = rollo.groups()
        if (color, ral) != (color_rollo, ral_rollo):
            return (f"El código {nuevo} dice {COLOR_POR_LETRA.get(color, color)} RAL {ral[:4]} y esta teja es "
                    f"{COLOR_POR_LETRA.get(color_rollo, color_rollo)} RAL {ral_rollo[:4]} (rollo {producto.codigo_rollo_origen}).")
        if espesor != espesor_rollo:
            return f"El código {nuevo} es de espesor 0,{espesor} y esta teja es de 0,{espesor_rollo}."
    modelo_codigo = modelo_desde_codigo(nuevo)
    modelo_teja = normalizar_modelo_teja(producto.referencia) or modelo_en_descripcion(producto.descripcion)
    if modelo_teja and modelo_codigo and modelo_teja != modelo_codigo:
        return f"El código {nuevo} es de teja {modelo_codigo} y esta teja es {modelo_teja}."
    calidad = calidad_efectiva(producto.calidad, producto.codigo)
    if (calidad == "segunda") != bool(segunda):
        return (f"Esta teja es de segunda: su código debe empezar por 2T." if calidad == "segunda"
                else f"El código {nuevo} es de segunda (2T) y esta teja es de primera.")
    medida = float(producto.metros_por_unidad or 0)
    if largo and medida > 0 and abs(float(largo.replace(",", ".")) - medida) > 0.005:
        return f"El código {nuevo} es de {largo} m y esta teja mide {medida:g}".replace(".", ",") + " m."
    return None


def poner_codigo(db: Session, codigo_provisional: str, codigo_nuevo: str, usuario: Usuario, descripcion: str = "") -> int:
    """Cambia el código provisional por el real en todas las bodegas. Devuelve
    cuántas filas de producto cambiaron. Si en una bodega ya existe ese código
    (misma empresa y calidad), es el mismo producto: sus unidades se le suman y
    la fila provisional desaparece (las cotizaciones que la usaban pasan a él).
    Si existe pero es de otra calidad, avisa: no se mezclan primera y segunda.
    La descripción es la que ya tiene ese código; si el código no existe, la
    escribe Admin Inventario (nunca queda la que armó la producción)."""
    nuevo = " ".join((codigo_nuevo or "").split()).upper()
    if not nuevo:
        raise HTTPException(status_code=400, detail="Escribe el código del producto.")
    if es_provisional(nuevo):
        raise HTTPException(status_code=400, detail="Ese es un código de producción: escribe el código real del producto.")
    if len(nuevo) > 50:
        raise HTTPException(status_code=400, detail="El código no puede tener más de 50 caracteres.")
    productos = db.query(Producto).filter(Producto.codigo == codigo_provisional).with_for_update().all()
    if not productos:
        raise HTTPException(status_code=404, detail="Ese producto ya tiene código o ya no existe. Recarga la lista.")
    for p in productos:
        motivo = _codigo_no_corresponde(p, nuevo)
        if motivo:
            raise HTTPException(status_code=400, detail=f"{motivo} Revisa el código.")
    descripcion_final = descripcion_del_codigo(db, nuevo)
    if descripcion_final is None:
        descripcion_final = " ".join((descripcion or "").split()).upper()
        if not descripcion_final:
            # 409: la pantalla lo usa para pedir la descripción.
            raise HTTPException(status_code=409, detail=f"El código {nuevo} no existe: escribe su descripción.")
        if len(descripcion_final) > 255:
            raise HTTPException(status_code=400, detail="La descripción no puede tener más de 255 caracteres.")
        if (productos[0].familia or "").strip().upper() == "TEJA":
            motivo = descripcion_no_corresponde(nuevo, descripcion_final)
            if motivo:
                raise HTTPException(status_code=400, detail=f"{motivo} Revisa la descripción.")

    bodegas = {b.id: b.nombre for b in db.query(Bodega).all()}
    existentes: dict[int, Producto] = {}
    for p in productos:
        choca = db.query(Producto).filter(
            Producto.bodega_id == p.bodega_id, Producto.codigo == nuevo,
            Producto.empresa == (p.empresa or ""), Producto.id != p.id,
        ).with_for_update().first()
        if choca is None:
            continue
        # Un 2T del catálogo no trae calidad guardada: es de segunda por el código.
        calidad_existente = calidad_efectiva(choca.calidad, choca.codigo)
        calidad_este = calidad_efectiva(p.calidad, p.codigo)
        if calidad_existente != calidad_este:
            empresa = EMPRESAS_CONOCIDAS.get(p.empresa or "", p.empresa or "")
            raise HTTPException(
                status_code=400,
                detail=f"En {bodegas.get(p.bodega_id, 'esa bodega')} el código {nuevo} de {empresa} es "
                f"{choca.descripcion}, de {calidad_existente}, y este es de {calidad_este}: usa el código de "
                f"{calidad_este}.",
            )
        existentes[p.id] = choca

    ahora = datetime.now(timezone.utc)
    for p in productos:
        destino = existentes.get(p.id)
        if destino is None:
            p.codigo = nuevo
            p.descripcion = descripcion_final
            _completar_modelo(p, p.referencia)
            continue
        # El código del catálogo pudo venir sin modelo: toma el de la producción.
        _completar_modelo(destino, p.referencia)
        # Ya existía: las unidades pasan a ese producto y la fila provisional se va.
        cantidad = float(p.stock or 0)
        destino.stock = Decimal(str(destino.stock or 0)) + Decimal(str(cantidad))
        destino.entrada = Decimal(str(destino.entrada or 0)) + Decimal(str(cantidad))
        db.query(ApartadoItem).filter(ApartadoItem.producto_id == p.id).update(
            {ApartadoItem.producto_id: destino.id}, synchronize_session=False)
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo="codigo_asignado",
            producto_codigo=nuevo, producto_descripcion=destino.descripcion[:255],
            bodega_origen_id=None, bodega_destino_id=p.bodega_id, cantidad=cantidad, usuario=usuario.correo,
            observaciones=f"Unificado: las {cantidad:g} unidades de {codigo_provisional} ({p.descripcion}) eran este producto.",
        ))
        db.delete(p)
    db.flush()
    for modelo, columna in ((Movimiento, Movimiento.producto_codigo), (Solicitud, Solicitud.producto_codigo),
                            (EnvioItem, EnvioItem.producto_codigo), (PrestamoEmpresa, PrestamoEmpresa.codigo)):
        db.query(modelo).filter(columna == codigo_provisional).update({columna: nuevo}, synchronize_session=False)
    # El historial de ese código queda con una sola descripción.
    db.query(Movimiento).filter(Movimiento.producto_codigo == nuevo, Movimiento.motivo.in_(
        ("produccion_excedente", "codigo_asignado"))).filter(Movimiento.producto_descripcion != descripcion_final).update(
        {Movimiento.producto_descripcion: descripcion_final[:255]}, synchronize_session=False)
    # Queda en el historial quién le puso el código (cantidad 0: no mueve stock).
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo="codigo_asignado",
        producto_codigo=nuevo, producto_descripcion=descripcion_final[:255],
        bodega_origen_id=None, bodega_destino_id=productos[0].bodega_id, cantidad=0, usuario=usuario.correo,
        observaciones=f"Código asignado por Admin Inventario: antes {codigo_provisional} (código provisional de la producción).",
    ))
    return len(productos)
