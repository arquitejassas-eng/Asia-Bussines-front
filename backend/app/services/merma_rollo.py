"""Merma y sobrante de un rollo, los registra Planta (o Admin Inventario).

Planta es quien decide que un rollo se acabó:

- "Terminar rollo": los metros que el sistema todavía le da al rollo ya no
  existen (puntas, recortes, daño) -> salen como MERMA y el rollo queda
  AGOTADO. Es lo que en el Excel quedaba como STOCK de un rollo AGOTADO.
- "Sobrante": el rollo rindió MÁS de lo que dice el sistema (en el Excel se
  veía como un STOCK negativo, ej. -76 m) -> se le suman esos metros para
  poder registrar la producción completa. Cuenta como merma negativa.

No hay columna nueva: la merma de cada rollo es la suma de sus movimientos
con motivo "merma" (menos los de "merma_devuelta") y los metros de más, la de los de motivo "sobrante". Se
muestran por separado (ver merma_y_sobrante_por_rollo).
"""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.producto import Producto
from app.models.rollo import HistorialConsumoRollo, Rollo
from app.models.usuario import RolUsuario, Usuario
from app.services.envios import envio_pendiente_del_rollo
from app.services.transferencias import traslado_en_curso_del_rollo

MOTIVO_MERMA = "merma"
MOTIVO_SOBRANTE = "sobrante"
# El rollo terminado todavía servía: los metros vuelven al rollo y se restan de su merma.
MOTIVO_MERMA_DEVUELTA = "merma_devuelta"
# Un rollo que se termina con MÁS de estos metros de merma queda por revisar:
# alerta para Admin Inventario en el menú y en la página Merma.
MERMA_PARA_REVISAR = 25


def _puede_ver(usuario: Usuario, rollo: Rollo) -> bool:
    if usuario.rol == RolUsuario.ADMIN_INVENTARIO:
        return True
    return usuario.bodega_id is not None and rollo.bodega_id == usuario.bodega_id


def rollo_por_referencia(db: Session, referencia: str, usuario: Usuario) -> Rollo:
    """El rollo de la hoja de vida, aunque ya esté agotado. Planta solo ve los
    de su bodega; Admin Inventario, los de cualquiera."""
    ref = referencia.strip().upper()
    rollos = db.query(Rollo).filter(func.upper(func.trim(Rollo.identificador_rollo)) == ref).all()
    visibles = [r for r in rollos if _puede_ver(usuario, r)]
    if not visibles:
        detalle = "Ese rollo está en otra bodega." if rollos else f"No existe ningún rollo con la referencia {referencia.strip()}."
        raise HTTPException(status_code=404, detail=detalle)
    return visibles[0]


MAXIMO_POR_KILOS = 30


def rollos_por_kilos(db: Session, kilos: str, usuario: Usuario) -> list[Rollo]:
    """Rollos cuyo peso empieza por esos kilos (ej. "4484" o "448"), de la
    bodega de quien busca (Admin Inventario: de todas). El peso puede estar en
    kilos (Excel) o en toneladas (Recepción): ver apartados.kilos_rollo. Los
    que todavía tienen metros van primero."""
    from app.services.apartados import kilos_rollo

    digitos = "".join(c for c in kilos if c.isdigit())
    if len(digitos) < 3:
        raise HTTPException(status_code=400, detail="Escribe al menos 3 dígitos de los kilos (ej. 4484).")
    consulta = db.query(Rollo).filter(Rollo.peso_neto.isnot(None), Rollo.bodega_id.isnot(None))
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO:
        consulta = consulta.filter(Rollo.bodega_id == usuario.bodega_id)
    encontrados = [r for r in consulta.all() if str(kilos_rollo(r.peso_neto) or "").startswith(digitos)]
    encontrados.sort(key=lambda r: (r.metros_disponibles <= 0, r.codigo_interno, r.identificador_rollo))
    return encontrados[:MAXIMO_POR_KILOS]


def _bloquear(db: Session, rollo_id: int, usuario: Usuario) -> Rollo:
    rollo = db.query(Rollo).filter(Rollo.id == rollo_id).with_for_update().populate_existing().first()
    if rollo is None or not _puede_ver(usuario, rollo):
        raise HTTPException(status_code=404, detail="Rollo no encontrado.")
    envio = envio_pendiente_del_rollo(db, rollo.id)
    if envio is not None:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} va en el envío #{envio.id}, pendiente de confirmar.")
    traslado = traslado_en_curso_del_rollo(db, rollo.id)
    if traslado is not None:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} está apartado para el traslado #{traslado.id}.")
    return rollo


def terminar_rollo(db: Session, rollo_id: int, observaciones: str, usuario: Usuario) -> tuple[Rollo, float]:
    """Lo que le queda al rollo en el sistema sale como merma y queda agotado.
    Se permite aunque esté apartado: si el material ya no existe, lo apartado
    pasa a "esperando material" (es la realidad de la bodega)."""
    rollo = _bloquear(db, rollo_id, usuario)
    merma = round(rollo.metros_disponibles, 2)
    if merma <= 0:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} ya está agotado: no le quedan metros.")
    rollo = _sacar_merma(db, rollo, merma, f"Merma al terminar el rollo ({merma:g} m).", observaciones, usuario)
    _entrada_tumbilo(db, rollo, usuario)
    db.flush()
    total = merma_y_sobrante_por_rollo(db, [rollo.id])[rollo.id][0]
    if total > MERMA_PARA_REVISAR:
        rollo.merma_por_revisar = True
        rollo.merma_revision = ""
    return rollo, merma


def rollos_por_revisar(db: Session) -> list[Rollo]:
    """Rollos terminados con mucha merma sin revisar (el más reciente
    primero), con quién los terminó y lo que anotó."""
    rollos = db.query(Rollo).filter(Rollo.merma_por_revisar.is_(True)).all()
    asignar_merma_y_sobrante(db, rollos)
    movimientos = (
        db.query(Movimiento).filter(Movimiento.rollo_id.in_([r.id for r in rollos]), Movimiento.motivo == MOTIVO_MERMA)
        .order_by(Movimiento.fecha.asc(), Movimiento.id.asc()).all()
    ) if rollos else []
    ultimo = {m.rollo_id: m for m in movimientos}
    for rollo in rollos:
        m = ultimo.get(rollo.id)
        rollo.terminado_por = m.usuario if m else ""
        # La nota empieza con el texto automático ("Merma al terminar el rollo (30 m)."): aquí solo lo que escribieron.
        rollo.observacion_merma = m.observaciones.partition(" m).")[2].strip() if m else ""
    return sorted(rollos, key=lambda r: ultimo[r.id].id if r.id in ultimo else 0, reverse=True)


def marcar_merma_revisada(db: Session, rollo_id: int, nota: str, usuario: Usuario) -> Rollo:
    rollo = db.query(Rollo).filter(Rollo.id == rollo_id).with_for_update().populate_existing().first()
    if rollo is None:
        raise HTTPException(status_code=404, detail="Rollo no encontrado.")
    if not rollo.merma_por_revisar:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} ya fue revisado.")
    _anotar_revision(rollo, nota, usuario)
    return rollo


def _anotar_revision(rollo: Rollo, nota: str, usuario: Usuario) -> None:
    hoy = datetime.now(timezone(timedelta(hours=-5))).strftime("%d/%m/%Y")
    rollo.merma_por_revisar = False
    rollo.merma_revision = f"{usuario.correo}, {hoy}" + (f": {nota.strip()}" if nota.strip() else "")


def devolver_merma(db: Session, rollo_id: int, nota: str, usuario: Usuario) -> Rollo:
    """Al revisar un rollo con mucha merma resultó que todavía sirve: toda la
    merma vuelve al rollo (queda abierto) y se saca el tumbilo que había
    entrado, porque no se ha acabado. No se piden metros: nadie sabe cuántos
    quedan sin desenrollarlo; la merma real sale al terminarlo de verdad."""
    rollo = _bloquear(db, rollo_id, usuario)
    if not rollo.merma_por_revisar:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} ya fue revisado.")
    metros = merma_y_sobrante_por_rollo(db, [rollo.id]).get(rollo.id, (0.0, 0.0, None))[0]
    if metros <= 0:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} no tiene merma por devolver.")
    if rollo.metros_disponibles <= 0:
        _salida_tumbilo(db, rollo, usuario)
    rollo.metros_disponibles = round(rollo.metros_disponibles + metros, 2)
    rollo.metros_consumidos = round(max(0.0, rollo.metros_consumidos - metros), 2)
    rollo.recalcular_estado()
    texto = f"Todavía servía: {metros:g} m vuelven al rollo." + (f" {nota.strip()}" if nota.strip() else "")
    db.add(Movimiento(
        fecha=datetime.now(timezone.utc), tipo=TipoMovimiento.ENTRADA, motivo=MOTIVO_MERMA_DEVUELTA, producto_codigo=rollo.codigo_interno,
        producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})",
        rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, bodega_origen_id=None,
        bodega_destino_id=rollo.bodega_id, cantidad=metros, usuario=usuario.correo, observaciones=texto,
    ))
    _anotar_revision(rollo, texto, usuario)
    return rollo


CODIGO_TUMBILO = "TBD"
DESCRIPCION_TUMBILO = "TUMBILO DELGADO"
FAMILIA_TUMBILO = "TUMBILOS"


def _tumbilos_del_rollo(db: Session, rollo: Rollo) -> float:
    """Tumbilos de este rollo que ya entraron a su bodega (menos los que se sacaron)."""
    return float(
        db.query(func.sum(case((Movimiento.tipo == TipoMovimiento.ENTRADA, Movimiento.cantidad), else_=-Movimiento.cantidad)))
        .filter(
            Movimiento.motivo == "tumbilo", Movimiento.identificador_rollo == rollo.identificador_rollo,
            func.coalesce(Movimiento.bodega_destino_id, Movimiento.bodega_origen_id) == rollo.bodega_id,
        ).scalar() or 0
    )


def _salida_tumbilo(db: Session, rollo: Rollo, usuario: Usuario) -> None:
    """Deshace _entrada_tumbilo. Si ese tumbilo ya no está en el stock no se
    saca nada: al terminar el rollo otra vez tampoco vuelve a entrar."""
    if rollo.bodega_id is None or _tumbilos_del_rollo(db, rollo) < 1:
        return
    empresa = rollo.empresa or ""
    producto = (
        db.query(Producto)
        .filter(Producto.codigo == CODIGO_TUMBILO, Producto.bodega_id == rollo.bodega_id, Producto.empresa == empresa)
        .with_for_update().populate_existing().first()
    )
    if producto is None or float(producto.stock or 0) < 1:
        return
    producto.entrada = max(0.0, float(producto.entrada or 0) - 1)
    producto.stock = float(producto.stock) - 1
    db.add(Movimiento(
        fecha=datetime.now(timezone.utc), tipo=TipoMovimiento.SALIDA, motivo="tumbilo", producto_codigo=CODIGO_TUMBILO,
        producto_descripcion=producto.descripcion, rollo_id=None, identificador_rollo=rollo.identificador_rollo,
        bodega_origen_id=rollo.bodega_id, bodega_destino_id=None, cantidad=1, usuario=usuario.correo,
        observaciones=f"El rollo {rollo.identificador_rollo} no se había acabado.", empresa=empresa,
    ))


def _entrada_tumbilo(db: Session, rollo: Rollo, usuario: Usuario) -> None:
    """El rollo terminado deja su tumbilo (el tubo de adentro): entra 1 TBD a
    la bodega del rollo, de la empresa del rollo. Si esa fila no existe, se
    crea."""
    if rollo.bodega_id is None or _tumbilos_del_rollo(db, rollo) >= 1:
        return
    empresa = rollo.empresa or ""
    producto = (
        db.query(Producto)
        .filter(Producto.codigo == CODIGO_TUMBILO, Producto.bodega_id == rollo.bodega_id, Producto.empresa == empresa)
        .with_for_update().populate_existing().first()
    )
    if producto is None:
        modelo = db.query(Producto).filter(Producto.codigo == CODIGO_TUMBILO).first()
        producto = Producto(
            codigo=CODIGO_TUMBILO, descripcion=modelo.descripcion if modelo else DESCRIPCION_TUMBILO,
            familia=modelo.familia if modelo else FAMILIA_TUMBILO, bodega_id=rollo.bodega_id, empresa=empresa,
            entrada=0, stock=0,
        )
        db.add(producto)
    producto.entrada = float(producto.entrada or 0) + 1
    producto.stock = float(producto.stock or 0) + 1
    nota = f"Tumbilo del rollo {rollo.identificador_rollo} (terminado)."
    db.add(Movimiento(
        fecha=datetime.now(timezone.utc), tipo=TipoMovimiento.ENTRADA, motivo="tumbilo", producto_codigo=CODIGO_TUMBILO,
        producto_descripcion=producto.descripcion, rollo_id=None, identificador_rollo=rollo.identificador_rollo,
        bodega_origen_id=None, bodega_destino_id=rollo.bodega_id, cantidad=1, usuario=usuario.correo,
        observaciones=nota, empresa=empresa,
    ))


def registrar_merma(db: Session, rollo_id: int, metros: float, observaciones: str, usuario: Usuario) -> tuple[Rollo, float]:
    """Merma de una cantidad dada (ej. la que viene anotada en el Excel). Nunca
    deja el rollo en negativo: si pide más de lo que le queda, sale lo que
    queda. Devuelve los metros que realmente salieron (0 si ya no tenía)."""
    rollo = _bloquear(db, rollo_id, usuario)
    merma = round(min(metros, rollo.metros_disponibles), 2)
    if merma <= 0:
        return rollo, 0.0
    return _sacar_merma(db, rollo, merma, f"Merma de {merma:g} m.", observaciones, usuario), merma


def _sacar_merma(db: Session, rollo: Rollo, merma: float, texto: str, observaciones: str, usuario: Usuario) -> Rollo:
    ahora = datetime.now(timezone.utc)
    rollo.metros_consumidos = round(rollo.metros_consumidos + merma, 2)
    rollo.metros_disponibles = round(rollo.metros_disponibles - merma, 2)
    if rollo.metros_disponibles < 0.005:
        rollo.metros_disponibles = 0
    rollo.recalcular_estado()
    nota = texto + (f" {observaciones.strip()}" if observaciones.strip() else "")
    db.add(HistorialConsumoRollo(rollo_id=rollo.id, fecha=ahora, cantidad=merma, usuario=usuario.correo, observaciones=nota))
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.SALIDA, motivo=MOTIVO_MERMA, producto_codigo=rollo.codigo_interno,
        producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})",
        rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, bodega_origen_id=rollo.bodega_id,
        bodega_destino_id=None, cantidad=merma, usuario=usuario.correo, observaciones=nota,
    ))
    return rollo


def registrar_sobrante(db: Session, rollo_id: int, metros: float, observaciones: str, usuario: Usuario) -> Rollo:
    """El rollo rindió más de lo que decía el sistema: se le suman los metros."""
    if metros <= 0:
        raise HTTPException(status_code=400, detail="Indica cuántos metros de más rindió el rollo.")
    rollo = _bloquear(db, rollo_id, usuario)
    metros = round(metros, 2)
    ahora = datetime.now(timezone.utc)
    rollo.metros_disponibles = round(rollo.metros_disponibles + metros, 2)
    rollo.recalcular_estado()
    nota = f"Sobrante: el rollo rindió {metros:g} m más de lo registrado." + (f" {observaciones.strip()}" if observaciones.strip() else "")
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo=MOTIVO_SOBRANTE, producto_codigo=rollo.codigo_interno,
        producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})",
        rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, bodega_origen_id=None,
        bodega_destino_id=rollo.bodega_id, cantidad=metros, usuario=usuario.correo, observaciones=nota,
    ))
    return rollo


def merma_y_sobrante_por_rollo(db: Session, rollo_ids: list[int]) -> dict[int, tuple[float, float, object]]:
    """(merma, metros de más, fecha de la última) de cada rollo: la fecha es
    la del día en que se anotó (el reporte de Merma filtra por ella)."""
    if not rollo_ids:
        return {}
    filas = (
        db.query(
            Movimiento.rollo_id,
            func.sum(case((Movimiento.motivo == MOTIVO_MERMA, Movimiento.cantidad),
                          (Movimiento.motivo == MOTIVO_MERMA_DEVUELTA, -Movimiento.cantidad), else_=0)),
            func.sum(case((Movimiento.motivo == MOTIVO_SOBRANTE, Movimiento.cantidad), else_=0)),
            func.max(case((Movimiento.motivo != MOTIVO_MERMA_DEVUELTA, Movimiento.fecha))),
        )
        .filter(Movimiento.rollo_id.in_(rollo_ids), Movimiento.motivo.in_((MOTIVO_MERMA, MOTIVO_MERMA_DEVUELTA, MOTIVO_SOBRANTE)))
        .group_by(Movimiento.rollo_id)
        .all()
    )
    return {rollo_id: (round(float(merma or 0), 2), round(float(sobrante or 0), 2), fecha)
            for rollo_id, merma, sobrante, fecha in filas}


def rollos_con_merma_o_sobrante(db: Session):
    """Subconsulta: ids de los rollos con merma o metros de más registrados."""
    return (
        db.query(Movimiento.rollo_id)
        .filter(Movimiento.rollo_id.isnot(None), Movimiento.motivo.in_((MOTIVO_MERMA, MOTIVO_SOBRANTE)))
        .distinct()
    )


def asignar_merma_y_sobrante(db: Session, rollos: list[Rollo]) -> None:
    """Llena merma_metros y sobrante_metros (atributos de respuesta) de cada rollo."""
    datos = merma_y_sobrante_por_rollo(db, [r.id for r in rollos])
    for rollo in rollos:
        rollo.merma_metros, rollo.sobrante_metros, rollo.fecha_merma = datos.get(rollo.id, (0.0, 0.0, None))
