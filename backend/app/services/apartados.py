"""Reglas transaccionales del módulo Apartados: reserva de material por
cotización de cliente y su flujo hasta producción y entrega.

La reserva de ROLLO se maneja siempre a nivel de CÓDIGO DE CLASIFICACIÓN
(`Rollo.codigo_interno`, el mismo color + calibre por el que ya se agrupan
los rollos en "Rollos almacenados"), nunca de rollo específico ni de
`Rollo.familia` — ese campo es de reclasificación manual y no se llena en
ningún flujo de carga. Los metros "reservados" de un código son la suma de
lo pendiente (`metros_requeridos - metros_consumidos`) de los ítems de
apartados en un estado activo. No se guarda un contador aparte que se pueda
desincronizar — se deriva siempre de los apartados vigentes, y por eso
liberar un apartado (cancelarlo o terminarlo) libera su reserva sin tocar
ningún otro dato.

La reserva de STOCK (`ModalidadApartado.POR_STOCK`) sigue el mismo principio,
pero identifica el producto por `Producto.id` (`ApartadoItem.producto_id`)
en vez de un código agregado — cada producto es independiente (ej. AM-A y
AM-R nunca se mezclan). Un mismo `Apartado` puede mezclar ítems POR_ROLLO y
POR_STOCK: la modalidad vive en cada `ApartadoItem`, nunca en el `Apartado`.
A diferencia de rollo (que se descuenta en `registrar_produccion`, un
endpoint aparte), el stock de un ítem POR_STOCK se descuenta acá mismo, en
`marcar_produccion_terminada` — nunca al crear el apartado, nunca en
`marcar_entregado` (que ya no vuelve a tocarlo).
"""

import re
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import case, exists, func, or_
from sqlalchemy.orm import Session

from app.models.apartado import Apartado, ApartadoItem, EstadoApartado, ModalidadApartado
from app.models.bodega import Bodega
from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.models.usuario import RolUsuario, Usuario
from app.services.material_en_camino import metros_en_camino_codigo, metros_por_repartir_codigo
from app.services.venta_entre_empresas import compradora_por_cliente, pasar_producto_a_compradora
from app.services.modelos_teja import modelo_de_teja, modelo_en_descripcion, normalizar_modelo_teja
from app.services.prestamos import PRODUCTO, registrar_prestamo
from app.services.empresas import AMBAS_EMPRESAS, EMPRESAS_CONOCIDAS
from app.services.productos import nuevo_producto_en_bodega, sacar_de_segunda
from app.services.seccionados import LAMINA_LISA, metros_de_linea
from app.schemas.apartados import SepararApartadoRequest, ApartadoCrear, ApartadoEditar, UnirApartadoRequest

ESTADOS_RESERVA_ACTIVA = (
    EstadoApartado.APARTADO,
    EstadoApartado.ENVIADO_A_PRODUCCION,
    EstadoApartado.EN_PRODUCCION,
)

# De qué empresa sale el material de cada línea, en una consulta (necesita el
# join con Apartado): la de la línea si la tiene, si no la de la cotización.
# Es la misma regla de ApartadoItem.empresa_de_linea.
EMPRESA_DE_LINEA = func.coalesce(func.nullif(ApartadoItem.empresa_material, ""), Apartado.empresa)


def de_la_empresa(empresa: str):
    """Filtro: líneas cuyo material puede salir de `empresa` (las suyas y las
    de "Material de las dos empresas", que cuentan como apartadas para las dos
    hasta que se produzcan)."""
    return EMPRESA_DE_LINEA.in_((empresa, AMBAS_EMPRESAS))


def empresa_material_de(empresa_linea: str, empresa_cotizacion: str) -> str:
    """Lo que se guarda en ApartadoItem.empresa_material: vacío si es la misma
    empresa de la cotización."""
    empresa_linea = (empresa_linea or "").strip().upper()
    # "AMBAS" se guarda tal cual: no es la empresa de la cotización.
    return "" if not empresa_linea or empresa_linea == (empresa_cotizacion or "").strip().upper() else empresa_linea


def item_que_aparta_rollo(db: Session, rollo_id: int) -> ApartadoItem | None:
    """La línea de "rollo completo" de una cotización activa que tiene ese rollo apartado."""
    return (
        db.query(ApartadoItem)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(ApartadoItem.rollo_id == rollo_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos > 0.005)
        .first()
    )


def exigir_rollo_libre(db: Session, rollo: Rollo, *, item_id: int | None = None, maquila_de: int | None = None) -> None:
    """Un rollo vendido completo en una cotización solo sale por esa línea:
    nadie más lo consume, lo produce ni lo traslada. Lo mismo un rollo
    aceptado para un traslado a otra bodega, mientras no llegue, y el
    material de un cliente (maquila): solo para su cotización (`maquila_de`)."""
    from app.services.maquila import exigir_rollo_no_de_cliente
    from app.services.transferencias import traslado_en_curso_del_rollo

    if rollo.maquila_apartado_id and rollo.maquila_apartado_id != maquila_de:
        exigir_rollo_no_de_cliente(rollo)
    traslado = traslado_en_curso_del_rollo(db, rollo.id)
    if traslado is not None:
        raise HTTPException(
            status_code=400,
            detail=f"El rollo {rollo.identificador_rollo} está apartado para el traslado #{traslado.id} "
            f"({'va en camino' if traslado.estado.value == 'despachada' else 'aceptado, sin despachar'}): no se puede usar para otra cosa.",
        )
    item = item_que_aparta_rollo(db, rollo.id)
    if item is not None and item.id != item_id:
        ap = item.apartado
        raise HTTPException(
            status_code=400,
            detail=f"El rollo {rollo.identificador_rollo} está apartado completo para la cotización "
            f"{ap.numero_cotizacion}{f' ({ap.cliente})' if ap.cliente else ''}: no se puede usar para otra cosa. "
            f"Si lo trasladas para despachar esa misma cotización desde otra bodega, escribe "
            f"{numero_sin_empresa(ap.numero_cotizacion)} en «Cotización» al pedirlo.",
        )


def linea_del_rollo_para_cotizacion(db: Session, rollo_id: int, numero_cotizacion: str) -> ApartadoItem | None:
    """La línea de rollo completo que aparta ese rollo, si es de la cotización
    para la que se pide el traslado (ej. se despacha desde otra bodega)."""
    item = item_que_aparta_rollo(db, rollo_id)
    numero = numero_sin_empresa((numero_cotizacion or "").strip())
    if item is None or not numero or numero_sin_empresa(item.apartado.numero_cotizacion) != numero:
        return None
    return item


def cortes_de_la_cotizacion(db: Session, *, bodega_id: int, codigo_interno: str, numero_cotizacion: str,
                            empresa: str = "") -> list[ApartadoItem]:
    """Las líneas de corte (no rollo completo) de esa cotización en esa bodega,
    de ese código y sin nada producido: si se pide un rollo de aquí para esa
    misma cotización, es porque se va a fabricar en la otra bodega. Sus metros
    no frenan el traslado y, al recibir el rollo, las líneas se van con él."""
    numero = numero_sin_empresa((numero_cotizacion or "").strip())
    if not numero:
        return []
    filtro = ApartadoItem.codigo_interno == codigo_interno
    if empresa:
        filtro = filtro & func.coalesce(EMPRESA_DE_LINEA, "").in_((empresa, "", AMBAS_EMPRESAS))
    items = (
        db.query(ApartadoItem).join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                ApartadoItem.modalidad == ModalidadApartado.POR_ROLLO, ApartadoItem.rollo_id.is_(None), filtro)
        .all()
    )
    return [it for it in items
            if numero_sin_empresa(it.apartado.numero_cotizacion) == numero
            and (it.metros_consumidos or 0) <= 0.005 and not it.producciones
            and (it.metros_requeridos or 0) > 0.005]


def mover_linea_a_bodega(db: Session, item: ApartadoItem, bodega_id: int) -> Apartado:
    """El rollo de una línea de rollo completo llegó a otra bodega por un
    traslado para esa misma cotización: la línea pasa a la parte de la
    cotización en esa bodega (se crea si no hay; si la línea era lo único, la
    parte entera cambia de bodega), para darle la salida desde allá."""
    origen = item.apartado
    if origen.bodega_id == bodega_id:
        return origen
    destino = (
        db.query(Apartado)
        .filter(Apartado.bodega_id == bodega_id, Apartado.numero_cotizacion == origen.numero_cotizacion,
                Apartado.empresa == origen.empresa, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), Apartado.id != origen.id)
        .first()
    )
    if destino is None and len(origen.items) == 1:
        origen.bodega_id = bodega_id
        return origen
    if destino is None:
        columnas = [c.key for c in Apartado.__table__.columns if c.key not in ("id", "bodega_id")]
        destino = Apartado(**{c: getattr(origen, c) for c in columnas}, bodega_id=bodega_id)
        db.add(destino)
        db.flush()
    origen.items.remove(item)
    destino.items.append(item)
    if not origen.items:
        # Como al unir cotizaciones: la parte vacía queda anulada (se sabe a dónde fue su línea).
        origen.estado = EstadoApartado.CANCELADO
        nota = "Su rollo se trasladó y la línea pasó a la otra bodega."
        origen.observaciones = f"{origen.observaciones} · {nota}" if origen.observaciones else nota
    db.flush()
    return destino


def rollos_en_traslado(db: Session, rollo_ids) -> set[int]:
    """De esos rollos, los aceptados o en camino para un traslado: siguen
    anotados en su bodega hasta que los reciben, pero ya no son de ella (no
    cubren cotizaciones ni dejan sacar otro rollo contando con sus metros)."""
    from app.models.solicitud import ESTADOS_TRASLADO_EN_CURSO, Solicitud

    ids = [i for i in rollo_ids if i is not None]
    if not ids:
        return set()
    return {i for (i,) in db.query(Solicitud.rollo_id).filter(
        Solicitud.rollo_id.in_(ids), Solicitud.estado.in_(ESTADOS_TRASLADO_EN_CURSO))}


def rollos_apartados_completos(db: Session, rollo_ids) -> set[int]:
    ids = list(rollo_ids)
    if not ids:
        return set()
    filas = (
        db.query(ApartadoItem.rollo_id)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(ApartadoItem.rollo_id.in_(ids), Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos > 0.005)
        .all()
    )
    return {f[0] for f in filas}


def kilos_rollo(peso_neto: float | None) -> int | None:
    """Mismo criterio que la pantalla: por debajo de 100 viene en toneladas."""
    if not peso_neto or peso_neto <= 0:
        return None
    return round(peso_neto * 1000 if peso_neto < 100 else peso_neto)


def tabla_espesores(db: Session) -> dict:
    from app.models.equivalencias import TablaEspesorEquivalencia

    return {e.espesor: e for e in db.query(TablaEspesorEquivalencia).all()}


def kilos_actuales_rollo(db: Session, rollo: Rollo, espesores: dict | None = None) -> int | None:
    """Lo que pesa HOY el rollo: si ya se usó una parte, por los metros que le
    quedan y el peso por metro de su espesor; si está entero, su peso neto (el
    de la etiqueta). `espesores` (tabla_espesores) evita consultarla por rollo."""
    from app.services.clasificacion import peso_actual_del_rollo

    if (rollo.metros_consumidos or 0) > 0.005:
        espesores = espesores if espesores is not None else tabla_espesores(db)
        toneladas = peso_actual_del_rollo(rollo, espesores)
        if toneladas is not None:
            return round(toneladas * 1000)
    return kilos_rollo(rollo.peso_neto)


def descripcion_rollo_completo(db: Session, rollo: Rollo) -> str:
    kilos = kilos_actuales_rollo(db, rollo)
    detalle = " - ".join(p for p in (f"{kilos} KG" if kilos else "", f"{rollo.metros_disponibles:g} MTS") if p)
    nombre = rollo.descripcion or rollo.codigo_interno
    return f"1 ROLLO {nombre} ({detalle}) - rollo {rollo.identificador_rollo}"[:255]


def preparar_rollo_completo(db: Session, linea, bodega_id: int) -> None:
    """Llena la línea con el código y los metros del rollo (1 rollo = todos
    sus metros) y valida que ese rollo se pueda vender completo."""
    from app.services.envios import envio_pendiente_del_rollo

    rollo = db.get(Rollo, linea.rollo_id)
    if rollo is None:
        raise HTTPException(status_code=404, detail="Ese rollo no existe.")
    envio = envio_pendiente_del_rollo(db, rollo.id)
    # Un rollo que Admin Inventario le envió a esta bodega se puede vender
    # antes de que llegue: la salida espera a que la bodega confirme el envío.
    if envio is not None and envio.bodega_destino_id != bodega_id:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} va en un envío hacia otra bodega.")
    if envio is None and rollo.bodega_id != bodega_id:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} no está en la bodega de donde sale esa línea.")
    if (rollo.metros_disponibles or 0) <= 0.005:
        raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} ya está agotado.")
    exigir_rollo_libre(db, rollo, item_id=getattr(linea, "id", None))
    linea.modalidad = ModalidadApartado.POR_ROLLO
    linea.codigo_interno = rollo.codigo_interno
    linea.cantidad = 1
    linea.medida = round(rollo.metros_disponibles, 2)
    if not (linea.descripcion or "").strip():
        linea.descripcion = descripcion_rollo_completo(db, rollo)


def _solo_rollos_completos(items) -> bool:
    """Todo lo de rollo es "rollo completo": no hay nada que producir en Planta."""
    de_rollo = [it for it in items if it.modalidad == ModalidadApartado.POR_ROLLO]
    return bool(de_rollo) and all(it.rollo_id for it in de_rollo)


def sin_rollos_en_camino():
    """Filtro SQL (con `Apartado` ya unido): deja fuera las líneas de rollo
    completo cuyo rollo todavía no está en la bodega de la cotización -- va
    en un envío de Admin Inventario hacia ella. Ese rollo trae sus propios
    metros: no debe quitarle material a lo que ya hay en la bodega."""
    return or_(ApartadoItem.rollo_id.is_(None),
               exists().where(Rollo.id == ApartadoItem.rollo_id, Rollo.bodega_id == Apartado.bodega_id))


def rollo_en_camino(item: ApartadoItem) -> bool:
    """La línea es de un rollo completo que todavía no llega a su bodega."""
    return item.rollo_id is not None and item.rollo is not None and item.rollo.bodega_id != item.apartado.bodega_id


def metros_reservados_codigo(db: Session, *, bodega_id: int, codigo_interno: str, empresa: str = "") -> float:
    """Con `empresa`, solo lo apartado de material de esa empresa (la de cada línea)."""
    consulta = (
        db.query(func.coalesce(func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos), 0))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(
            Apartado.bodega_id == bodega_id,
            Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
            ApartadoItem.codigo_interno == codigo_interno,
            sin_rollos_en_camino(),
        )
    )
    if empresa:
        consulta = consulta.filter(de_la_empresa(empresa))
    total = consulta.scalar()
    return round(float(total or 0), 2)


def metros_reservados_por_bodega(db: Session, *, bodega_id: int) -> list[dict]:
    """Metros reservados (apartados activos) agrupados por código, para toda la
    bodega — usado para mostrar el descuento junto al stock físico en
    "Rollos almacenados" sin repetir una consulta por código."""
    filas = (
        db.query(
            ApartadoItem.codigo_interno,
            func.coalesce(func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos), 0),
        )
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        # Solo reservas de ROLLO: los ítems POR_STOCK no tienen código (NULL)
        # y producían una fila {codigo_interno: None} que hacía fallar la
        # respuesta -- "Rollos almacenados" terminaba mostrando 0 m reservados.
        .filter(
            Apartado.bodega_id == bodega_id,
            Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
            ApartadoItem.modalidad == ModalidadApartado.POR_ROLLO,
            sin_rollos_en_camino(),
        )
        .group_by(ApartadoItem.codigo_interno)
        .all()
    )
    return [{"codigo_interno": codigo, "metros_reservados": round(float(total or 0), 2)} for codigo, total in filas]


def bloquear_rollos_codigo(db: Session, *, bodega_id: int | None, codigo_interno: str) -> list[Rollo]:
    """Bloquea (FOR UPDATE) TODOS los rollos de un código en una bodega,
    siempre en el mismo orden (por id) para que dos operaciones sobre rollos
    distintos del mismo código no se bloqueen entre sí (deadlock). Es el
    candado que serializa todo lo que toca la reserva de ese código:
    apartados, consumos, producción, salidas y transferencias.
    `populate_existing` recarga los valores ya bloqueados aunque el rollo se
    hubiera leído antes en esta misma sesión.

    Antes de recargar se guardan (flush) los cambios pendientes: la sesión no
    hace autoflush, y `populate_existing` pisaba con lo de la base los metros
    ya descontados en esta misma operación. Pasó en la salida de la PEND-116
    (10-nov): dos líneas del mismo código y el primer rollo quedó con todos
    sus metros aunque su salida sí se anotó."""
    db.flush()
    return (
        db.query(Rollo)
        .filter(Rollo.bodega_id == bodega_id, Rollo.codigo_interno == codigo_interno)
        .order_by(Rollo.id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def _cotizaciones_que_reservan(db: Session, *, bodega_id: int | None, filtro) -> str:
    cotizaciones = (
        db.query(Apartado.numero_cotizacion)
        .join(ApartadoItem, ApartadoItem.apartado_id == Apartado.id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), filtro)
        .distinct()
        .limit(6)
        .all()
    )
    nombres = [c for (c,) in cotizaciones]
    if not nombres:
        return ""
    texto = ", ".join(nombres[:5])
    return f" (apartados: {texto}{', ...' if len(nombres) > 5 else ''})"


# Quién se queda primero con el material: las que ya se enviaron a producción
# (en el orden en que se enviaron), después las que siguen en "Apartado" (por
# fecha). Estar creada antes no hace dueña: la que se va primero se lo lleva.
ORDEN_DE_RESERVA = (case((Apartado.estado == EstadoApartado.APARTADO, 1), else_=0),
                    func.coalesce(Apartado.fecha_enviado_a_produccion, Apartado.fecha_creacion), Apartado.fecha_creacion, Apartado.id)


def _items_activos_en_orden(db: Session, *, bodega_id: int | None, filtro) -> list[ApartadoItem]:
    return (
        db.query(ApartadoItem)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), filtro)
        .order_by(*ORDEN_DE_RESERVA, ApartadoItem.id)
        .all()
    )


def _repartir_en_orden(items: list[ApartadoItem], pendiente, fisico: float) -> dict[int, float]:
    """Reparte lo físico entre las reservas por orden de creación: la
    cotización más antigua se cubre primero. Con material "en camino" lo
    reservado puede superar lo físico, y lo que falta le toca siempre a las
    más nuevas -- nunca bloquea a una anterior que sí tenía su material."""
    restante = max(float(fisico), 0.0)
    cubierto: dict[int, float] = {}
    for item in items:
        necesita = max(float(pendiente(item)), 0.0)
        cubierto[item.id] = round(min(necesita, restante), 2)
        restante -= cubierto[item.id]
    return cubierto


def _repartir_lamina(items: list[ApartadoItem], fisico: float, por_fecha: bool = False) -> dict[int, float]:
    """Cobertura de las líneas de lámina de un código. Solo los rollos
    vendidos completos se quedan con su material (por orden de creación);
    las cotizaciones de cortes NO se bloquean entre ellas: cada una se cubre
    con lo que dejan los rollos completos, sin importar si es vieja o nueva
    (una cotización que dura dos meses no frena a las que fabrican ya)."""
    pendiente = lambda it: max(float((it.metros_requeridos or 0) - (it.metros_consumidos or 0)), 0.0)
    # Un rollo completo que viene en camino trae sus metros: no toma de lo físico.
    completos = [it for it in items if it.rollo_id is not None and not rollo_en_camino(it)]
    cubierto = _repartir_en_orden(completos, pendiente, fisico)
    cubierto.update({it.id: 0.0 for it in items if it.rollo_id is not None and rollo_en_camino(it)})
    libre = max(float(fisico) - sum(cubierto.values()), 0.0)
    usado: dict[int, float] = {}
    for item in items:
        if item.rollo_id is not None:
            continue
        # Las líneas de una misma cotización sí suman entre ellas. Con
        # por_fecha (lo que hay que pedir) suman todas: lo que falta en total.
        grupo = 0 if por_fecha else item.apartado_id
        resta = max(libre - usado.get(grupo, 0.0), 0.0)
        cubierto[item.id] = round(min(pendiente(item), resta), 2)
        usado[grupo] = usado.get(grupo, 0.0) + cubierto[item.id]
    return cubierto


def cobertura_producto(db: Session, *, producto: Producto, por_fecha: bool = False) -> dict[int, float]:
    """Unidades realmente cubiertas de cada ítem POR_STOCK activo del producto.
    Las ya enviadas a producción se cubren primero (por fecha); las que siguen
    en "Apartado" NO se adueñan del material entre ellas: cada una se cubre con
    lo que dejan las enviadas, sin importar si es vieja o nueva (igual que los
    cortes de lámina). La que se envía primero a producción se lo lleva."""
    items = _items_activos_en_orden(db, bodega_id=producto.bodega_id,
                                    filtro=(ApartadoItem.producto_id == producto.id) & ApartadoItem.hay_fisico.is_(False))
    pendiente = lambda it: 0 if it.stock_descontado else it.cantidad
    enviadas = [it for it in items if it.apartado.estado != EstadoApartado.APARTADO]
    cubierto = _repartir_en_orden(enviadas, pendiente, float(producto.stock))
    libre = max(float(producto.stock) - sum(cubierto.values()), 0.0)
    usado: dict[int, float] = {}
    for item in items:
        if item.id in cubierto:
            continue
        # Las líneas de una misma cotización sí suman entre ellas. Con
        # por_fecha (lo que hay que pedir) suman todas: lo que falta en total.
        grupo = 0 if por_fecha else item.apartado_id
        resta = max(libre - usado.get(grupo, 0.0), 0.0)
        cubierto[item.id] = round(min(max(float(pendiente(item)), 0.0), resta), 2)
        usado[grupo] = usado.get(grupo, 0.0) + cubierto[item.id]
    return cubierto


def faltantes_apartado(db: Session, apartado: Apartado) -> list[str]:
    """Lo que todavía no está físicamente en la bodega para este apartado
    (material comprado que viene en camino). Vacío = todo su material ya está."""
    return faltantes_de_apartados(db, [apartado]).get(apartado.id, [])


def faltantes_de_apartados(db: Session, apartados: list[Apartado],
                           detalle: dict[int, list[tuple[str, str, float, bool]]] | None = None,
                           por_fecha: bool = False) -> dict[int, list[str]]:
    """Lo mismo que faltantes_apartado, pero para una lista entera con pocas
    consultas: la cobertura de cada (bodega, código) se calcula UNA vez (una
    consulta para los metros físicos y otra para las reservas activas), no por
    cada cotización. Con la base remota (Supabase) cada consulta cuesta, y la
    lista de Apartados se volvía eterna con unas decenas de cotizaciones.
    Con `detalle`, anota por apartado cada faltante como (código, empresa,
    cuánto falta, es de rollo) para ver si ya viene en camino."""
    activos = [a for a in apartados if a.estado in ESTADOS_RESERVA_ACTIVA]
    resultado: dict[int, list[str]] = {}
    if not activos:
        return resultado
    # Por empresa del material de cada línea: un rollo de Asia no cubre una
    # línea con material de Arquitejas.
    claves = {(a.bodega_id, it.codigo_interno, it.empresa_de_linea) for a in activos for it in a.items
              if it.modalidad != ModalidadApartado.POR_STOCK and it.codigo_interno}
    coberturas: dict[tuple, dict[int, float]] = {}
    if claves:
        bodegas = {b for b, _, _ in claves}
        codigos = {c for _, c, _ in claves}
        fisicos_codigo: dict[tuple, float] = {}
        fisicos: dict[tuple, float] = {}
        for b, c, e, total in (
            db.query(Rollo.bodega_id, Rollo.codigo_interno, Rollo.empresa, func.sum(Rollo.metros_disponibles))
            .filter(Rollo.bodega_id.in_(bodegas), Rollo.codigo_interno.in_(codigos))
            .group_by(Rollo.bodega_id, Rollo.codigo_interno, Rollo.empresa)
        ):
            fisicos[(b, c, e or "")] = float(total or 0)
            fisicos_codigo[(b, c)] = fisicos_codigo.get((b, c), 0.0) + float(total or 0)
        en_orden: dict[tuple, list[ApartadoItem]] = {}
        todas_en_orden: dict[tuple, list[ApartadoItem]] = {}
        for item, bodega_id, empresa in (
            db.query(ApartadoItem, Apartado.bodega_id, EMPRESA_DE_LINEA)
            .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
            .filter(Apartado.bodega_id.in_(bodegas), Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                    ApartadoItem.codigo_interno.in_(codigos))
            .order_by(*ORDEN_DE_RESERVA, ApartadoItem.id)
        ):
            empresa = empresa or ""
            en_orden.setdefault((bodega_id, item.codigo_interno, empresa), []).append(item)
            todas_en_orden.setdefault((bodega_id, item.codigo_interno), []).append(item)
            if empresa == AMBAS_EMPRESAS:
                # Las de las dos empresas también compiten por el material de cada una.
                for sigla in EMPRESAS_CONOCIDAS:
                    en_orden.setdefault((bodega_id, item.codigo_interno, sigla), []).append(item)
        for clave in claves:
            b, c, e = clave
            if e == AMBAS_EMPRESAS:
                # Material de las dos empresas: todo lo del código, contra todas sus líneas.
                lineas, fisico = todas_en_orden.get((b, c), []), fisicos_codigo.get((b, c), 0.0)
            else:
                # Cotización sin empresa (antigua): cuenta todo lo del código.
                lineas, fisico = en_orden.get(clave, []), (fisicos.get(clave, 0.0) if e else fisicos_codigo.get((b, c), 0.0))
            coberturas[clave] = _repartir_lamina(lineas, fisico, por_fecha)
    # Los productos de todas las líneas de stock, de una sola consulta.
    ids_producto = {it.producto_id for a in activos for it in a.items
                    if it.modalidad == ModalidadApartado.POR_STOCK and it.producto_id}
    productos = {p.id: p for p in db.query(Producto).filter(Producto.id.in_(ids_producto))} if ids_producto else {}
    coberturas_producto: dict[int, dict[int, float]] = {}
    donde_producto: dict[tuple, list] = {}
    # Primero qué le falta a cada línea; el "hay en ..." de las de rollo se
    # saca después para todos los códigos a la vez (antes eran 5 consultas por
    # cada línea con faltante y la lista de Apartados tardaba muchísimo).
    pendientes: list[tuple[int, str, float, str, str]] = []
    for apartado in activos:
        resultado[apartado.id] = []
        for item in apartado.items:
            if item.modalidad == ModalidadApartado.POR_STOCK:
                if item.stock_descontado or item.hay_fisico:
                    continue
                producto = productos.get(item.producto_id)
                if producto is None:
                    continue
                if producto.id not in coberturas_producto:
                    coberturas_producto[producto.id] = cobertura_producto(db, producto=producto, por_fecha=por_fecha)
                falta = round(item.cantidad - coberturas_producto[producto.id].get(item.id, 0), 2)
                if falta > 0.005:
                    if detalle is not None:
                        detalle.setdefault(apartado.id, []).append((producto.codigo, producto.empresa or "", falta, False))
                    clave_p = (producto.id, apartado.bodega_id)
                    if clave_p not in donde_producto:
                        donde_producto[clave_p] = disponible_empresa_producto(db, producto=producto, bodega_despacho=apartado.bodega_id)[1]
                    donde = donde_producto[clave_p]
                    resultado[apartado.id].append(f"faltan {falta:g} de {producto.codigo}" + (f" (hay en {_texto_donde(donde)})" if donde else "")
                                                  + _de_la_otra_empresa_producto(db, producto, apartado.bodega_id))
            else:
                pendiente = (item.metros_requeridos or 0) - (item.metros_consumidos or 0)
                clave = (apartado.bodega_id, item.codigo_interno, item.empresa_de_linea)
                falta = round(pendiente - coberturas.get(clave, {}).get(item.id, 0), 2)
                if falta > 0.005:
                    if detalle is not None:
                        detalle.setdefault(apartado.id, []).append((item.codigo_interno, item.empresa_de_linea or "", falta, True))
                    # Lugar en la lista para que el orden de los avisos no cambie.
                    resultado[apartado.id].append("")
                    pendientes.append((apartado.id, item.codigo_interno, falta, item.empresa_de_linea or "", apartado.bodega_id))
    if pendientes:
        libres = _libre_por_bodega_codigos(db, {(c, "" if e == AMBAS_EMPRESAS else e) for _, c, _, e, _ in pendientes}
                                           | {(c, o) for _, c, _, e, _ in pendientes for o in EMPRESAS_CONOCIDAS
                                              if e in EMPRESAS_CONOCIDAS and o != e})
        bodegas = _bodegas_por_id(db)
        # Los rollos de cada bodega, para que el aviso diga cuáles buscar (lo
        # libre es la suma de todos menos lo apartado: no es un rollo de esos metros).
        rollos_de = (db.query(Rollo.codigo_interno, Rollo.empresa, Rollo.bodega_id, Rollo.identificador_rollo, Rollo.metros_disponibles)
                     .filter(Rollo.codigo_interno.in_({c for _, c, _, _, _ in pendientes}), Rollo.bodega_id.isnot(None),
                             Rollo.metros_disponibles > 0.005)
                     .order_by(Rollo.metros_disponibles.desc()).all())
        for apartado_id, codigo, falta, empresa, bodega_despacho in pendientes:
            empresa = "" if empresa == AMBAS_EMPRESAS else empresa
            donde = sorted(
                ((bodegas[b].nombre, round(libre, 2)) for b, libre in libres.get((codigo, empresa), {}).items()
                 if b != bodega_despacho and libre > 0.005 and b in bodegas and not bodegas[b].lejana),
                key=lambda d: -d[1],
            )
            textos = []
            for nombre, libre in donde:
                b = next(i for i, bod in bodegas.items() if bod.nombre == nombre)
                rollos = [(ident, m) for c, e, rb, ident, m in rollos_de
                          if c == codigo and rb == b and (not empresa or (e or "") in (empresa, AMBAS_EMPRESAS))]
                apartado_alli = sum(m for _, m in rollos) - libre
                partes = [", ".join(f"rollo {ident} de {_metros(m)}" for ident, m in rollos[:3])
                          + (f" y {len(rollos) - 3} rollos más" if len(rollos) > 3 else "")]
                if apartado_alli > 0.005:
                    partes.append(f"{_metros(apartado_alli)} apartados")
                partes.append(f"quedan {_metros(libre)} libres")
                textos.append(f"{nombre}: " + ", ".join(p for p in partes if p))
            lista = resultado[apartado_id]
            otra_aqui = sum(libre for o in EMPRESAS_CONOCIDAS if empresa in EMPRESAS_CONOCIDAS and o != empresa
                            for b, libre in libres.get((codigo, o), {}).items() if b == bodega_despacho and libre > 0.005)
            otra = next((o for o in EMPRESAS_CONOCIDAS if empresa in EMPRESAS_CONOCIDAS and o != empresa), "")
            lista[lista.index("")] = (f"faltan {falta:g} m de {codigo}" + (f" (hay en {'; '.join(textos)})" if textos else "")
                                      + (f" · aquí hay {_metros(otra_aqui)} libres de {EMPRESAS_CONOCIDAS[otra]}" if otra_aqui > 0.005 else ""))
    return resultado


def _cuanto_viene_hacia(db: Session, bodega_id: int, codigo: str, empresa: str, es_rollo: bool) -> float:
    """Lo que de un código ya viene en camino hacia una bodega: los traslados
    ya despachados hacia ella y, para la lámina, lo comprado que viene en
    camino y lo que Admin Inventario tiene por repartir (incluye sus envíos
    sin confirmar: el rollo sigue sin bodega hasta que lo reciben)."""
    from app.models.envio import Envio, EnvioItem, EstadoEnvio
    from app.models.solicitud import EstadoSolicitud, Solicitud
    empresa = "" if empresa == AMBAS_EMPRESAS else empresa
    traslados = db.query(func.coalesce(func.sum(Solicitud.cantidad), 0)).filter(
        Solicitud.estado == EstadoSolicitud.DESPACHADA, Solicitud.bodega_solicitante_id == bodega_id,
        Solicitud.producto_codigo == codigo,
        Solicitud.rollo_id.isnot(None) if es_rollo else Solicitud.rollo_id.is_(None))
    if empresa:
        traslados = traslados.filter(Solicitud.empresa == empresa)
    total = float(traslados.scalar() or 0)
    if es_rollo:
        total += metros_en_camino_codigo(db, codigo_interno=codigo, empresa=empresa)
        total += metros_por_repartir_codigo(db, codigo_interno=codigo, empresa=empresa)
    else:
        envios = (
            db.query(func.coalesce(func.sum(EnvioItem.cantidad), 0)).join(Envio, Envio.id == EnvioItem.envio_id)
            .filter(Envio.estado == EstadoEnvio.PENDIENTE_CONFIRMACION, Envio.bodega_destino_id == bodega_id,
                    EnvioItem.rollo_id.is_(None), EnvioItem.producto_codigo == codigo)
        )
        if empresa:
            envios = envios.filter(EnvioItem.empresa == empresa)
        total += float(envios.scalar() or 0)
    return round(total, 2)


def faltantes_que_no_vienen(db: Session, apartados: list[Apartado]) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    """(faltantes, lo que de eso NO viene en camino) por apartado. Una
    cotización que solo espera material que ya viene se puede enviar a
    producción: Planta la produce cuando llegue."""
    detalle: dict[int, list[tuple[str, str, float, bool]]] = {}
    faltantes = faltantes_de_apartados(db, apartados, detalle)
    bodega_de = {a.id: a.bodega_id for a in apartados}
    viene: dict[tuple, float] = {}
    sin_camino: dict[int, list[str]] = {}
    for apartado_id, lineas in detalle.items():
        por_codigo: dict[tuple, float] = {}
        for codigo, empresa, falta, es_rollo in lineas:
            por_codigo[(codigo, empresa, es_rollo)] = por_codigo.get((codigo, empresa, es_rollo), 0.0) + falta
        for (codigo, empresa, es_rollo), falta in por_codigo.items():
            clave = (bodega_de[apartado_id], codigo, empresa, es_rollo)
            if clave not in viene:
                viene[clave] = _cuanto_viene_hacia(db, *clave)
            if viene[clave] + 0.005 < falta:
                sin_camino.setdefault(apartado_id, []).append(
                    f"faltan {round(falta - viene[clave], 2):g}{' m' if es_rollo else ''} de {codigo} que no vienen en camino")
    return faltantes, sin_camino


def _libre_por_bodega_codigos(db: Session, claves: set[tuple[str, str]]) -> dict[tuple[str, str], dict[int, float]]:
    """Por (código, empresa): lo físico menos lo apartado en cada bodega, igual
    que en disponible_empresa_codigo, pero de todos los códigos en dos
    consultas. Empresa "" = las dos empresas juntas (cotización antigua)."""
    codigos = {c for c, _ in claves}
    fisico = (
        db.query(Rollo.codigo_interno, Rollo.empresa, Rollo.bodega_id, func.sum(Rollo.metros_disponibles))
        .filter(Rollo.codigo_interno.in_(codigos), Rollo.bodega_id.isnot(None))
        .group_by(Rollo.codigo_interno, Rollo.empresa, Rollo.bodega_id).all()
    )
    reservado = (
        db.query(ApartadoItem.codigo_interno, EMPRESA_DE_LINEA, Apartado.bodega_id,
                 func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.codigo_interno.in_(codigos))
        .group_by(ApartadoItem.codigo_interno, EMPRESA_DE_LINEA, Apartado.bodega_id).all()
    )
    libres: dict[tuple[str, str], dict[int, float]] = {}
    for codigo, empresa in claves:
        por_bodega = libres.setdefault((codigo, empresa), {})
        for filas, signo in ((fisico, 1), (reservado, -1)):
            for c, e, b, total in filas:
                if c == codigo and (not empresa or (e or "") in (empresa, AMBAS_EMPRESAS)):
                    por_bodega[b] = por_bodega.get(b, 0.0) + signo * float(total or 0)
    return libres


def validar_reserva_rollos(
    db: Session, *, bodega_id: int | None, codigo_interno: str, metros_salen: float,
    rollos_codigo: list[Rollo], metros_reserva_propia: float = 0.0, apartado_item_id: int | None = None,
    otros_item_ids: list[int] | tuple[int, ...] = (), empresa: str = "",
) -> None:
    """Impide que salga material de un código que ya está apartado.

    Lo libre de un código es lo físico (metros de sus rollos en la bodega)
    menos lo reservado por apartados activos. Una operación saca
    `metros_salen`, de los cuales `metros_reserva_propia` salen de SU PROPIA
    reserva (la producción de un apartado consume lo que ese apartado tiene
    reservado): solo el resto tiene que caber en lo libre. Así, después de
    la operación, lo físico nunca queda por debajo de lo reservado.
    `rollos_codigo` deben venir de `bloquear_rollos_codigo` (ya bloqueados)
    para que nadie cambie los números mientras se valida.

    Con `empresa` (la del rollo que sale), la cuenta es solo de esa empresa:
    sus rollos y las líneas con material suyo, igual que los faltantes de
    Apartados. Antes se sumaban las dos y un rollo de Arquitejas "cubría" una
    cotización de Asia (y al revés). Los rollos y las cotizaciones viejas sin
    empresa cuentan para las dos."""
    filtro = ApartadoItem.codigo_interno == codigo_interno
    if empresa:
        rollos_codigo = [r for r in rollos_codigo if (r.empresa or "") in (empresa, "")]
        filtro = filtro & func.coalesce(EMPRESA_DE_LINEA, "").in_((empresa, "", AMBAS_EMPRESAS))
    # Un rollo que ya se va en un traslado no cuenta: si no, se podía aceptar
    # otro traslado (o consumir otro rollo) con los metros de ese.
    en_traslado = rollos_en_traslado(db, [r.id for r in rollos_codigo])
    fisico = round(sum(r.metros_disponibles for r in rollos_codigo if r.id not in en_traslado), 2)
    reservado = round(float(
        db.query(func.coalesce(func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos), 0))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), filtro, sin_rollos_en_camino())
        .scalar() or 0), 2)
    # Con material "en camino" lo reservado puede superar lo físico: lo libre
    # nunca baja de 0 y la reserva propia solo cuenta lo que de verdad está
    # cubierto (ver _repartir_lamina: solo los rollos completos bloquean), así
    # una cotización produce aunque otra esté esperando material.
    libre = round(max(fisico - reservado, 0), 2)
    if apartado_item_id is not None:
        # Producción de una cotización u orden: igual que en _repartir_lamina,
        # solo los rollos vendidos completos se quedan con su material. Las
        # demás cotizaciones de cortes no la frenan (lo que les falte se
        # pide de otra bodega), así que puede usar todo lo que no esté en un
        # rollo completo: lo suyo, metros de más y el sobrante para stock.
        items = _items_activos_en_orden(db, bodega_id=bodega_id, filtro=filtro)
        cobertura = _repartir_lamina(items, fisico)
        propias = {apartado_item_id, *otros_item_ids}
        en_rollos_completos = sum(cobertura.get(it.id, 0) for it in items if it.rollo_id is not None and it.id not in propias)
        reservado = round(en_rollos_completos, 2)
        libre = round(max(fisico - reservado, 0), 2)
        metros_reserva_propia = 0.0
    neto = round(metros_salen - metros_reserva_propia, 2)
    if neto > libre + 0.005:
        cotizaciones = _cotizaciones_que_reservan(db, bodega_id=bodega_id, filtro=filtro)
        de_empresa = f" de {EMPRESAS_CONOCIDAS.get(empresa, empresa)}" if empresa else ""
        raise HTTPException(
            status_code=400,
            detail=(
                f"No hay suficiente material libre{de_empresa} del código {codigo_interno}: hay {fisico} m en la bodega, "
                + (f"pero {reservado} m son de rollos vendidos completos. " if apartado_item_id is not None
                   else f"pero {reservado} m están apartados para cotizaciones{cotizaciones}. ")
                + f"Libres: {libre} m; esta operación necesita {neto} m. "
                + ("Revisa los metros de los rollos." if apartado_item_id is not None else
                   "Para usar material apartado, regístralo desde la producción de ese apartado o cancela el apartado.")
            ),
        )


def validar_reserva_producto(db: Session, *, producto: Producto, cantidad: float | Decimal) -> None:
    """Igual que `validar_reserva_rollos`, para un producto de stock: lo que
    sale no puede tocar las unidades apartadas (ítems POR_STOCK de apartados
    activos). `producto` debe venir ya bloqueado (FOR UPDATE)."""
    reservado = cantidad_reservada_producto(db, bodega_id=producto.bodega_id, producto_id=producto.id)
    if reservado <= 0:
        return
    stock = round(float(producto.stock), 2)
    libre = round(stock - reservado, 2)
    if float(cantidad) > libre + 0.005:
        cotizaciones = _cotizaciones_que_reservan(db, bodega_id=producto.bodega_id, filtro=ApartadoItem.producto_id == producto.id)
        raise HTTPException(
            status_code=400,
            detail=(
                f"No hay suficiente stock libre de {producto.codigo}: hay {stock}, pero {reservado} están apartados "
                f"para cotizaciones{cotizaciones}. Libres: {max(libre, 0)}; esta operación necesita {float(cantidad):g}."
            ),
        )


def metros_esperando_codigo(db: Session, *, codigo_interno: str, empresa: str = "") -> float:
    """Lo que las bodegas ya apartaron de este código sin tenerlo en su
    bodega (sus faltantes): eso ya está comprometido de la bolsa "en camino /
    por repartir" de la empresa, sea cual sea la bodega que lo apartó."""
    reservado = dict(
        db.query(Apartado.bodega_id, func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos))
        .join(ApartadoItem, ApartadoItem.apartado_id == Apartado.id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.codigo_interno == codigo_interno,
                *((de_la_empresa(empresa),) if empresa else ()))
        .group_by(Apartado.bodega_id)
        .all()
    )
    if not reservado:
        return 0.0
    fisico = dict(
        db.query(Rollo.bodega_id, func.sum(Rollo.metros_disponibles))
        .filter(Rollo.codigo_interno == codigo_interno, Rollo.bodega_id.in_(list(reservado)),
                *((Rollo.empresa == empresa,) if empresa else ()))
        .group_by(Rollo.bodega_id)
        .all()
    )
    return round(sum(max(float(r or 0) - float(fisico.get(b) or 0), 0) for b, r in reservado.items()), 2)


def disponibilidad_por_codigo(db: Session, *, bodega_id: int, codigo_interno: str, bloquear: bool = False, empresa: str = "") -> dict:
    """Agrega los rollos de un código de clasificación (color + calibre); con
    `bloquear=True` los bloquea (FOR UPDATE) para serializar apartados
    concurrentes sobre el mismo código. Con `empresa`, solo cuenta los rollos
    y las cotizaciones de esa empresa: el mismo código existe en Arquitejas y
    en Asia, y lo de una no se le puede prometer a la otra."""
    if bloquear:
        rollos = bloquear_rollos_codigo(db, bodega_id=bodega_id, codigo_interno=codigo_interno)
    else:
        rollos = db.query(Rollo).filter(Rollo.bodega_id == bodega_id, Rollo.codigo_interno == codigo_interno).all()
    if empresa:
        rollos = [r for r in rollos if r.empresa == empresa]

    # Lo que ya se va en un traslado no se puede apartar aquí (ver validar_reserva_rollos).
    en_traslado = rollos_en_traslado(db, [r.id for r in rollos])
    metros_disponibles_rollos = round(sum(r.metros_disponibles for r in rollos if r.id not in en_traslado), 2)
    metros_consumidos = round(sum(r.metros_consumidos for r in rollos), 2)
    reservados = metros_reservados_codigo(db, bodega_id=bodega_id, codigo_interno=codigo_interno, empresa=empresa)
    # Bolsa de la empresa (no de una bodega): lo que viene en camino más lo
    # que Admin Inventario recibió y no ha repartido, menos lo que las
    # bodegas ya están esperando de ahí.
    en_camino = metros_en_camino_codigo(db, codigo_interno=codigo_interno, empresa=empresa)
    por_repartir = metros_por_repartir_codigo(db, codigo_interno=codigo_interno, empresa=empresa)
    esperando = metros_esperando_codigo(db, codigo_interno=codigo_interno, empresa=empresa)
    bolsa_libre = round(max(en_camino + por_repartir - esperando, 0), 2)
    libre_en_bodega = round(metros_disponibles_rollos - reservados, 2)
    primero = rollos[0] if rollos else None

    return {
        "codigo_interno": codigo_interno,
        "familia": primero.familia if primero else "",
        "color_material": primero.color_material if primero else "",
        "calibre": primero.calibre if primero else 0,
        "cantidad_rollos": len(rollos),
        "metros_disponibles": libre_en_bodega,
        "metros_reservados": reservados,
        # Ver material_en_camino: checklist que no ha llegado y lo recibido
        # por Admin Inventario sin repartir; "esperando" es lo ya apartado de ahí.
        "metros_en_camino": en_camino,
        "metros_por_repartir": por_repartir,
        "metros_esperando": esperando,
        "metros_para_apartar": round(max(libre_en_bodega, 0) + bolsa_libre, 2),
        "metros_consumidos": metros_consumidos,
    }


def cantidad_reservada_producto(db: Session, *, bodega_id: int, producto_id: int, incluir_traslados: bool = True) -> float:
    """Análogo a `metros_reservados_codigo`, pero para un `Producto` de stock:
    suma `cantidad` de los ítems POR_STOCK de ese producto en apartados
    activos, más lo aceptado para un traslado que todavía no sale. Igual que
    rollo, nunca un contador aparte — siempre en vivo."""
    from app.services.transferencias import cantidad_en_traslado_producto

    total = (
        db.query(func.coalesce(func.sum(ApartadoItem.cantidad), 0))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(
            Apartado.bodega_id == bodega_id,
            Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
            ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
            ApartadoItem.producto_id == producto_id,
            ApartadoItem.stock_descontado.is_(False),
            ApartadoItem.hay_fisico.is_(False),  # no aparta: el sistema no lo tenía
        )
        .scalar()
    )
    producto = db.get(Producto, producto_id) if incluir_traslados else None
    en_traslado = cantidad_en_traslado_producto(db, producto) if producto is not None else 0
    return round(float(total or 0) + en_traslado, 2)


def disponibilidad_producto(db: Session, *, bodega_id: int, producto_id: int, bloquear: bool = False) -> dict:
    """Stock físico de un `Producto`, lo reservado por apartados activos, y lo
    disponible para apartar — mismo principio que `disponibilidad_por_codigo`,
    identificando por `Producto.id` en vez de un código agregado."""
    consulta = db.query(Producto).filter(Producto.id == producto_id, Producto.bodega_id == bodega_id)
    if bloquear:
        consulta = consulta.with_for_update()
    producto = consulta.first()
    if producto is None:
        raise HTTPException(status_code=404, detail=f"Producto {producto_id} no encontrado.")

    reservado = cantidad_reservada_producto(db, bodega_id=bodega_id, producto_id=producto_id)
    return {
        "producto_id": producto_id,
        "codigo": producto.codigo,
        "descripcion": producto.descripcion,
        "stock": float(producto.stock),
        "cantidad_reservada": reservado,
        "cantidad_disponible": round(float(producto.stock) - reservado, 2),
    }


def disponibles_productos_bodega(db: Session, productos: list[Producto], *, bodega_id: int) -> dict[int, float]:
    """`cantidad_disponible` de disponibilidad_producto para varios productos
    de una bodega con dos consultas (antes eran ~4 por producto): stock menos
    lo apartado en cotizaciones activas y lo aceptado para un traslado."""
    from app.models.solicitud import EstadoSolicitud, Solicitud

    if not productos:
        return {}
    reservado = dict(
        # Lo ya convertido (tiras -> caballetes) deja de estar apartado.
        db.query(ApartadoItem.producto_id,
                 func.sum(ApartadoItem.cantidad - func.coalesce(ApartadoItem.laminas_convertidas, 0)))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(
            Apartado.bodega_id == bodega_id,
            Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
            ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
            ApartadoItem.producto_id.in_([p.id for p in productos]),
            ApartadoItem.stock_descontado.is_(False),
            ApartadoItem.hay_fisico.is_(False),
        )
        .group_by(ApartadoItem.producto_id).all()
    )
    en_traslado = {
        (c, e): float(t or 0) for c, e, t in
        db.query(Solicitud.producto_codigo, Solicitud.empresa, func.sum(Solicitud.cantidad))
        .filter(Solicitud.bodega_propietaria_id == bodega_id, Solicitud.rollo_id.is_(None),
                Solicitud.producto_codigo.in_({p.codigo for p in productos}), Solicitud.estado == EstadoSolicitud.ACEPTADA)
        .group_by(Solicitud.producto_codigo, Solicitud.empresa)
    }
    resultado = {}
    for p in productos:
        traslado = round(en_traslado.get((p.codigo, p.empresa or ""), 0.0), 2) if p.bodega_id == bodega_id else 0.0
        apartado_total = round(float(reservado.get(p.id) or 0) + traslado, 2)
        resultado[p.id] = round(float(p.stock) - apartado_total, 2)
    return resultado


def bodega_de_consulta(db: Session, usuario: Usuario, bodega_id: int | None, *, otra_bodega: bool = False) -> int:
    """Bodega sobre la que se consulta o se aparta material. El vendedor crea
    las cotizaciones de todas las bodegas y Admin Inventario las revisa, así
    que eligen cuál (bodega_id); los demás roles trabajan sobre la suya,
    aunque manden otra. `otra_bodega`: la encargada de una bodega sí puede
    elegir otra para un traslado a San Gil (y consultar qué hay allá)."""
    if usuario.rol not in (RolUsuario.ADMIN_INVENTARIO, RolUsuario.VENDEDOR):
        if usuario.rol == RolUsuario.ADMINISTRATIVO and otra_bodega and bodega_id and db.get(Bodega, bodega_id) is not None:
            return bodega_id
        return usuario.bodega_id
    if bodega_id is None or db.get(Bodega, bodega_id) is None:
        raise HTTPException(status_code=400, detail="Elige la bodega de donde sale el material.")
    return bodega_id


def apartado_de_mi_bodega(db: Session, apartado_id: int, usuario: Usuario, *, traslado_propio: bool = False) -> Apartado:
    """Admin Inventario puede abrir apartados de cualquier bodega (es quien
    los anula); el vendedor, solo las cotizaciones que él creó; los demás
    roles, solo los de su bodega. `traslado_propio` (solo al editar): la
    encargada de una bodega también abre las partes de OTRA bodega de un
    traslado que creó ella."""
    apartado = db.get(Apartado, apartado_id)
    if (traslado_propio and apartado is not None and usuario.rol == RolUsuario.ADMINISTRATIVO
            and apartado.traslado_a and apartado.creado_por == usuario.correo):
        return apartado
    if apartado is not None and usuario.rol == RolUsuario.VENDEDOR:
        if apartado.creado_por != usuario.correo:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Apartado no encontrado.")
        return apartado
    if apartado is None or (usuario.rol != RolUsuario.ADMIN_INVENTARIO and apartado.bodega_id != usuario.bodega_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Apartado no encontrado.")
    return apartado


def _bodegas_por_id(db: Session) -> dict[int, Bodega]:
    return {b.id: b for b in db.query(Bodega).all()}


def _libre_que_cuenta(libre: float, bodega: Bodega | None, bodega_despacho: int) -> float:
    """Lo libre de una bodega que cuenta para la empresa: lo de una bodega
    lejana (San Gil, ver Bodega.lejana) solo sirve para despachar allá
    mismo; lo que le falta (negativo) sí resta, porque ya está prometido."""
    if bodega is not None and bodega.lejana and bodega.id != bodega_despacho:
        return min(libre, 0)
    return libre


def disponible_empresa_codigo(db: Session, *, codigo_interno: str, bodega_despacho: int, empresa: str = "") -> tuple[float, list[tuple[str, float]]]:
    """Metros de un código que se pueden prometer en TODA la empresa: por cada
    bodega lo físico menos lo apartado (una cotización que espera material
    deja su bodega en negativo, así que lo que ya está prometido de otra
    bodega se resta solo), más lo que viene en camino o está por repartir.
    Devuelve también dónde hay libre fuera de la bodega de despacho."""
    return disponible_empresa_codigos(db, [codigo_interno], bodega_despacho=bodega_despacho, empresa=empresa)[codigo_interno]


def disponible_empresa_codigos(
    db: Session, codigos, *, bodega_despacho: int, empresa: str = "",
) -> dict[str, tuple[float, list[tuple[str, float]]]]:
    """disponible_empresa_codigo de varios códigos con cinco consultas en total
    (antes eran cinco por código: una cotización de 10 líneas hacía ~170)."""
    from app.models.material_en_camino import Cargamento, CargamentoRollo
    from app.services.material_en_camino import EN_CAMINO

    codigos = list(dict.fromkeys(c for c in codigos if c))
    if not codigos:
        return {}
    # Con `empresa`, solo sus rollos y sus cotizaciones (ver disponibilidad_por_codigo).
    fisico: dict[str, dict[int, float]] = {}
    for codigo, bodega_id, total in (
        db.query(Rollo.codigo_interno, Rollo.bodega_id, func.sum(Rollo.metros_disponibles))
        .filter(Rollo.codigo_interno.in_(codigos), Rollo.bodega_id.isnot(None),
                *((Rollo.empresa == empresa,) if empresa else ()))
        .group_by(Rollo.codigo_interno, Rollo.bodega_id)
    ):
        fisico.setdefault(codigo, {})[bodega_id] = total
    reservado: dict[str, dict[int, float]] = {}
    for codigo, bodega_id, total in (
        db.query(ApartadoItem.codigo_interno, Apartado.bodega_id, func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.codigo_interno.in_(codigos),
                *((de_la_empresa(empresa),) if empresa else ()))
        .group_by(ApartadoItem.codigo_interno, Apartado.bodega_id)
    ):
        reservado.setdefault(codigo, {})[bodega_id] = total
    en_camino = dict(
        db.query(CargamentoRollo.codigo_interno, func.sum(CargamentoRollo.metros))
        .join(Cargamento, Cargamento.id == CargamentoRollo.cargamento_id)
        .filter(Cargamento.estado == EN_CAMINO, CargamentoRollo.llego.is_(False), CargamentoRollo.codigo_interno.in_(codigos),
                *((CargamentoRollo.empresa == empresa,) if empresa else ()))
        .group_by(CargamentoRollo.codigo_interno).all()
    )
    por_repartir = dict(
        db.query(Rollo.codigo_interno, func.sum(Rollo.metros_disponibles))
        .filter(Rollo.bodega_id.is_(None), Rollo.codigo_interno.in_(codigos), *((Rollo.empresa == empresa,) if empresa else ()))
        .group_by(Rollo.codigo_interno).all()
    )
    bodegas = _bodegas_por_id(db)
    resultado = {}
    for codigo in codigos:
        fis, res = fisico.get(codigo, {}), reservado.get(codigo, {})
        total, donde = 0.0, []
        for bodega_id in set(fis) | set(res):
            libre = float(fis.get(bodega_id) or 0) - float(res.get(bodega_id) or 0)
            total += _libre_que_cuenta(libre, bodegas.get(bodega_id), bodega_despacho)
            bodega = bodegas.get(bodega_id)
            if bodega_id != bodega_despacho and libre > 0.005 and bodega is not None and not bodega.lejana:
                donde.append((bodega.nombre, round(libre, 2)))
        total += round(float(en_camino.get(codigo) or 0), 2) + round(float(por_repartir.get(codigo) or 0), 2)
        resultado[codigo] = (round(total, 2), sorted(donde, key=lambda d: -d[1]))
    return resultado


def disponible_empresa_producto(db: Session, *, producto: Producto, bodega_despacho: int) -> tuple[float, list[tuple[str, float]]]:
    """Lo mismo para un producto de stock (mismo código y empresa en todas las
    bodegas). Lo apartado para un traslado no se resta aquí: ese material ya
    está prometido a la cotización que lo espera (que deja su bodega en
    negativo); lo que va en camino (despachado, sin recibir) sí se suma."""
    return disponible_empresa_productos(db, [producto], bodega_despacho=bodega_despacho)[producto.id]


def disponible_empresa_productos(db: Session, productos: list[Producto], *, bodega_despacho: int) -> dict[int, tuple[float, list[tuple[str, float]]]]:
    """disponible_empresa_producto de varios productos con cuatro consultas en
    total (la búsqueda de productos al crear un apartado hacía ~90)."""
    from app.models.solicitud import EstadoSolicitud, Solicitud

    if not productos:
        return {}
    codigos = {p.codigo for p in productos}
    bodegas = _bodegas_por_id(db)
    mismos = db.query(Producto).filter(Producto.codigo.in_(codigos)).all()
    reservado = dict(
        db.query(ApartadoItem.producto_id, func.sum(ApartadoItem.cantidad))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(
            Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
            ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
            ApartadoItem.producto_id.in_([p.id for p in mismos]),
            ApartadoItem.stock_descontado.is_(False),
            ApartadoItem.hay_fisico.is_(False),
            # Lo de cada producto, en la bodega de ese producto (igual que cantidad_reservada_producto).
            func.coalesce(Apartado.bodega_id, 0) == func.coalesce(Producto.bodega_id, 0),
        )
        .join(Producto, Producto.id == ApartadoItem.producto_id)
        .group_by(ApartadoItem.producto_id).all()
    ) if mismos else {}
    en_camino = {
        (c, e): float(t or 0) for c, e, t in
        db.query(Solicitud.producto_codigo, Solicitud.empresa, func.sum(Solicitud.cantidad))
        .filter(Solicitud.rollo_id.is_(None), Solicitud.producto_codigo.in_(codigos), Solicitud.estado == EstadoSolicitud.DESPACHADA)
        .group_by(Solicitud.producto_codigo, Solicitud.empresa)
    }
    resultado = {}
    for producto in productos:
        total, donde = 0.0, []
        for p in mismos:
            if p.codigo != producto.codigo or p.empresa != (producto.empresa or ""):
                continue
            libre = float(p.stock) - round(float(reservado.get(p.id) or 0), 2)
            total += _libre_que_cuenta(libre, bodegas.get(p.bodega_id), bodega_despacho)
            bodega = bodegas.get(p.bodega_id)
            if p.bodega_id != bodega_despacho and libre > 0.005 and (bodega is None or not bodega.lejana):
                donde.append((bodega.nombre if bodega else "Admin Inventario", round(libre, 2)))
        total += en_camino.get((producto.codigo, producto.empresa or ""), 0.0)
        resultado[producto.id] = (round(total, 2), sorted(donde, key=lambda d: -d[1]))
    return resultado


def _metros(valor: float) -> str:
    """1078.6 -> "1.078,6 m" (como se escribe aquí)."""
    texto = f"{valor:,.2f}".rstrip("0").rstrip(".")
    return texto.replace(",", "_").replace(".", ",").replace("_", ".") + " m"


def _de_la_otra_empresa_producto(db: Session, producto: Producto, bodega_id: int) -> str:
    """Lo libre del mismo código de la OTRA empresa en la misma bodega: el
    material está, pero es de la otra (se pasa con una venta entre empresas)."""
    if producto.empresa not in EMPRESAS_CONOCIDAS:
        return ""
    textos = []
    for otro in db.query(Producto).filter(Producto.bodega_id == bodega_id, Producto.codigo == producto.codigo,
                                          Producto.empresa.in_([e for e in EMPRESAS_CONOCIDAS if e != producto.empresa])):
        libre = round(float(otro.stock or 0) - cantidad_reservada_producto(db, bodega_id=bodega_id, producto_id=otro.id), 2)
        if libre > 0.005:
            textos.append(f"{libre:g} de {EMPRESAS_CONOCIDAS[otro.empresa]}")
    return f" · aquí hay {', '.join(textos)}" if textos else ""


def _texto_donde(donde: list[tuple[str, float]], unidad: str = "") -> str:
    return ", ".join(f"{nombre} {cantidad:g}{unidad}" for nombre, cantidad in donde)


def exigir_producto_de_la_empresa(db: Session, producto_id: int | None, empresa: str) -> None:
    """El producto de una línea de stock es de la empresa de la que sale el
    material de esa línea (la de la cotización, o la otra si se marcó así):
    el mismo código existe en las dos empresas."""
    producto = db.get(Producto, producto_id) if producto_id is not None else None
    if empresa == AMBAS_EMPRESAS:
        return
    if producto is not None and producto.empresa and empresa and producto.empresa != empresa:
        del_producto, de_la_linea = (EMPRESAS_CONOCIDAS.get(e, e) for e in (producto.empresa, empresa))
        raise HTTPException(
            status_code=400,
            detail=f"El producto {producto.codigo} que escogiste es de {del_producto} y esa línea es con material de "
            f"{de_la_linea}: escoge el de {de_la_linea}, o cambia la línea a material de {del_producto}.",
        )


def exigir_rollo_de_la_empresa_de_linea(item: ApartadoItem, rollo: Rollo) -> None:
    """Una línea con material de Asia solo se produce (o sale) con rollos de
    Asia, y una de Arquitejas con los de Arquitejas: el préstamo lo decide
    Admin Inventario al marcar la línea en la cotización, no Planta."""
    empresa = item.empresa_de_linea
    if empresa == AMBAS_EMPRESAS:
        return  # "Material de las dos empresas": sirve cualquier rollo (el de la otra queda como préstamo)
    if empresa and rollo.empresa and rollo.empresa != empresa:
        del_rollo, de_la_linea = (EMPRESAS_CONOCIDAS.get(e, e) for e in (rollo.empresa, empresa))
        raise HTTPException(
            status_code=400,
            detail=f"El rollo {rollo.identificador_rollo} es de {del_rollo} y la línea "
            f"\"{(item.descripcion or item.codigo_interno or '')[:60]}\" es con material de {de_la_linea}: usa un rollo de "
            f"{de_la_linea}. Si de verdad sale de {del_rollo}, Admin Inventario tiene que cambiar esa línea a "
            f"\"Material de {del_rollo}\" en la cotización.",
        )


def producto_en_bodega(db: Session, producto_id: int | None, bodega_id: int) -> int | None:
    """Una línea de stock puede pedir un producto que hoy solo está en otra
    bodega (se trae con un traslado): la cotización usa la fila de ESE
    producto en la bodega de despacho, y si no existe la crea en 0."""
    if producto_id is None:
        return None
    producto = db.get(Producto, producto_id)
    if producto is None or producto.bodega_id == bodega_id:
        return producto_id
    propio = (
        db.query(Producto)
        .filter(Producto.bodega_id == bodega_id, Producto.codigo == producto.codigo, Producto.empresa == (producto.empresa or ""))
        .first()
    )
    if propio is None:
        propio = nuevo_producto_en_bodega(producto, bodega_id=bodega_id, cantidad=0)
        db.add(propio)
        db.flush()
    return propio.id


def disponible_las_dos_empresas_producto(db: Session, *, producto: Producto, bodega_despacho: int) -> float:
    """Lo que se puede prometer de un producto sumando Arquitejas y Asia (el
    mismo código existe en las dos): una fila de cada empresa que lo tenga."""
    return disponible_las_dos_empresas_productos(db, [producto], bodega_despacho=bodega_despacho)[producto.id]


def disponible_las_dos_empresas_productos(db: Session, productos: list[Producto], *, bodega_despacho: int) -> dict[int, float]:
    """Lo mismo para varios productos, con pocas consultas en total."""
    codigos = {p.codigo for p in productos}
    representantes: dict[tuple[str, str], Producto] = {}
    if codigos:
        for otro in db.query(Producto).filter(Producto.codigo.in_(codigos)).order_by(Producto.id):
            representantes.setdefault((otro.codigo, otro.empresa or ""), otro)
    disponibles = disponible_empresa_productos(db, list(representantes.values()), bodega_despacho=bodega_despacho)
    por_codigo: dict[str, float] = {}
    for (codigo, _), otro in representantes.items():
        por_codigo[codigo] = por_codigo.get(codigo, 0.0) + disponibles[otro.id][0]
    return {p.id: round(por_codigo.get(p.codigo, 0.0), 2) for p in productos}


def _validar_que_quepa(
    db: Session, *, bodega_id: int, solicitado_por_codigo: dict[str, float],
    solicitado_por_producto: dict[int, float], material_en_camino: bool, empresa: str = "",
    compradora: str = "",
) -> None:
    """Lo que se va a apartar (o lo que se aumenta al editar) tiene que caber
    en lo libre sumando Arquitejas y Asia: todas las bodegas (desde donde se
    trae con un traslado; lo de San Gil no cuenta) y lo que viene en camino o
    está por repartir. Nunca se promete más de lo que hay entre las dos. Si
    la empresa del material o la bodega de despacho no alcanzan, la
    cotización queda "esperando material" (la pantalla avisa dónde hay y de
    qué empresa). Misma regla al crear y al editar. `material_en_camino` y
    `empresa` se dejan por compatibilidad."""
    # Bloquea los rollos de cada código en la bodega (serializa apartados
    # simultáneos) y después mira lo libre de todos los códigos a la vez.
    # Siempre se mira el total, aunque la bodega lo tenga: su material puede
    # estar prometido a una cotización de otra bodega que lo está esperando.
    for codigo_interno in solicitado_por_codigo:
        bloquear_rollos_codigo(db, bodega_id=bodega_id, codigo_interno=codigo_interno)
    if compradora:
        # Venta a la otra empresa (cliente Asia o Arquitejas): el material no
        # sale del grupo, solo cambia de dueña. Lo que la compradora tiene
        # apartado no cuenta (lo está comprando): basta con que la que vende
        # lo tenga.
        _validar_que_la_vendedora_lo_tenga(db, empresa, solicitado_por_codigo, solicitado_por_producto, bodega_id)
        return
    libres_codigo = disponible_empresa_codigos(db, solicitado_por_codigo, bodega_despacho=bodega_id)
    for codigo_interno, metros_solicitados in solicitado_por_codigo.items():
        libre, _ = libres_codigo[codigo_interno]
        if metros_solicitados > libre + 0.005:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"No hay suficiente '{codigo_interno}': pediste {metros_solicitados:g} m y solo hay "
                    f"{max(round(libre, 2), 0) + 0:g} m sin prometer sumando Arquitejas y Asia (todas las bodegas y lo que "
                    f"viene en camino). Faltan {round(metros_solicitados - max(libre, 0), 2) + 0:g} m."
                ),
            )

    # Los productos pedidos, bloqueados en una sola consulta.
    bloqueados = {p.id: p for p in (
        db.query(Producto).filter(Producto.id.in_(list(solicitado_por_producto)), Producto.bodega_id == bodega_id)
        .order_by(Producto.id).with_for_update().all()
    )} if solicitado_por_producto else {}
    faltante = next((i for i in solicitado_por_producto if i not in bloqueados), None)
    if faltante is not None:
        raise HTTPException(status_code=404, detail=f"Producto {faltante} no encontrado.")
    libres_producto = disponible_las_dos_empresas_productos(db, list(bloqueados.values()), bodega_despacho=bodega_id)
    for producto_id, cantidad_solicitada in solicitado_por_producto.items():
        resumen = {"codigo": bloqueados[producto_id].codigo}
        libre = libres_producto[producto_id]
        if cantidad_solicitada > libre + 0.005:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"No hay suficiente '{resumen['codigo']}': pediste {cantidad_solicitada:g} y solo hay "
                    f"{max(round(libre, 2), 0) + 0:g} sin prometer sumando Arquitejas y Asia (todas las bodegas). "
                    f"Faltan {round(cantidad_solicitada - max(libre, 0), 2) + 0:g}."
                ),
            )


def _validar_que_la_vendedora_lo_tenga(db: Session, empresa: str, solicitado_por_codigo: dict[str, float],
                                       solicitado_por_producto: dict[int, float], bodega_id: int) -> None:
    """Venta entre las dos empresas: lo que se vende tiene que estar en los
    rollos y el stock de la empresa que vende (todas sus bodegas)."""
    nombre = EMPRESAS_CONOCIDAS.get(empresa, empresa)
    for codigo_interno, metros in solicitado_por_codigo.items():
        tiene = float(db.query(func.coalesce(func.sum(Rollo.metros_disponibles), 0)).filter(
            Rollo.codigo_interno == codigo_interno, Rollo.empresa == empresa, Rollo.maquila_apartado_id.is_(None),
            Rollo.metros_disponibles > 0).scalar() or 0)
        if metros > tiene + 0.005:
            raise HTTPException(status_code=400, detail=(
                f"No hay suficiente '{codigo_interno}' de {nombre} para venderle a la otra empresa: pediste {metros:g} m "
                f"y {nombre} tiene {round(tiene, 2) + 0:g} m en todas sus bodegas."))
    for producto_id, cantidad in solicitado_por_producto.items():
        producto = db.get(Producto, producto_id)
        if producto is None:
            raise HTTPException(status_code=404, detail=f"Producto {producto_id} no encontrado.")
        # Producto.stock es Numeric: la suma llega como Decimal y no se suma con float.
        tiene = float(db.query(func.coalesce(func.sum(Producto.stock), 0)).filter(
            Producto.codigo == producto.codigo, Producto.empresa == empresa).scalar() or 0)
        if cantidad > tiene + 0.005:
            raise HTTPException(status_code=400, detail=(
                f"No hay suficiente '{producto.codigo}' de {nombre} para venderle a la otra empresa: pediste {cantidad:g} "
                f"y {nombre} tiene {round(tiene, 2) + 0:g} en todas sus bodegas."))


# "(0,33)", "(0.38)": el espesor que dice la descripción de la línea.
ESPESOR_EN_DESCRIPCION = re.compile(r"\(\s*0\s*[.,]\s*(\d{2})\s*\)")


def exigir_calibre_de_la_descripcion(codigo_interno: str | None, descripcion: str) -> None:
    """La descripción dice un espesor y el código otro (ej. "CAL 28 (0.33)"
    con LR30020,38): Planta junta y produce por código, así que se mezclaría
    lámina de 0,33 con la de 0,38. Se corrige antes de guardar."""
    final = re.search(r",(\d{2})$", (codigo_interno or "").strip())
    espesores = set(ESPESOR_EN_DESCRIPCION.findall(descripcion or ""))
    if final and espesores and final.group(1) not in espesores:
        dice = " / ".join(f"0,{e}" for e in sorted(espesores))
        raise HTTPException(
            status_code=400,
            detail=f"La línea '{(descripcion or '').strip()[:70]}' dice espesor {dice} en la descripción, pero el código es "
            f"{codigo_interno} (0,{final.group(1)}). Corrige el código o la descripción.",
        )


def crear_apartado(db: Session, datos: ApartadoCrear, usuario: Usuario) -> Apartado:
    if not datos.items:
        raise HTTPException(status_code=400, detail="El apartado debe tener al menos un producto solicitado.")
    bodega_id = bodega_de_consulta(db, usuario, datos.bodega_id, otra_bodega=bool(datos.traslado_a))

    ya_existe = (
        db.query(Apartado.id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.numero_cotizacion == datos.numero_cotizacion,
                Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA))
        .first()
    )
    if ya_existe:
        raise HTTPException(status_code=400, detail=f"Ya existe un apartado con la cotización {datos.numero_cotizacion} en esa bodega.")

    rollos_pedidos = [item.rollo_id for item in datos.items if item.rollo_id]
    if len(rollos_pedidos) != len(set(rollos_pedidos)):
        raise HTTPException(status_code=400, detail="El mismo rollo está dos veces en la cotización.")
    # Una cotización solo aparta lo que el sistema tiene. (Planta sí puede
    # sacar lo que está en la bodega aunque el sistema no lo tenga: ver
    # completar_con_stock.)
    if any(item.hay_fisico for item in datos.items):
        raise HTTPException(status_code=400, detail="Ya no se puede apartar un producto que el sistema no tiene (en 0 o en negativo): dale entrada al inventario primero o apártalo de otra bodega.")
    # Los productos de las líneas de stock en una sola consulta; la lista los
    # mantiene en la sesión para que las revisiones de cada línea no los
    # vuelvan a pedir uno por uno.
    _exigir_bodegas_de_conversion(db, datos.items)
    ids_producto = {item.producto_id for item in datos.items if item.producto_id}
    productos_de_lineas = db.query(Producto).filter(Producto.id.in_(ids_producto)).all() if ids_producto else []  # noqa: F841
    for item in datos.items:
        if item.rollo_id:
            preparar_rollo_completo(db, item, bodega_id)
        elif item.modalidad == ModalidadApartado.POR_ROLLO:
            exigir_calibre_de_la_descripcion(item.codigo_interno, item.descripcion)
        if item.modalidad == ModalidadApartado.POR_STOCK:
            exigir_producto_de_la_empresa(db, item.producto_id, item.empresa or datos.empresa)
            item.producto_id = producto_en_bodega(db, item.producto_id, bodega_id)

    solicitado_por_codigo: dict[str, float] = {}
    solicitado_por_producto: dict[int, float] = {}
    for item in datos.items:
        if item.modalidad == ModalidadApartado.POR_STOCK:
            if item.hay_fisico:
                continue  # el sistema no lo tiene: se confirmó que está en la bodega
            solicitado_por_producto[item.producto_id] = solicitado_por_producto.get(item.producto_id, 0) + item.cantidad
        else:
            metros = metros_de_linea(item.cantidad, item.medida, item.tipo_producto, item.descripcion)
            solicitado_por_codigo[item.codigo_interno] = solicitado_por_codigo.get(item.codigo_interno, 0) + metros
    # Un rollo completo es material que ya está en la bodega: no puede ser "en camino".
    # Con material del cliente no se aparta nada nuestro: lo trae él.
    if not datos.maquila:
        _validar_que_quepa(db, bodega_id=bodega_id, solicitado_por_codigo=solicitado_por_codigo, empresa=datos.empresa,
                           solicitado_por_producto=solicitado_por_producto,
                           material_en_camino=datos.material_en_camino and not rollos_pedidos,
                           compradora=compradora_por_cliente(datos.cliente, datos.empresa, datos.orden_interna))

    ahora = datetime.now(timezone.utc)
    apartado = Apartado(
        bodega_id=bodega_id,
        numero_cotizacion=datos.numero_cotizacion,
        empresa=datos.empresa,
        cliente=(f"Traslado a {datos.traslado_a}" if datos.traslado_a
                 else datos.cliente or ("Orden interna (stock)" if datos.orden_interna else "")),
        orden_interna=datos.orden_interna,
        traslado_a=datos.traslado_a,
        maquila=datos.maquila,
        # Solo un traslado lleva aquí el número de Siigo sin estar subido por el programa (siigo_id vacío).
        siigo_numero=_numero_siigo_del_traslado(db, datos),
        creado_por=usuario.correo,
        fecha_creacion=ahora,
        estado=EstadoApartado.APARTADO,
        observaciones=datos.observaciones,
        **datos_siigo_cotizacion(datos),
        # Aunque solo tenga rollos completos va a Planta: allá alistan y mueven
        # el rollo, lo marcan terminado y entonces queda por dar salida.
    )
    db.add(apartado)
    db.flush()
    if apartado.maquila:
        # Ya con su id: las líneas quedan con "MAQ<id>-<código>" (ver services/maquila.py).
        from app.services.maquila import poner_codigos
        poner_codigos(apartado, datos.items)

    for item in datos.items:
        if item.modalidad == ModalidadApartado.POR_STOCK:
            _validar_segunda(db, item)
            db.add(ApartadoItem(
                apartado_id=apartado.id, orden=item.orden, modalidad=ModalidadApartado.POR_STOCK,
                producto_id=item.producto_id, descripcion=item.descripcion, cantidad=item.cantidad,
                medida=item.medida,  # opcional: cortar cada unidad a esta medida (m)
                empresa_material=_empresa_material_linea(db, item, datos.empresa), hay_fisico=item.hay_fisico,
                de_segunda=item.de_segunda,
                convertir_en=_conversion_de_tiras(db, item, datos.orden_interna),
                **datos_siigo_linea(item),
            ))
        else:
            db.add(ApartadoItem(
                apartado_id=apartado.id, orden=item.orden, modalidad=ModalidadApartado.POR_ROLLO,
                codigo_interno=item.codigo_interno, descripcion=item.descripcion,
                cantidad=item.cantidad, medida=item.medida, metros_requeridos=metros_de_linea(item.cantidad, item.medida, item.tipo_producto, item.descripcion),
                tipo_producto=item.tipo_producto,
                rollo_id=item.rollo_id,
                empresa_material=_empresa_material_linea(db, item, datos.empresa),
                convertir_en=item.convertir_en, bodega_conversion_id=item.bodega_conversion_id,
                **datos_siigo_linea(item),
            ))

    return apartado


def _numero_siigo_del_traslado(db: Session, datos: ApartadoCrear) -> str:
    if not datos.traslado_a:
        return ""
    # Las partes de ESTE traslado (una por bodega, mismo TR) comparten el número de Siigo.
    return numero_siigo_de_traslado(db, datos.siigo_numero_traslado, excepto_numero=datos.numero_cotizacion)


def numero_siigo_de_traslado(db: Session, texto: str, excepto_numero: str = "") -> str:
    """La cotización de Siigo de un traslado: "4140" queda "C-1-4140". Una
    misma cotización no puede ir en dos traslados."""
    numero = re.sub(r"\s+", "", texto or "").upper()
    if not numero:
        return ""
    if numero.isdigit():
        numero = f"C-1-{numero}"
    repetido = (
        db.query(Apartado)
        .filter(Apartado.traslado_a != "", Apartado.siigo_numero == numero, Apartado.estado != EstadoApartado.CANCELADO,
                Apartado.numero_cotizacion != excepto_numero)
        .first()
    )
    if repetido is not None:
        raise HTTPException(status_code=400, detail=f"La cotización {numero} de Siigo ya está en el traslado {repetido.numero_cotizacion}.")
    return numero


def datos_siigo_cotizacion(datos: ApartadoCrear) -> dict:
    """Lo de Siigo que trae el formulario para la cotización (ver siigo_cotizacion)."""
    return {"cliente_identificacion": (datos.cliente_identificacion or "").strip(), "siigo_iva": datos.siigo_iva,
            "siigo_retefuente": datos.siigo_retefuente, "siigo_vendedor": datos.siigo_vendedor,
            "siigo_centro_costo": datos.siigo_centro_costo, "tipo_cliente": datos.tipo_cliente}


def datos_siigo_linea(linea) -> dict:
    return {"precio": linea.precio, "siigo_cantidad": linea.siigo_cantidad,
            "siigo_producto": (linea.siigo_producto or "").strip(), "siigo_incluido": bool(linea.siigo_incluido)}


def exigir_numero_libre_en_la_empresa(db: Session, numero: str, empresa: str, excepto: list[int] | None = None) -> None:
    """Un número de cotización no se repite dentro de la misma empresa (en
    ninguna bodega): la 3002 de Asia es una sola. La 3002 de Arquitejas es
    otra cotización y sí se puede. Una anulada no cuenta. `excepto`: las
    partes de la misma cotización (al editarla)."""
    numero = (numero or "").strip()
    consulta = db.query(Apartado).filter(
        func.upper(Apartado.numero_cotizacion) == numero.upper(), Apartado.empresa == empresa,
        Apartado.estado != EstadoApartado.CANCELADO,
    )
    if excepto:
        consulta = consulta.filter(Apartado.id.notin_(excepto))
    otra = consulta.order_by(Apartado.id).first()
    if otra is not None:
        raise HTTPException(
            status_code=400,
            detail=f"La cotización {numero} de {EMPRESAS_CONOCIDAS.get(empresa, empresa)} ya existe (en {otra.bodega_nombre}). "
            "Usa otro número o edita esa cotización.",
        )


def _exigir_bodegas_de_conversion(db: Session, lineas) -> None:
    for linea in lineas:
        if linea.bodega_conversion_id and db.get(Bodega, linea.bodega_conversion_id) is None:
            raise HTTPException(status_code=400, detail="La bodega que convierte la lámina lisa no existe.")


def _empresa_material_linea(db: Session, linea, empresa_cotizacion: str) -> str:
    """La empresa del material que se guarda en la línea: la del producto (una
    línea de stock), la del rollo (rollo completo) o la que se marcó."""
    if linea.modalidad == ModalidadApartado.POR_STOCK and linea.producto_id:
        producto = db.get(Producto, linea.producto_id)
        empresa = (producto.empresa if producto is not None else "") or linea.empresa
    elif linea.rollo_id:
        rollo = db.get(Rollo, linea.rollo_id)
        empresa = (rollo.empresa if rollo is not None else "") or linea.empresa
    else:
        empresa = linea.empresa
    return empresa_material_de(empresa, empresa_cotizacion)


def _tiene_salida(item: ApartadoItem) -> bool:
    return (item.metros_consumidos or 0) > 0.005 or bool(item.producciones) or bool(item.stock_descontado)


def editar_apartado(db: Session, apartado_id: int, datos: ApartadoEditar, usuario: Usuario,
                    *, traslado_propio: bool = False) -> Apartado:
    """Admin Inventario corrige una cotización activa. Lo que ya tuvo salida
    (metros consumidos, producción registrada o stock descontado) no se puede
    quitar ni bajar de lo que ya salió; la bodega solo cambia si no ha salido
    nada. Lo que se AUMENTA se valida igual que al crear (_validar_que_quepa)."""
    apartado_de_mi_bodega(db, apartado_id, usuario, traslado_propio=traslado_propio)
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().one()
    if apartado.estado not in ESTADOS_RESERVA_ACTIVA:
        raise HTTPException(status_code=400, detail="Solo se pueden editar cotizaciones activas (no terminadas, entregadas ni anuladas).")
    if not datos.items:
        raise HTTPException(status_code=400, detail="El apartado debe tener al menos un producto solicitado.")
    if apartado.maquila:
        # Con material del cliente: solo tejas, caballetes o flanches por
        # fabricar, con el código "MAQ<id>-" (la pantalla lo manda sin él).
        from app.services.maquila import poner_codigos
        if any(l.modalidad != ModalidadApartado.POR_ROLLO or l.rollo_id for l in datos.items):
            raise HTTPException(status_code=400, detail="Con material del cliente solo van líneas de teja, caballete, flanche o lámina lisa por fabricar.")
        for linea in datos.items:
            linea.empresa = ""
            if linea.tipo_producto == LAMINA_LISA:  # va lisa, no se convierte
                linea.convertir_en, linea.bodega_conversion_id = "", None
        poner_codigos(apartado, datos.items)
    elif datos.maquila:
        raise HTTPException(status_code=400, detail="Una cotización ya creada no se puede pasar a fabricación con material del cliente: crea una nueva.")
    # Un traslado puede salir de otra bodega (también si lo edita la encargada que lo creó).
    bodega_id = bodega_de_consulta(db, usuario, datos.bodega_id, otra_bodega=bool(apartado.traslado_a))
    actuales = {item.id: item for item in apartado.items}
    for linea in datos.items:
        if linea.modalidad == ModalidadApartado.POR_STOCK:
            # Solo lo nuevo o cambiado: las cotizaciones cargadas del Excel pueden traer productos mezclados.
            antes = actuales.get(linea.id) if linea.id else None
            if antes is None or antes.producto_id != linea.producto_id:
                exigir_producto_de_la_empresa(db, linea.producto_id, linea.empresa or datos.empresa)
            # Lo que llegó de otra bodega (producida_en) sigue siendo el producto
            # de allá, que es de donde salió: no se cambia por el de esta bodega.
            # Antes sí, y cualquier edición (hasta el precio) decía "ya se
            # produjo en ...: no se puede cambiar".
            if antes is not None and antes.producida_en_id and antes.producto_id == linea.producto_id:
                continue
            linea.producto_id = producto_en_bodega(db, linea.producto_id, bodega_id)
    con_salida = [item for item in apartado.items if _tiene_salida(item)]
    if bodega_id != apartado.bodega_id and con_salida:
        raise HTTPException(status_code=400, detail="No se puede cambiar la bodega: esta cotización ya tiene salidas registradas.")

    repetida = (
        db.query(Apartado.id)
        .filter(Apartado.bodega_id == bodega_id, Apartado.numero_cotizacion == datos.numero_cotizacion,
                Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), Apartado.id != apartado.id)
        .first()
    )
    if repetida:
        raise HTTPException(status_code=400, detail=f"Ya existe un apartado con la cotización {datos.numero_cotizacion} en esa bodega.")

    ids_nuevos = {item.id for item in datos.items if item.id}
    # Solo las líneas que ya eran "sí está en la bodega" (de antes) lo conservan.
    if any(linea.hay_fisico and not (linea.id and actuales.get(linea.id) is not None and actuales[linea.id].hay_fisico)
           for linea in datos.items):
        raise HTTPException(status_code=400, detail="Ya no se puede apartar un producto que el sistema no tiene (en 0 o en negativo): dale entrada al inventario primero o apártalo de otra bodega.")
    if any(i not in actuales for i in ids_nuevos):
        raise HTTPException(status_code=400, detail="Alguna línea no pertenece a esta cotización. Recarga e intenta de nuevo.")
    for linea in datos.items:
        # Solo lo nuevo o cambiado: lo que ya estaba guardado no bloquea otras correcciones.
        if linea.modalidad == ModalidadApartado.POR_ROLLO and not linea.rollo_id:
            antes = actuales.get(linea.id) if linea.id else None
            if antes is None or antes.codigo_interno != linea.codigo_interno or antes.descripcion != linea.descripcion:
                exigir_calibre_de_la_descripcion(linea.codigo_interno, linea.descripcion)
    for item in con_salida:
        if item.id not in ids_nuevos:
            raise HTTPException(status_code=400, detail=f"No puedes quitar la línea '{item.descripcion or item.codigo_interno}': ya tiene salida registrada.")
    for linea in datos.items:
        item = actuales.get(linea.id) if linea.id else None
        if item is not None and item.producida_en_id and (
                abs(linea.cantidad - item.cantidad) > 0.005 or (linea.medida or 0) != (item.medida or 0)
                or (item.modalidad == ModalidadApartado.POR_ROLLO and linea.codigo_interno != item.codigo_interno)
                or (item.modalidad == ModalidadApartado.POR_STOCK and linea.producto_id != item.producto_id)):
            if item.modalidad == ModalidadApartado.POR_STOCK:
                raise HTTPException(status_code=400, detail=(
                    f"La línea '{item.descripcion}' ya salió del stock de {item.producida_en_nombre} para esta cotización: "
                    "no se puede cambiar el producto ni la cantidad (el precio sí)."))
            raise HTTPException(status_code=400, detail=f"La línea '{item.descripcion or item.codigo_interno}' ya se produjo en {item.producida_en_nombre}: no se puede cambiar la cantidad, la medida ni el código (el precio sí).")
    rollos_pedidos = [linea.rollo_id for linea in datos.items if linea.rollo_id]
    if len(rollos_pedidos) != len(set(rollos_pedidos)):
        raise HTTPException(status_code=400, detail="El mismo rollo está dos veces en la cotización.")
    _exigir_bodegas_de_conversion(db, datos.items)
    for linea in datos.items:
        if linea.id and (actuales[linea.id].laminas_convertidas or 0) > 0 and (
                linea.convertir_en != actuales[linea.id].convertir_en or linea.cantidad + 0.005 < actuales[linea.id].laminas_convertidas):
            raise HTTPException(status_code=400, detail="Esa lámina lisa ya se empezó a convertir: no se puede cambiar en qué se convierte ni bajar de lo ya convertido.")
    for linea in datos.items:
        if linea.id and (linea.rollo_id or None) != (actuales[linea.id].rollo_id or None):
            raise HTTPException(status_code=400, detail="No se puede cambiar el rollo de una línea de rollo completo: quítala y agrega otra.")
        if linea.id and linea.rollo_id:
            # La línea de rollo completo no se edita: queda como estaba.
            item = actuales[linea.id]
            linea.modalidad, linea.codigo_interno = item.modalidad, item.codigo_interno
            linea.cantidad, linea.medida = item.cantidad, item.medida
        elif linea.rollo_id:
            preparar_rollo_completo(db, linea, bodega_id)
    for linea in datos.items:
        if not linea.id:
            continue
        item = actuales[linea.id]
        if linea.modalidad != item.modalidad:
            raise HTTPException(status_code=400, detail="No se puede cambiar el tipo de una línea existente: quítala y agrega una nueva.")
        if not _tiene_salida(item):
            continue
        if _empresa_material_linea(db, linea, datos.empresa) != empresa_material_de(item.empresa_de_linea, datos.empresa):
            raise HTTPException(
                status_code=400,
                detail=f"La línea '{item.descripcion or item.codigo_interno}' ya tiene salida: no se puede cambiar la empresa de su material.",
            )
        if item.modalidad == ModalidadApartado.POR_STOCK:
            if linea.producto_id != item.producto_id or abs(linea.cantidad - item.cantidad) > 0.005:
                raise HTTPException(status_code=400, detail=f"La línea '{item.descripcion}' ya se descontó del stock: no se puede cambiar.")
        else:
            if linea.codigo_interno != item.codigo_interno:
                raise HTTPException(status_code=400, detail=f"La línea de {item.codigo_interno} ya tiene salida: no se puede cambiar el código.")
            nuevos = metros_de_linea(linea.cantidad, linea.medida, linea.tipo_producto, linea.descripcion)
            if nuevos + 0.005 < (item.metros_consumidos or 0):
                raise HTTPException(
                    status_code=400,
                    detail=f"La línea de {item.codigo_interno} ya tiene {item.metros_consumidos:g} m de salida: no puede quedar en {nuevos:g} m.",
                )

    # Solo se valida lo que AUMENTA (lo que ya estaba apartado ya era suyo);
    # si cambia de bodega, todo es nuevo en la otra bodega.
    misma_bodega = bodega_id == apartado.bodega_id
    antes_codigo: dict[str, float] = {}
    antes_producto: dict[int, float] = {}
    if misma_bodega:
        for item in apartado.items:
            if item.modalidad == ModalidadApartado.POR_STOCK:
                if not item.stock_descontado and not item.hay_fisico:
                    antes_producto[item.producto_id] = antes_producto.get(item.producto_id, 0) + item.cantidad
            elif not item.producida_en_id:
                antes_codigo[item.codigo_interno] = antes_codigo.get(item.codigo_interno, 0) + (item.metros_requeridos or 0)
    despues_codigo: dict[str, float] = {}
    despues_producto: dict[int, float] = {}
    for linea in datos.items:
        if linea.modalidad == ModalidadApartado.POR_STOCK:
            if (linea.id and actuales[linea.id].stock_descontado) or linea.hay_fisico:
                continue
            despues_producto[linea.producto_id] = despues_producto.get(linea.producto_id, 0) + linea.cantidad
        elif linea.id and actuales[linea.id].producida_en_id:
            continue  # ya producida en otra bodega: no aparta nada aquí
        else:
            despues_codigo[linea.codigo_interno] = despues_codigo.get(linea.codigo_interno, 0) + metros_de_linea(linea.cantidad, linea.medida, linea.tipo_producto, linea.descripcion)
    aumento_codigo = {c: round(m - antes_codigo.get(c, 0), 2) for c, m in despues_codigo.items() if m - antes_codigo.get(c, 0) > 0.005}
    # Por código, no por producto: el mismo código tiene un producto por
    # empresa y lo libre se mira sumando las dos. Si se cambia la empresa de
    # una línea, lo que soltó el producto de la otra empresa compensa (antes
    # pedía todo de nuevo y decía "no hay suficiente" con lo de ella misma).
    codigo_de = {i: c for i, c in db.query(Producto.id, Producto.codigo).filter(
        Producto.id.in_(set(antes_producto) | set(despues_producto)))} if despues_producto else {}
    antes_por_codigo: dict[str, float] = {}
    for p, q in antes_producto.items():
        antes_por_codigo[codigo_de.get(p, p)] = antes_por_codigo.get(codigo_de.get(p, p), 0) + q
    despues_por_codigo: dict[str, float] = {}
    for p, q in despues_producto.items():
        despues_por_codigo[codigo_de.get(p, p)] = despues_por_codigo.get(codigo_de.get(p, p), 0) + q
    aumento_producto = {}
    for p in despues_producto:
        c = codigo_de.get(p, p)
        extra = despues_por_codigo.pop(c, 0) - antes_por_codigo.get(c, 0)
        if extra > 0.005:
            aumento_producto[p] = round(extra, 2)
    if not apartado.maquila:  # con material del cliente no se aparta nada nuestro
        _validar_que_quepa(db, bodega_id=bodega_id, solicitado_por_codigo=aumento_codigo, empresa=datos.empresa,
                           solicitado_por_producto=aumento_producto, material_en_camino=datos.material_en_camino,
                           compradora=compradora_por_cliente(datos.cliente, datos.empresa, datos.orden_interna))
    elif bodega_id != apartado.bodega_id and db.query(Rollo.id).filter(Rollo.maquila_apartado_id == apartado.id).first():
        raise HTTPException(status_code=400, detail="El material del cliente ya está en esta bodega: no se puede cambiar la bodega de la cotización.")

    apartado.bodega_id = bodega_id
    apartado.numero_cotizacion = datos.numero_cotizacion
    apartado.empresa = datos.empresa
    apartado.cliente = datos.cliente
    apartado.observaciones = datos.observaciones
    for campo, valor in datos_siigo_cotizacion(datos).items():
        # Ya creada en Siigo: Siigo no deja cambiarle el vendedor, así que
        # aquí tampoco (se conserva el que tiene).
        if campo == "siigo_vendedor" and apartado.siigo_id and apartado.siigo_vendedor:
            continue
        setattr(apartado, campo, valor)
    for item in list(apartado.items):
        if item.id not in ids_nuevos:
            apartado.items.remove(item)
            db.delete(item)
    for linea in datos.items:
        empresa_material = _empresa_material_linea(db, linea, datos.empresa)
        if linea.id:
            item = actuales[linea.id]
            item.orden = linea.orden
            item.descripcion = linea.descripcion
            item.empresa_material = empresa_material
            for campo, valor in datos_siigo_linea(linea).items():
                setattr(item, campo, valor)
            if item.modalidad == ModalidadApartado.POR_STOCK:
                if item.convertir_en and (item.laminas_convertidas or 0) > 0.005 and (
                        linea.producto_id != item.producto_id or linea.cantidad + 0.005 < item.laminas_convertidas):
                    raise HTTPException(status_code=400, detail="Esas tiras ya se empezaron a convertir: no se puede cambiar el producto ni bajar de lo convertido.")
                item.producto_id, item.cantidad, item.medida = linea.producto_id, linea.cantidad, linea.medida
                item.convertir_en = _conversion_de_tiras(db, linea, apartado.orden_interna)
                if not item.stock_descontado:
                    item.hay_fisico = linea.hay_fisico
                    item.de_segunda = linea.de_segunda
                    _validar_segunda(db, linea)
            else:
                if item.producida_en_id:
                    continue  # ya producida en otra bodega: queda como está
                item.codigo_interno, item.cantidad, item.medida = linea.codigo_interno, linea.cantidad, linea.medida
                item.tipo_producto = linea.tipo_producto
                item.metros_requeridos = metros_de_linea(linea.cantidad, linea.medida, linea.tipo_producto, linea.descripcion)
                item.convertir_en, item.bodega_conversion_id = linea.convertir_en, linea.bodega_conversion_id
        elif linea.modalidad == ModalidadApartado.POR_STOCK:
            _validar_segunda(db, linea)
            apartado.items.append(ApartadoItem(
                orden=linea.orden,
                modalidad=ModalidadApartado.POR_STOCK, producto_id=linea.producto_id,
                descripcion=linea.descripcion, cantidad=linea.cantidad, medida=linea.medida,
                empresa_material=empresa_material, hay_fisico=linea.hay_fisico, de_segunda=linea.de_segunda,
                convertir_en=_conversion_de_tiras(db, linea, apartado.orden_interna), **datos_siigo_linea(linea),
            ))
        else:
            apartado.items.append(ApartadoItem(
                orden=linea.orden,
                modalidad=ModalidadApartado.POR_ROLLO, codigo_interno=linea.codigo_interno, descripcion=linea.descripcion,
                cantidad=linea.cantidad, medida=linea.medida, metros_requeridos=metros_de_linea(linea.cantidad, linea.medida, linea.tipo_producto, linea.descripcion),
                tipo_producto=linea.tipo_producto,
                rollo_id=linea.rollo_id,
                empresa_material=empresa_material,
                convertir_en=linea.convertir_en, bodega_conversion_id=linea.bodega_conversion_id,
                **datos_siigo_linea(linea),
            ))
    if apartado.estado == EstadoApartado.APARTADO:
        apartado.salida_pendiente = False
    db.flush()
    return apartado


def numero_sin_empresa(numero_cotizacion: str) -> str:
    """ "3811-AR" / "3811-ABG" -> "3811": las partes de una misma cotización
    con material de cada empresa ("3811-AR-SAL" sigue siendo otra parte)."""
    return re.sub(r"-(AR|ABG)$", "", (numero_cotizacion or "").strip(), flags=re.IGNORECASE)


def numero_de_parte(numero: str, empresa_material: str, empresa_cotizacion: str) -> str:
    """Número de la parte de una cotización según la empresa del material:
    el de la cotización si es la misma empresa, si no "<número>-AR"/"-ABG"."""
    base = numero_sin_empresa(numero)
    if not empresa_material or empresa_material == empresa_cotizacion:
        return base
    return f"{base}-{empresa_material}"


def siguiente_numero(db: Session, empresa: str) -> str:
    """El consecutivo que sigue en las cotizaciones de una empresa: el número
    más alto de sus cotizaciones (también las canceladas o entregadas) + 1.
    "3953-AR" junto a "3953" es material de Arquitejas en una cotización de
    la otra empresa: cuenta para la empresa de "3953", no para Arquitejas.
    Solo si no hay parte sin sufijo (cargadas del Excel), cuenta por su sufijo."""
    filas = [((numero or "").strip(), emp or "") for numero, emp in db.query(Apartado.numero_cotizacion, Apartado.empresa)]
    sin_sufijo = {numero_sin_empresa(n) for n, _ in filas if not re.search(r"-(AR|ABG)$", n, flags=re.IGNORECASE)}
    mayor = 0
    for numero, emp in filas:
        sufijo = re.search(r"-(AR|ABG)$", numero, flags=re.IGNORECASE)
        if sufijo and numero_sin_empresa(numero) in sin_sufijo:
            continue
        de_quien = sufijo.group(1).upper() if sufijo else emp
        inicio = re.match(r"\d+", numero)
        if de_quien == empresa and inicio:
            mayor = max(mayor, int(inicio.group()))
    return str(mayor + 1) if mayor else ""


def siguiente_numero_traslado(db: Session) -> str:
    """Consecutivo de los traslados a bodegas sin inventario: "TR-0001"..."""
    mayor = 0
    for (numero,) in db.query(Apartado.numero_cotizacion).filter(Apartado.numero_cotizacion.like("TR-%")):
        coincide = re.match(r"TR-(\d+)", numero or "")
        if coincide:
            mayor = max(mayor, int(coincide.group(1)))
    return f"TR-{mayor + 1:04d}"


def siguiente_numero_orden_interna(db: Session) -> str:
    """Consecutivo de las órdenes de producción interna: "OI-0001", "OI-0002"..."""
    mayor = 0
    for (numero,) in db.query(Apartado.numero_cotizacion).filter(Apartado.numero_cotizacion.like("OI-%")):
        coincide = re.match(r"OI-(\d+)", numero or "")
        if coincide:
            mayor = max(mayor, int(coincide.group(1)))
    return f"OI-{mayor + 1:04d}"


def numero_base(numero_cotizacion: str) -> str:
    """Número de la cotización sin el sufijo de la parte: "3811-AR", "3811-ABG",
    "3776-SAL" y "3811-AR-SAL" son partes de la 3811 (ver importar_cotizaciones)."""
    return re.sub(r"(-(AR|ABG))?(-SAL)?$", "", (numero_cotizacion or "").strip(), flags=re.IGNORECASE)


def otras_partes(db: Session, apartados: list[Apartado]) -> dict[int, list[str]]:
    """Por cada apartado, las OTRAS partes activas de la misma cotización (otra
    bodega u otra empresa): "SANTANDER" o "3811-AR (RICAURTE)". Así nadie
    piensa que una parte cancelada o quitada era la cotización completa."""
    if not apartados:
        return {}
    bases = {numero_base(a.numero_cotizacion) for a in apartados}
    activos = (
        db.query(Apartado.id, Apartado.numero_cotizacion, Bodega.nombre)
        .join(Bodega, Bodega.id == Apartado.bodega_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA))
        .all()
    )
    por_base: dict[str, list[tuple[int, str, str]]] = {}
    for id_, numero, bodega in activos:
        base = numero_base(numero)
        if base in bases:
            por_base.setdefault(base, []).append((id_, numero, bodega))
    resultado = {}
    for apartado in apartados:
        resultado[apartado.id] = [
            bodega if numero == apartado.numero_cotizacion else f"{numero} ({bodega})"
            for id_, numero, bodega in por_base.get(numero_base(apartado.numero_cotizacion), []) if id_ != apartado.id
        ]
    return resultado


def quitar_parte(db: Session, apartado_id: int, usuario: Usuario, *, pasa_a_otra_bodega: bool = False,
                 traslado_propio: bool = False) -> None:
    """Al editar se quitaron TODAS las líneas de una parte de la cotización (ej.
    se eliminó lo que salía de Ricaurte y lo de Santander sigue): esa parte se
    borra, no se cancela, para que en "canceladas" no aparezca la cotización
    como si se hubiera cancelado completa. Solo si la cotización sigue activa
    en otra parte (o sus líneas pasan a otra bodega) y si esta parte no tiene
    nada con salida: lo que ya salió o se produjo no se pierde."""
    apartado_de_mi_bodega(db, apartado_id, usuario, traslado_propio=traslado_propio)
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().one()
    if apartado.estado not in ESTADOS_RESERVA_ACTIVA:
        raise HTTPException(status_code=400, detail="Solo se pueden editar cotizaciones activas (no terminadas, entregadas ni anuladas).")
    if not pasa_a_otra_bodega and not otras_partes(db, [apartado])[apartado.id]:
        raise HTTPException(
            status_code=400,
            detail=f"La cotización {apartado.numero_cotizacion} solo está en {apartado.bodega_nombre}: no puede quedar sin líneas. "
            "Si se canceló completa, usa Cancelar.",
        )
    for item in apartado.items:
        if _tiene_salida(item):
            raise HTTPException(
                status_code=400,
                detail=f"No puedes quitar la línea '{item.descripcion or item.codigo_interno}': ya tiene salida registrada.",
            )
    db.delete(apartado)
    db.flush()


ESTADOS_CANCELABLES = (EstadoApartado.APARTADO, EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION)


def _linea_completa(item: ApartadoItem) -> bool:
    if item.modalidad == ModalidadApartado.POR_STOCK:
        return bool(item.stock_descontado)
    return (item.metros_requeridos or 0) - (item.metros_consumidos or 0) <= 0.005


ESTADOS_SEPARABLES = (*ESTADOS_RESERVA_ACTIVA, EstadoApartado.PRODUCCION_TERMINADA)
TOLERANCIA_CANTIDAD = 0.0001
CANTIDAD_AL_INICIO = re.compile(r"^\s*(\d+(?:[.,]\d+)?)(?=\s)")


def _cantidad_en_descripcion(descripcion: str, cantidad_actual: float, cantidad_nueva: float) -> str:
    """ "18 TEJA ARQUI..." -> "9 TEJA ARQUI..." si el número del inicio es la cantidad de la línea."""
    encontrado = CANTIDAD_AL_INICIO.match(descripcion or "")
    if not encontrado or abs(float(encontrado.group(1).replace(",", ".")) - cantidad_actual) > TOLERANCIA_CANTIDAD:
        return descripcion
    return f"{cantidad_nueva:g}".replace(".", ",") + descripcion[encontrado.end(1):]


def _linea_para_completar(db: Session, item_id: int, usuario: Usuario) -> tuple[Apartado, ApartadoItem, float, int]:
    """La línea de rollo que se completa con stock: su cotización, los metros
    de cada unidad y cuántas unidades todavía no se han producido."""
    item = db.query(ApartadoItem).filter(ApartadoItem.id == item_id).with_for_update().populate_existing().first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Línea no encontrada.")
    apartado = apartado_de_mi_bodega(db, item.apartado_id, usuario)
    if apartado.estado not in ESTADOS_RESERVA_ACTIVA:
        raise HTTPException(status_code=400, detail="La cotización ya no está activa.")
    if item.modalidad != ModalidadApartado.POR_ROLLO or item.rollo_id or not item.cantidad:
        raise HTTPException(status_code=400, detail="Solo una línea de lámina por producir se completa con stock.")
    por_unidad = (item.metros_requeridos or 0) / item.cantidad
    pendiente = (item.metros_requeridos or 0) - (item.metros_consumidos or 0)
    max_unidades = int((pendiente + 0.005) // por_unidad) if por_unidad > 0 else 0
    return apartado, item, por_unidad, max_unidades


MOTIVO_SACADO_SIN_EXISTENCIA = "stock_fisico_planta"


def _modelo_del_producto(producto: Producto) -> str:
    """Modelo de una teja de stock ("" si no es teja o no se sabe)."""
    if (producto.familia or "").strip().upper() != "TEJA":
        return ""
    return normalizar_modelo_teja(producto.referencia) or modelo_de_teja(producto.codigo, producto.descripcion)


def stock_para_completar(db: Session, item_id: int, usuario: Usuario, busqueda: str = "") -> dict:
    """Productos de stock de la bodega y de la empresa del material de la
    línea que pueden reemplazar unidades de la línea. Sin búsqueda, los de
    ese código (ej. LR30020,38 -> "TAR30020,38-5" o los producidos de ese
    rollo). También salen los que el sistema tiene en 0 o en negativo: si
    Planta los tiene físicamente, los puede sacar igual (ver completar_con_stock)."""
    apartado, item, _, max_unidades = _linea_para_completar(db, item_id, usuario)
    empresa = item.empresa_de_linea
    consulta = db.query(Producto).filter(
        Producto.bodega_id == apartado.bodega_id, Producto.familia != "Rollos de acero",
        *((Producto.empresa == empresa,) if empresa and empresa != AMBAS_EMPRESAS else ()),
    )
    texto = busqueda.strip()
    if texto:
        consulta = consulta.filter(Producto.codigo.ilike(f"%{texto}%") | Producto.descripcion.ilike(f"%{texto}%"))
    else:
        codigo = (item.codigo_interno or "").strip()
        consulta = consulta.filter((Producto.codigo_rollo_origen == codigo) | Producto.codigo.ilike(f"%{codigo[1:]}%"))
    if texto:
        encontrados = consulta.order_by(Producto.codigo).limit(30).all()
    else:
        # Del mismo rollo salen tejas de varios modelos: solo las del modelo de la línea.
        modelo = modelo_en_descripcion(item.descripcion)
        encontrados = [p for p in consulta.order_by(Producto.codigo).all()
                       if not modelo or _modelo_del_producto(p) in ("", modelo)][:30]
    libres = disponibles_productos_bodega(db, encontrados, bodega_id=apartado.bodega_id)
    # Caballetes/flanches en metros: lo libre se dice en piezas del largo de la línea (Planta cuenta piezas).
    from app.services.piezas_en_metros import en_metros, metros_de_piezas
    productos = [{"id": p.id, "codigo": p.codigo, "descripcion": p.descripcion,
                  "disponible": round(libres[p.id] / metros_de_piezas(1, item.medida), 2) if en_metros(p) else libres[p.id]}
                 for p in encontrados]
    # Primero los que tienen libre, y entre ellos los de la misma medida de la
    # línea (ej. "-5" para tejas de 5 m).
    medida = f"-{item.medida:g}".replace(".", ",") if item.medida else ""
    productos.sort(key=lambda p: (p["disponible"] <= 0.005, not (medida and p["codigo"].endswith(medida)), p["codigo"]))
    return {"max_unidades": max_unidades, "productos": productos, "empresa": empresa}


def completar_con_stock(
    db: Session, item_id: int, producto_id: int, cantidad: int, usuario: Usuario, *, hay_fisico: bool = False,
) -> Apartado:
    """Planta produjo menos unidades de una línea de rollo porque las demás
    salieron de stock (ej. 13 de 14 tejas y 1 que ya estaba hecha): la línea
    baja a lo que se produce y la cotización gana una línea de stock con esas
    unidades, apartadas. El stock se descuenta al marcar la producción
    terminada, como cualquier línea de stock.

    `hay_fisico`: el sistema dice que no hay (en 0 o en negativo) pero en la
    bodega sí están. Planta escribe solo las que saca: entran como ajuste y
    salen de una vez para la cotización, así que el stock del sistema queda
    igual (el negativo no se corrige aquí: eso es un conteo de Admin
    Inventario). Queda en Movimientos con motivo MOTIVO_SACADO_SIN_EXISTENCIA
    para que Admin Inventario lo revise."""
    apartado, item, _, max_unidades = _linea_para_completar(db, item_id, usuario)
    if cantidad > max_unidades:
        raise HTTPException(
            status_code=400,
            detail=f"A esta línea solo le faltan {max_unidades} unidad(es) por producir: no se pueden completar {cantidad} con stock.",
        )
    exigir_producto_de_la_empresa(db, producto_id, item.empresa_de_linea)
    producto = (
        db.query(Producto)
        .filter(Producto.id == producto_id, Producto.bodega_id == apartado.bodega_id)
        .with_for_update()
        .first()
    )
    if producto is None:
        raise HTTPException(status_code=404, detail="Ese producto no está en la bodega de la cotización.")
    # Caballetes/flanches de stock van en metros: las piezas por su largo.
    from app.services.piezas_en_metros import en_metros, metros_de_piezas
    de_stock = metros_de_piezas(cantidad, item.medida) if en_metros(producto) else cantidad
    libre = disponibilidad_producto(db, bodega_id=apartado.bodega_id, producto_id=producto.id)["cantidad_disponible"]
    sin_existencia = de_stock > libre + 0.005
    if sin_existencia and not hay_fisico:
        validar_reserva_producto(db, producto=producto, cantidad=de_stock)
        raise HTTPException(
            status_code=400,
            detail=f"El sistema dice que hay {max(libre, 0):g} libres de {producto.codigo}. Si las tienes físicamente, "
            "marca \"Sí las tengo en la bodega\".",
        )

    nueva_cantidad = item.cantidad - cantidad
    nuevos_metros = metros_de_linea(nueva_cantidad, item.medida, item.tipo_producto, item.descripcion) if nueva_cantidad > 0 else 0.0
    if nuevos_metros + 0.005 < (item.metros_consumidos or 0):
        raise HTTPException(status_code=400, detail="Esa línea ya tiene producido más de lo que quedaría: revisa la cantidad.")
    if item.siigo_cantidad is None:
        # La línea original se sigue cobrando en Siigo por todas las unidades
        # (la de stock va "incluida"): se fija su cantidad antes de bajarla.
        from app.services.siigo_cotizacion import cantidad_sugerida
        sugerida = cantidad_sugerida(
            db, apartado.empresa, modalidad=getattr(item.modalidad, "value", item.modalidad),
            codigo_interno=item.codigo_interno, descripcion=item.descripcion or "", cantidad=item.cantidad or 0,
            medida=item.medida, tipo_producto=item.tipo_producto, producto_id=item.producto_id, rollo_id=item.rollo_id)
        if sugerida.get("cantidad") is not None:
            item.siigo_cantidad = sugerida["cantidad"]
    if nueva_cantidad > 0:
        item.descripcion = _cantidad_en_descripcion(item.descripcion, item.cantidad, nueva_cantidad)
        item.cantidad = nueva_cantidad
        item.metros_requeridos = nuevos_metros
    else:
        apartado.items.remove(item)
        db.delete(item)
    linea_stock = ApartadoItem(
        modalidad=ModalidadApartado.POR_STOCK, producto_id=producto.id, cantidad=de_stock,
        descripcion=(f"{cantidad:g} ({de_stock:g} m) {producto.descripcion} (de stock)" if de_stock != cantidad
                     else f"{cantidad} {producto.descripcion} (de stock)"),
        empresa_material=empresa_material_de(producto.empresa, apartado.empresa),
        # Se cobra en Siigo con la línea original (que conserva su cantidad y valor).
        siigo_incluido=True,
    )
    apartado.items.append(linea_stock)
    if sin_existencia:
        sacar_sin_existencia(db, apartado=apartado, item=linea_stock, producto=producto, usuario=usuario,
                             quien="Planta", origen="stock_planta")
    db.flush()
    return apartado


def sacar_sin_existencia(
    db: Session, *, apartado: Apartado, item: ApartadoItem, producto: Producto, usuario: Usuario,
    quien: str, origen: str, fecha: datetime | None = None,
) -> None:
    """Sale una línea de stock que el sistema no tenía (en 0 o en negativo)
    pero que sí estaba en la bodega: entra como ajuste y sale de una vez la
    misma cantidad, así que el stock del sistema no cambia (el negativo se
    corrige con un conteo). Queda en Movimientos con motivo
    MOTIVO_SACADO_SIN_EXISTENCIA ("Sacado sin existencia" en Préstamos) y, si
    el producto es de la otra empresa, como préstamo."""
    ahora = fecha or datetime.now(timezone.utc)
    nota = (f"{quien} sacó {item.cantidad:g} de la bodega para la cotización {apartado.numero_cotizacion}, "
            f"aunque el sistema tenía {float(producto.stock):g}.")
    for tipo, motivo, origen_bodega, destino in (
        (TipoMovimiento.ENTRADA, MOTIVO_SACADO_SIN_EXISTENCIA, None, apartado.bodega_id),
        (TipoMovimiento.SALIDA, "apartado_stock", apartado.bodega_id, None),
    ):
        db.add(Movimiento(
            fecha=ahora, tipo=tipo, motivo=motivo, producto_codigo=producto.codigo,
            producto_descripcion=producto.descripcion, bodega_origen_id=origen_bodega, bodega_destino_id=destino,
            cantidad=item.cantidad, usuario=usuario.correo, observaciones=nota, cotizacion=apartado.numero_cotizacion,
            empresa=producto.empresa or "",
        ))
    item.stock_descontado = True
    registrar_prestamo(db, apartado=apartado, empresa_material=producto.empresa, tipo=PRODUCTO, codigo=producto.codigo,
                       descripcion=producto.descripcion, cantidad=item.cantidad, usuario=usuario, origen=origen, fecha=ahora)
    pasar_producto_a_compradora(db, apartado=apartado, producto=producto, cantidad=item.cantidad, usuario=usuario, fecha=ahora)


def _validar_segunda(db: Session, linea) -> None:
    """Una línea «de segunda» no puede pedir más de las que hay de segunda."""
    if not getattr(linea, "de_segunda", False) or linea.hay_fisico or not linea.producto_id:
        return
    producto = db.get(Producto, linea.producto_id)
    if producto is None:
        return
    segunda = float(producto.stock_segunda or 0)
    if segunda + 0.005 < float(linea.cantidad):
        raise HTTPException(
            status_code=400,
            detail=f"De {producto.codigo} solo hay {segunda:g} de segunda (la línea pide {float(linea.cantidad):g}).",
        )


def _partir_linea(item: ApartadoItem, cantidad: float, nueva_id: int) -> ApartadoItem:
    """Saca `cantidad` de la línea hacia una línea nueva de la otra cotización,
    repartiendo en proporción los metros pedidos y los ya producidos."""
    proporcion = cantidad / item.cantidad
    copia = ApartadoItem(
        apartado_id=nueva_id, modalidad=item.modalidad, codigo_interno=item.codigo_interno,
        descripcion=_cantidad_en_descripcion(item.descripcion, item.cantidad, cantidad),
        cantidad=cantidad, medida=item.medida, producto_id=item.producto_id, stock_descontado=item.stock_descontado,
        tipo_producto=item.tipo_producto, empresa_material=item.empresa_material, hay_fisico=item.hay_fisico,
        de_segunda=item.de_segunda,
        # Lo de Siigo: mismo producto y precio por kilo/unidad; los kilos se reparten.
        siigo_producto=item.siigo_producto, precio=item.precio, siigo_incluido=item.siigo_incluido, orden=item.orden,
    )
    if item.siigo_cantidad is not None:
        copia.siigo_cantidad = round(item.siigo_cantidad * proporcion, 4)
        item.siigo_cantidad = round(item.siigo_cantidad - copia.siigo_cantidad, 4)
    if item.metros_requeridos is not None:
        copia.metros_requeridos = round(item.metros_requeridos * proporcion, 2)
        item.metros_requeridos = round(item.metros_requeridos - copia.metros_requeridos, 2)
    copia.metros_consumidos = round((item.metros_consumidos or 0) * proporcion, 2)
    item.metros_consumidos = round((item.metros_consumidos or 0) - copia.metros_consumidos, 2)
    item.descripcion = _cantidad_en_descripcion(item.descripcion, item.cantidad, item.cantidad - cantidad)
    item.cantidad = round(item.cantidad - cantidad, 4)
    return copia


def separar_apartado(db: Session, apartado_id: int, datos: SepararApartadoRequest, usuario: Usuario) -> Apartado:
    """Lo que el cliente no se lleva ahora pasa a una cotización NUEVA con el
    número que se indique, en la misma bodega y empresa. Se puede pasar una
    línea completa o solo parte (ej. 9 de las 18 tejas); el material o lo ya
    producido se reparte en proporción, así que nada se pierde ni se reserva
    de más.

    - Cotización abierta (sin terminar): solo Admin Inventario, y solo
      líneas sin salida ni producción. La nueva queda "Apartado".
    - Producción terminada (ej. el carro solo se lleva una parte): Admin
      Inventario o la encargada de la bodega; cualquier línea. La nueva queda
      "Producción terminada", lista para darle Salida en otro viaje.

    La nueva conserva la fecha de la original (mismo turno para cubrir
    material esperado)."""
    apartado_de_mi_bodega(db, apartado_id, usuario)
    original = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().one()
    if original.estado not in ESTADOS_SEPARABLES:
        raise HTTPException(status_code=400, detail="Esta cotización ya fue entregada o anulada: no se puede separar.")
    producida = original.estado == EstadoApartado.PRODUCCION_TERMINADA
    if original.maquila:
        raise HTTPException(status_code=400, detail="Una maquila (material del cliente) no se separa: su material y su cuadre "
                                                    "van con la cotización. Dale la salida completa o edítala.")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and not producida:
        raise HTTPException(status_code=403, detail="Solo Admin Inventario puede separar una cotización que no ha terminado su producción.")

    por_id = {item.id: item for item in original.items}
    pedido: dict[int, float] = {}
    for linea in datos.lineas:
        if linea.item_id not in por_id:
            raise HTTPException(status_code=400, detail="Alguna de esas líneas no pertenece a esta cotización.")
        pedido[linea.item_id] = pedido.get(linea.item_id, 0) + linea.cantidad
    for item_id, cantidad in pedido.items():
        item = por_id[item_id]
        if cantidad > item.cantidad + TOLERANCIA_CANTIDAD:
            raise HTTPException(status_code=400, detail=f"De \"{item.descripcion}\" solo hay {item.cantidad:g}: no se pueden pasar {cantidad:g}.")
        if item.rollo_id and cantidad < item.cantidad - TOLERANCIA_CANTIDAD:
            raise HTTPException(status_code=400, detail=f"El rollo completo {item.rollo_referencia} no se puede partir: pásalo completo o déjalo.")
        if not producida and _tiene_salida(item):
            raise HTTPException(
                status_code=400,
                detail=f"No se pueden pasar líneas que ya tienen salida o producción: {item.descripcion or item.codigo_interno}.",
            )
    completas = {item_id for item_id, cantidad in pedido.items() if cantidad >= por_id[item_id].cantidad - TOLERANCIA_CANTIDAD}
    if len(completas) == len(original.items):
        raise HTTPException(status_code=400, detail="Deja algo en la cotización original (si no se lleva nada, mejor cámbiale el número).")

    numero = datos.numero_cotizacion.strip()
    repetida = (
        db.query(Apartado.id)
        .filter(Apartado.bodega_id == original.bodega_id, Apartado.numero_cotizacion == numero,
                Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA))
        .first()
    )
    if repetida:
        raise HTTPException(status_code=400, detail=f"Ya existe un apartado con la cotización {numero} en esa bodega.")

    ahora = datetime.now(timezone.utc)
    hay_stock = any(por_id[item_id].modalidad == ModalidadApartado.POR_STOCK for item_id in pedido)
    nueva = Apartado(
        bodega_id=original.bodega_id,
        numero_cotizacion=numero,
        empresa=original.empresa,
        cliente=(datos.cliente if datos.cliente is not None else original.cliente).strip(),
        # Para "Enlazar con una de Siigo": se compara el NIT del cliente.
        cliente_identificacion=original.cliente_identificacion or "",
        creado_por=usuario.correo,
        fecha_creacion=original.fecha_creacion,
        estado=EstadoApartado.PRODUCCION_TERMINADA if producida else EstadoApartado.APARTADO,
        enviado_a_produccion_por=original.enviado_a_produccion_por if producida else "",
        fecha_enviado_a_produccion=original.fecha_enviado_a_produccion if producida else None,
        observaciones=f"Separada de la cotización {original.numero_cotizacion} el {ahora:%d/%m/%Y} por {usuario.correo}.",
        stock_separado_confirmado=original.stock_separado_confirmado and hay_stock,
        stock_separado_por=original.stock_separado_por if hay_stock else "",
        stock_separado_en=original.stock_separado_en if hay_stock else None,
    )
    # El número ya es una cotización de otra bodega (misma empresa): la parte
    # nueva es de ESA cotización, con su enlace a Siigo y sus datos de Siigo.
    hermana = (
        db.query(Apartado)
        .filter(Apartado.numero_cotizacion == numero, Apartado.empresa == original.empresa,
                Apartado.bodega_id != original.bodega_id, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA))
        .order_by(Apartado.siigo_id.desc(), Apartado.id).first()
    )
    if hermana is not None:
        for campo in ("cliente_identificacion", "siigo_id", "siigo_numero", "siigo_iva", "siigo_retefuente",
                      "siigo_vendedor", "siigo_centro_costo", "fecha_siigo", "tipo_cliente"):
            setattr(nueva, campo, getattr(hermana, campo))
        if datos.cliente is None:
            nueva.cliente = hermana.cliente
    db.add(nueva)
    db.flush()
    for item_id, cantidad in pedido.items():
        item = por_id[item_id]
        if item_id in completas:
            item.apartado_id = nueva.id
        else:
            db.add(_partir_linea(item, cantidad, nueva.id))
    nota = f"Se pasaron {len(pedido)} línea(s) a la cotización {numero} el {ahora:%d/%m/%Y}."
    original.observaciones = f"{original.observaciones}\n{nota}".strip() if original.observaciones else nota
    db.flush()
    db.expire(original, ["items"])
    db.expire(nueva, ["items"])
    if not producida and original.salida_pendiente:
        nueva.salida_pendiente = True

    # Si lo que queda en la original ya salió completo, la original termina.
    if original.estado in (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION) and all(
        _linea_completa(item) for item in original.items
    ):
        original.estado = EstadoApartado.PRODUCCION_TERMINADA
    return nueva


NOTA_UNIDA = "Unida a la cotización"
_DESTINO_DE_UNIDA = re.compile(re.escape(NOTA_UNIDA) + r" (.+?) el \d{2}/\d{2}/\d{4}")


def es_unida(apartado: Apartado) -> bool:
    """Anulada al unirse a otra (sus líneas pasaron allá): no tiene líneas
    propias; ninguna otra cotización queda sin líneas."""
    return apartado.estado == EstadoApartado.CANCELADO and not apartado.items


def cotizaciones_unidas(db: Session, numeros: set[str]) -> dict[tuple[int, str], str]:
    """{(bodega, número de la unida): número al que se unió}, para mostrar en
    el historial "4028 (unida a 4006)" sin reescribir los movimientos."""
    if not numeros:
        return {}
    unidas = {}
    for ap in (db.query(Apartado).filter(Apartado.numero_cotizacion.in_(numeros),
                                         Apartado.estado == EstadoApartado.CANCELADO,
                                         Apartado.observaciones.contains(NOTA_UNIDA))):
        encontrado = _DESTINO_DE_UNIDA.search(ap.observaciones or "")
        if encontrado and es_unida(ap):
            unidas[(ap.bodega_id, ap.numero_cotizacion)] = encontrado.group(1)
    return unidas


def unir_apartado(db: Session, apartado_id: int, datos: UnirApartadoRequest, usuario: Usuario) -> Apartado:
    """Lo contrario de separar: las líneas de otra cotización de la misma
    bodega y empresa pasan a esta, con todo lo que ya tienen (producción
    registrada, metros gastados, stock descontado, préstamos), y la otra queda
    anulada con una nota. No se produce ni se descuenta nada de nuevo: las
    líneas solo cambian de cotización. Las dos deben estar en el mismo estado
    (ej. las dos con producción terminada); la encargada de la bodega solo
    puede unir cotizaciones con la producción terminada, como al separar."""
    destino = apartado_de_mi_bodega(db, apartado_id, usuario)
    numero = datos.numero_cotizacion.strip()
    origen = (
        db.query(Apartado)
        .filter(Apartado.bodega_id == destino.bodega_id, Apartado.numero_cotizacion == numero,
                Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA))
        .first()
    )
    if origen is None:
        raise HTTPException(status_code=404, detail=f"No hay una cotización {numero} activa en esta bodega.")
    if origen.id == destino.id:
        raise HTTPException(status_code=400, detail="Escoge otra cotización: no se puede unir consigo misma.")
    # Se bloquean las dos en el mismo orden (por id) para no cruzarse con otra operación.
    bloqueadas = {
        ap.id: ap for ap in db.query(Apartado).filter(Apartado.id.in_((destino.id, origen.id)))
        .order_by(Apartado.id).with_for_update().populate_existing()
    }
    destino, origen = bloqueadas[destino.id], bloqueadas[origen.id]
    for ap in (destino, origen):
        if ap.estado not in ESTADOS_SEPARABLES:
            raise HTTPException(status_code=400, detail=f"La cotización {ap.numero_cotizacion} ya fue entregada o anulada: no se puede unir.")
        if ap.orden_interna:
            raise HTTPException(status_code=400, detail="Las órdenes de producción interna no se unen con cotizaciones.")
        if ap.maquila:
            raise HTTPException(status_code=400, detail="Una maquila (material del cliente) no se une con otra cotización: "
                                                        "su material y su cuadre son solo de ella.")
    if origen.estado != destino.estado:
        raise HTTPException(
            status_code=400,
            detail=f"Las dos cotizaciones deben estar en el mismo estado para unirlas ({destino.numero_cotizacion} y "
            f"{origen.numero_cotizacion} están en estados distintos).",
        )
    if (origen.empresa or "") != (destino.empresa or ""):
        raise HTTPException(status_code=400, detail="Las dos cotizaciones deben ser de la misma empresa para unirlas.")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and destino.estado != EstadoApartado.PRODUCCION_TERMINADA:
        raise HTTPException(status_code=403, detail="Solo Admin Inventario puede unir cotizaciones que no han terminado su producción.")
    return _pasar_lineas_y_anular(db, destino, origen, usuario)


def _pasar_lineas_y_anular(db: Session, destino: Apartado, origen: Apartado, usuario: Usuario) -> Apartado:
    """Lo que hace Unir (ya validado): las líneas de `origen` pasan a
    `destino` con todo lo que tienen y `origen` queda anulada con una nota."""
    from app.models.prestamo import PrestamoEmpresa

    con_stock = lambda ap: any(it.modalidad == ModalidadApartado.POR_STOCK for it in ap.items)  # noqa: E731
    confirmado = ((destino.stock_separado_confirmado or not con_stock(destino))
                  and (origen.stock_separado_confirmado or not con_stock(origen)))
    if confirmado and not destino.stock_separado_confirmado and con_stock(origen):
        destino.stock_separado_por, destino.stock_separado_en = origen.stock_separado_por, origen.stock_separado_en
    destino.stock_separado_confirmado = confirmado and (con_stock(destino) or con_stock(origen))
    destino.salida_pendiente = bool(destino.salida_pendiente or origen.salida_pendiente)

    lineas = list(origen.items)
    for item in lineas:
        item.apartado_id = destino.id
    db.query(PrestamoEmpresa).filter(PrestamoEmpresa.apartado_id == origen.id).update(
        {PrestamoEmpresa.apartado_id: destino.id}, synchronize_session=False)

    ahora = datetime.now(timezone.utc)
    nota_destino = (f"Se le unió la cotización {origen.numero_cotizacion} ({len(lineas)} línea(s)) "
                    f"el {ahora:%d/%m/%Y} por {usuario.correo}.")
    destino.observaciones = f"{destino.observaciones}\n{nota_destino}".strip() if destino.observaciones else nota_destino
    nota_origen = f"{NOTA_UNIDA} {destino.numero_cotizacion} el {ahora:%d/%m/%Y}: sus líneas pasaron allá."
    origen.observaciones = f"{origen.observaciones}\n{nota_origen}".strip() if origen.observaciones else nota_origen
    origen.estado = EstadoApartado.CANCELADO
    origen.cancelado_por = usuario.correo
    origen.fecha_cancelado = ahora
    db.flush()
    db.expire(destino, ["items"])
    db.expire(origen, ["items"])
    return destino


def cancelar_apartado(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    """Cancela un apartado mientras no haya terminado su producción. Antes
    solo se podía en APARTADO: si el cliente desistía después de enviarlo a
    producción, la reserva quedaba bloqueada para siempre. Al cancelar, lo
    que faltaba por producir deja de estar reservado (la reserva se deriva
    del estado, ver metros_reservados_codigo); la lámina ya producida no se
    revierte. Los productos de stock que ya se descontaron (al terminar la
    producción con rollos completos sin salida, o por la hoja de vida)
    vuelven a la bodega y su préstamo entre empresas se anula: no salieron
    al cliente."""
    apartado_de_mi_bodega(db, apartado_id, usuario)
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().one()
    if apartado.estado not in ESTADOS_CANCELABLES:
        raise HTTPException(status_code=400, detail="Este apartado ya terminó su producción, fue entregado o ya estaba anulado: no se puede anular.")
    _devolver_stock_descontado(db, apartado, usuario)
    apartado.estado = EstadoApartado.CANCELADO
    apartado.cancelado_por = usuario.correo
    apartado.fecha_cancelado = datetime.now(timezone.utc)
    return apartado


def devolver_linea_a_bodega(db: Session, item_id: int, usuario: Usuario) -> Apartado:
    """Una línea de stock que quedó descontada pero esas unidades no salieron
    (ej. cargada del Excel, que descontaba al escribir la cotización, sin que
    hubiera stock): vuelven al producto de la bodega, con su entrada en el
    historial, y la línea queda sin salida para poder cambiarla (ej. a
    fabricación). Lo mismo que hace Anular, pero solo con esta línea."""
    from app.models.prestamo import PrestamoEmpresa

    item = db.query(ApartadoItem).filter(ApartadoItem.id == item_id).with_for_update().populate_existing().first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Línea no encontrada.")
    apartado = apartado_de_mi_bodega(db, item.apartado_id, usuario)
    if apartado.estado not in ESTADOS_RESERVA_ACTIVA:
        raise HTTPException(status_code=400, detail="Solo en cotizaciones activas (no terminadas, entregadas ni anuladas).")
    if item.modalidad != ModalidadApartado.POR_STOCK or not item.stock_descontado:
        raise HTTPException(status_code=400, detail="Esta línea no tiene stock descontado.")
    producto = (db.query(Producto).filter(Producto.id == item.producto_id).with_for_update().populate_existing().first()
                if item.producto_id else None)
    item.stock_descontado = False
    # Una línea "sacada sin existencia" nunca bajó el stock del sistema: no se le suma nada.
    if producto is not None and not item.hay_fisico:
        producto.stock += Decimal(str(item.cantidad))
        db.add(Movimiento(
            fecha=datetime.now(timezone.utc), tipo=TipoMovimiento.ENTRADA, motivo="devolucion_a_bodega",
            producto_codigo=producto.codigo, producto_descripcion=producto.descripcion,
            bodega_origen_id=None, bodega_destino_id=producto.bodega_id,
            cantidad=item.cantidad, usuario=usuario.correo, cotizacion=apartado.numero_cotizacion,
            observaciones=f"Línea de la cotización {apartado.numero_cotizacion} devuelta a la bodega: no salió.",
        ))
    item.hay_fisico = False
    if producto is not None:
        db.query(PrestamoEmpresa).filter(
            PrestamoEmpresa.apartado_id == apartado.id, PrestamoEmpresa.tipo == PRODUCTO,
            PrestamoEmpresa.codigo == producto.codigo, PrestamoEmpresa.saldado.is_(False),
        ).delete(synchronize_session=False)
    db.flush()
    return apartado


def _devolver_stock_descontado(db: Session, apartado: Apartado, usuario: Usuario) -> None:
    """Las líneas de stock ya descontadas de una cotización que se cancela:
    sus unidades vuelven al producto y los préstamos de producto de esta
    cotización que no se han saldado se borran (el préstamo no ocurrió). Una
    línea "sacada sin existencia" nunca bajó el stock del sistema (entró y
    salió lo mismo), así que tampoco se le suma nada."""
    from app.models.prestamo import PrestamoEmpresa

    devueltas = [it for it in apartado.items if it.modalidad == ModalidadApartado.POR_STOCK
                 and it.stock_descontado and it.producto_id]
    if not devueltas:
        return
    ahora = datetime.now(timezone.utc)
    productos = {p.id: p for p in db.query(Producto).filter(Producto.id.in_({it.producto_id for it in devueltas}))
                 .order_by(Producto.id).with_for_update().populate_existing()}
    for item in devueltas:
        producto = productos.get(item.producto_id)
        item.stock_descontado = False
        if producto is None or item.hay_fisico:
            continue
        producto.stock += Decimal(str(item.cantidad))
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo="cancelacion_apartado",
            producto_codigo=producto.codigo, producto_descripcion=producto.descripcion,
            bodega_origen_id=None, bodega_destino_id=apartado.bodega_id,
            cantidad=item.cantidad, usuario=usuario.correo, cotizacion=apartado.numero_cotizacion,
            observaciones=f"Cotización {apartado.numero_cotizacion} cancelada: vuelve a la bodega.",
        ))
    db.query(PrestamoEmpresa).filter(
        PrestamoEmpresa.apartado_id == apartado.id, PrestamoEmpresa.tipo == PRODUCTO, PrestamoEmpresa.saldado.is_(False),
    ).delete(synchronize_session=False)


def eliminar_apartado_cancelado(db: Session, apartado_id: int, usuario: Usuario) -> None:
    """Borra una cotización cancelada (ej. quedó mal y se creó de nuevo).
    Solo canceladas: las activas se cancelan primero. Nunca una con
    producción registrada o con salida (la hoja de vida no crea producción),
    ni una con préstamos entre empresas: se perdería de qué cotización salió
    ese material."""
    from app.models.prestamo import PrestamoEmpresa

    apartado_de_mi_bodega(db, apartado_id, usuario)
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().one()
    if apartado.estado != EstadoApartado.CANCELADO:
        raise HTTPException(status_code=400, detail="Solo se pueden eliminar cotizaciones anuladas. Anúlala primero.")
    if apartado.maquila and db.query(Rollo.id).filter(Rollo.maquila_apartado_id == apartado.id).first():
        raise HTTPException(status_code=400, detail="Esta maquila tiene material del cliente registrado: no se puede eliminar, "
                                                    "así queda el registro de lo que trajo y de lo que se le devolvió.")
    if es_unida(apartado):
        raise HTTPException(
            status_code=400,
            detail="Esta cotización se unió a otra: no se puede eliminar, así se sabe a dónde fueron sus líneas.",
        )
    if any(item.producciones for item in apartado.items):
        raise HTTPException(
            status_code=400,
            detail="Esta cotización tiene producción registrada: no se puede eliminar para no perder ese registro.",
        )
    if any(_tiene_salida(item) for item in apartado.items):
        raise HTTPException(
            status_code=400,
            detail="A esta cotización ya se le dio salida a material (hoja de vida): no se puede eliminar para no perder ese registro.",
        )
    if db.query(PrestamoEmpresa.id).filter(PrestamoEmpresa.apartado_id == apartado.id).first() is not None:
        raise HTTPException(
            status_code=400,
            detail="Esta cotización tiene préstamos entre empresas anotados: no se puede eliminar para no perder de dónde salió ese material.",
        )
    db.delete(apartado)


def necesita_aprobacion(apartado: Apartado) -> bool:
    """Ventas y maquilas; las órdenes internas y los traslados no."""
    return not apartado.orden_interna and not apartado.traslado_a


def _partes_de_la_cotizacion(db: Session, apartado: Apartado) -> list[Apartado]:
    return db.query(Apartado).filter(
        Apartado.numero_cotizacion == apartado.numero_cotizacion,
        Apartado.orden_interna.is_(False), Apartado.traslado_a == "",
        Apartado.estado != EstadoApartado.CANCELADO,
    ).all()


def esta_aprobada(db: Session, apartado: Apartado) -> bool:
    """Una parte nueva (separada o movida a otra bodega) se aprueba con la
    cotización: basta con que una parte lo esté."""
    if apartado.aprobada_por:
        return True
    return any(p.aprobada_por for p in _partes_de_la_cotizacion(db, apartado))


def aprobar_cotizacion(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = db.get(Apartado, apartado_id)
    if apartado is None:
        raise HTTPException(status_code=404, detail="Cotización no encontrada.")
    if not necesita_aprobacion(apartado):
        raise HTTPException(status_code=400, detail="Las órdenes internas y los traslados no se aprueban.")
    if apartado.estado == EstadoApartado.CANCELADO:
        raise HTTPException(status_code=400, detail="Esta cotización está anulada.")
    ahora = datetime.now(timezone.utc)
    for parte in _partes_de_la_cotizacion(db, apartado):
        if not parte.aprobada_por:
            parte.aprobada_por, parte.aprobada_en = usuario.correo, ahora
    return apartado


def quitar_aprobacion(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = db.get(Apartado, apartado_id)
    if apartado is None:
        raise HTTPException(status_code=404, detail="Cotización no encontrada.")
    partes = _partes_de_la_cotizacion(db, apartado)
    if any(p.estado != EstadoApartado.APARTADO for p in partes):
        raise HTTPException(status_code=400, detail=f"{apartado.numero_cotizacion} ya pasó a producción: no se le puede quitar la aprobación.")
    for parte in partes:
        parte.aprobada_por, parte.aprobada_en = "", None
    return apartado


def despacho_autorizado(db: Session, apartado: Apartado) -> bool:
    if apartado.despacho_autorizado_por:
        return True
    return any(p.despacho_autorizado_por for p in _partes_de_la_cotizacion(db, apartado))


def exigir_despacho_autorizado(db: Session, apartado: Apartado) -> None:
    """Ventas y maquilas no salen hasta que el encargado autorice el despacho
    (también las de rollo completo que Planta ya alistó)."""
    if necesita_aprobacion(apartado) and not despacho_autorizado(db, apartado):
        raise HTTPException(status_code=400, detail=f"{apartado.numero_cotizacion} todavía no tiene autorizado el despacho: no se le puede dar salida.")


def autorizar_despacho(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = db.get(Apartado, apartado_id)
    if apartado is None:
        raise HTTPException(status_code=404, detail="Cotización no encontrada.")
    if not necesita_aprobacion(apartado):
        raise HTTPException(status_code=400, detail="Las órdenes internas y los traslados no necesitan autorización de despacho.")
    if apartado.estado in (EstadoApartado.CANCELADO, EstadoApartado.ENTREGADO):
        raise HTTPException(status_code=400, detail="Esta cotización ya salió o está anulada.")
    ahora = datetime.now(timezone.utc)
    for parte in _partes_de_la_cotizacion(db, apartado):
        if not parte.despacho_autorizado_por:
            parte.despacho_autorizado_por, parte.despacho_autorizado_en = usuario.correo, ahora
    return apartado


def quitar_autorizacion_despacho(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = db.get(Apartado, apartado_id)
    if apartado is None:
        raise HTTPException(status_code=404, detail="Cotización no encontrada.")
    partes = _partes_de_la_cotizacion(db, apartado)
    if any(p.estado == EstadoApartado.ENTREGADO for p in partes):
        raise HTTPException(status_code=400, detail=f"{apartado.numero_cotizacion} ya tiene una parte despachada: no se le puede quitar la autorización.")
    for parte in partes:
        parte.despacho_autorizado_por, parte.despacho_autorizado_en = "", None
    return apartado


def enviar_a_produccion(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = apartado_de_mi_bodega(db, apartado_id, usuario)
    if apartado.estado != EstadoApartado.APARTADO:
        raise HTTPException(status_code=400, detail="Este apartado ya fue enviado a producción o no está activo.")
    if necesita_aprobacion(apartado) and not esta_aprobada(db, apartado):
        raise HTTPException(status_code=400, detail=f"{apartado.numero_cotizacion} todavía no está aprobada: no se puede enviar a producción.")
    # Le falta material y solo hay de una importación controlada: decide Admin Inventario.
    from app.services.importaciones_controladas import exigir_sin_alerta_pendiente
    exigir_sin_alerta_pendiente(db, apartado)
    if apartado.salida_pendiente and not _solo_rollos_completos(apartado.items):
        raise HTTPException(status_code=400, detail="Esta cotización no tiene nada que producir: se le da salida desde Apartados.")
    # Un rollo completo también pasa por Planta (alistan el rollo); las
    # creadas antes de esto quedaban "por dar salida" sin poder enviarse.
    apartado.salida_pendiente = False
    # Se revisa como ya enviada: pasa adelante de las que siguen en "Apartado"
    # aunque sean más antiguas. Si no se puede, no se guarda nada (sin commit).
    apartado.estado = EstadoApartado.ENVIADO_A_PRODUCCION
    apartado.fecha_enviado_a_produccion = datetime.now(timezone.utc)
    db.flush()
    # Si lo que falta ya viene en camino hacia la bodega, se puede enviar:
    # Planta la produce cuando llegue.
    _, sin_camino = faltantes_que_no_vienen(db, [apartado])
    if sin_camino.get(apartado.id):
        raise HTTPException(
            status_code=400,
            detail=f"Esperando material: {'; '.join(sin_camino[apartado.id])}. Se podrá enviar a producción cuando "
            "le des ingreso a ese material o cuando ya venga en camino (traslado despachado o importación).",
        )
    apartado.estado = EstadoApartado.ENVIADO_A_PRODUCCION
    apartado.enviado_a_produccion_por = usuario.correo
    apartado.fecha_enviado_a_produccion = datetime.now(timezone.utc)
    return apartado


def quitar_de_produccion(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    """Se envió a producción por error (o hay que cambiarla): vuelve a
    "Apartado" con su material reservado, mientras Planta no haya producido
    nada de ella."""
    from app.models.produccion import Produccion

    apartado = apartado_de_mi_bodega(db, apartado_id, usuario)
    db.refresh(apartado, with_for_update=True)
    if apartado.estado not in (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION):
        raise HTTPException(status_code=400, detail="Esta cotización no está enviada a producción.")
    ids = [it.id for it in apartado.items]
    producido = any((it.metros_consumidos or 0) > 0.005 or (it.laminas_convertidas or 0) > 0.005 for it in apartado.items) or (
        bool(ids) and db.query(Produccion.id).filter(Produccion.apartado_item_id.in_(ids)).first() is not None)
    if producido:
        raise HTTPException(
            status_code=400,
            detail="Planta ya registró producción de esta cotización: no se puede quitar de producción. "
            "Si hay que cambiarla, Admin Inventario la puede editar.",
        )
    apartado.estado = EstadoApartado.APARTADO
    apartado.enviado_a_produccion_por = ""
    apartado.fecha_enviado_a_produccion = None
    nota = f"Quitada de producción por {usuario.correo}."
    apartado.observaciones = f"{apartado.observaciones} · {nota}" if apartado.observaciones else nota
    return apartado


def marcar_produccion_terminada(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    apartado = (
        db.query(Apartado)
        .filter(Apartado.id == apartado_id, Apartado.bodega_id == usuario.bodega_id)
        .with_for_update()
        .first()
    )
    if apartado is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Apartado no encontrado.")
    if apartado.estado not in (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION):
        raise HTTPException(status_code=400, detail="Este apartado no está en producción.")

    # Las líneas de rollo completo no pasan por Planta (salen desde Apartados).
    items_rollo = [item for item in apartado.items if item.modalidad == ModalidadApartado.POR_ROLLO and not item.rollo_id]
    # Las tiras de desarrollo 40 que se convierten en caballetes las descuenta la conversión.
    items_stock = [item for item in apartado.items if item.modalidad == ModalidadApartado.POR_STOCK
                   and not item.stock_descontado and not item.convertir_en]
    rollos_completos_sin_salida = [item for item in apartado.items if item.rollo_id and not _linea_completa(item)]

    # POR_ROLLO: EXACTAMENTE la misma validación que ya existía (si nunca se
    # registró producción para ningún ítem de rollo, se rechaza) -- solo que
    # ahora se aplica al subconjunto `items_rollo` en vez de a todo
    # `apartado.items`, para no interferir con los ítems de stock del mismo
    # apartado. Para un apartado 100% rollo, items_rollo == apartado.items:
    # comportamiento idéntico al actual. Nunca llama registrar_produccion():
    # ese registro ya ocurrió antes, en un POST /produccion aparte, en su
    # propia transacción ya confirmada -- aquí solo se lee esa relación.
    if items_rollo and not any(item.producciones for item in items_rollo):
        raise HTTPException(
            status_code=400,
            detail="Todavía no se ha registrado ninguna producción para este apartado. "
            "Usa \"Iniciar producción\" y registra los metros consumidos y el responsable antes de marcarla como terminada.",
        )

    # POR_STOCK -- FASE 1: validar TODOS los productos (agrupados por
    # producto_id, por si el mismo producto aparece en más de un ítem) antes
    # de descontar nada, para que un fallo en cualquiera de ellos no deje
    # descuentos parciales de los demás.
    # Las líneas "sí está en la bodega" (hay_fisico) no descuentan: no cuentan aquí.
    cantidad_por_producto: dict[int, float] = {item.producto_id: 0 for item in items_stock}
    for item in items_stock:
        if not item.hay_fisico:
            cantidad_por_producto[item.producto_id] += item.cantidad

    productos_bloqueados: dict[int, Producto] = {}
    for producto_id, cantidad_total in cantidad_por_producto.items():
        producto = (
            db.query(Producto)
            .filter(Producto.id == producto_id, Producto.bodega_id == apartado.bodega_id)
            .with_for_update()
            .first()
        )
        if producto is None:
            raise HTTPException(status_code=404, detail=f"Producto {producto_id} no encontrado.")
        if cantidad_total > 0 and cantidad_total > producto.stock:
            raise HTTPException(
                status_code=400,
                detail=f"Stock insuficiente de '{producto.codigo}' para completar este apartado.",
            )
        productos_bloqueados[producto_id] = producto

    # FASE 2: todas las validaciones ya pasaron -- ahora sí, descontar y
    # registrar Kardex. Nunca toca Rollo, nunca llama registrar_produccion().
    ahora = datetime.now(timezone.utc)
    for item in items_stock:
        producto = productos_bloqueados[item.producto_id]
        if item.hay_fisico:
            sacar_sin_existencia(db, apartado=apartado, item=item, producto=producto, usuario=usuario,
                                 quien="Planta", origen="fin_produccion", fecha=ahora)
            continue
        # Producto.stock es Numeric (Decimal en tiempo de ejecucion) mientras
        # que ApartadoItem.cantidad es Float -- no se pueden restar
        # directamente (TypeError). Mismo patron de conversion que ya usa
        # movimientos.py._decimal() para esta misma combinacion de tipos.
        sacar_de_segunda(producto, item.cantidad, item.de_segunda)
        producto.stock -= Decimal(str(item.cantidad))
        item.stock_descontado = True
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.SALIDA, motivo="apartado_stock", de_segunda=item.de_segunda,
            producto_codigo=producto.codigo, producto_descripcion=producto.descripcion,
            bodega_origen_id=apartado.bodega_id, bodega_destino_id=None,
            cantidad=item.cantidad, usuario=usuario.correo,
            observaciones=f"Apartado {apartado.numero_cotizacion}.", cotizacion=apartado.numero_cotizacion,
            empresa=producto.empresa or "",  # la que vende (en una venta entre empresas el código está en las dos)
        ))
        registrar_prestamo(db, apartado=apartado, empresa_material=producto.empresa, tipo=PRODUCTO, codigo=producto.codigo,
                           descripcion=producto.descripcion, cantidad=item.cantidad, usuario=usuario,
                           origen="fin_produccion", fecha=ahora)
        pasar_producto_a_compradora(db, apartado=apartado, producto=producto, cantidad=item.cantidad, usuario=usuario, fecha=ahora)

    if rollos_completos_sin_salida:
        # Planta terminó, pero falta darle salida al rollo completo: la
        # cotización sigue activa (el rollo sigue apartado) y pasa a
        # "Pendientes por dar salida"; al darle salida queda Entregada.
        apartado.salida_pendiente = True
        apartado.estado = EstadoApartado.EN_PRODUCCION
        return apartado

    # Al pasar el estado, los metros/cantidades reservados no consumidos de
    # este apartado dejan de contar en `metros_reservados_codigo`/
    # `cantidad_reservada_producto` y vuelven a disponibles automáticamente.
    apartado.estado = EstadoApartado.PRODUCCION_TERMINADA
    cerrar_orden_interna_si_terminó(apartado)
    return _unir_a_la_parte_terminada(db, apartado, usuario)


def _unir_a_la_parte_terminada(db: Session, apartado: Apartado, usuario: Usuario) -> Apartado:
    """Si esta bodega ya tenía terminada otra parte de la misma cotización
    (ej. Ricaurte terminó lo suyo de la 4049 y después le pasaron una línea
    que salía de Santander), lo recién terminado se une a esa parte: queda una
    sola 4049 en "Pendientes por dar salida" y la parte que se unió, ya
    vacía, se borra (no es una cotización anulada). Devuelve la que queda."""
    if apartado.estado != EstadoApartado.PRODUCCION_TERMINADA or apartado.orden_interna or apartado.traslado_a:
        return apartado
    anterior = (
        db.query(Apartado)
        .filter(Apartado.bodega_id == apartado.bodega_id, Apartado.numero_cotizacion == apartado.numero_cotizacion,
                Apartado.empresa == apartado.empresa, Apartado.estado == EstadoApartado.PRODUCCION_TERMINADA,
                Apartado.id != apartado.id, Apartado.orden_interna.is_(False), Apartado.traslado_a == "")
        .order_by(Apartado.id)
        .with_for_update()
        .first()
    )
    if anterior is None:
        return apartado
    _pasar_lineas_y_anular(db, anterior, apartado, usuario)
    db.delete(apartado)
    db.flush()
    return anterior


def _conversion_de_tiras(db: Session, linea, orden_interna: bool) -> str:
    """Línea de stock de una orden interna que convierte tiras de lámina lisa
    desarrollo 40 en caballetes ("caballete"); "" en cualquier otra."""
    from app.services.seccionados import DESARROLLO_40
    if not orden_interna or getattr(linea, "convertir_en", "") != "caballete":
        return ""
    producto = db.get(Producto, linea.producto_id) if linea.producto_id else None
    if producto is None or producto.tipo_producto != DESARROLLO_40:
        raise HTTPException(status_code=400, detail="En la orden interna solo se convierten en caballetes las tiras de lámina lisa desarrollo 40 (código LD40...).")
    return "caballete"


def cerrar_orden_interna_si_terminó(apartado: Apartado) -> None:
    """Una orden interna no tiene "Salida" (lo producido ya está en el
    stock): con la producción terminada y la lámina lisa ya convertida, se
    cierra sola."""
    # Una orden que solo convierte tiras (no produce nada) se cierra al terminar de convertir.
    solo_conversion = not any(item.modalidad == ModalidadApartado.POR_ROLLO for item in apartado.items)
    estados = ((EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION, EstadoApartado.PRODUCCION_TERMINADA)
               if solo_conversion else (EstadoApartado.PRODUCCION_TERMINADA,))
    if (apartado.orden_interna and apartado.estado in estados
            and not any(item.laminas_por_convertir > 0.005 for item in apartado.items)):
        apartado.estado = EstadoApartado.ENTREGADO
        apartado.fecha_entregado = datetime.now(timezone.utc)


def confirmar_separacion_stock(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    """Confirma que el stock (ítems POR_STOCK) de esta cotización ya fue
    separado físicamente -- requisito para poder registrar la producción de
    sus ítems POR_ROLLO (ver `registrar_produccion._apartado_item_para_produccion`).
    Se guarda a nivel de Apartado, no por ítem: los ítems se crean todos
    juntos al crear el apartado y la confirmación es una sola acción."""
    apartado = apartado_de_mi_bodega(db, apartado_id, usuario)
    if not any(item.modalidad == ModalidadApartado.POR_STOCK for item in apartado.items):
        raise HTTPException(status_code=400, detail="Este apartado no tiene ítems de stock por separar.")
    apartado.stock_separado_confirmado = True
    apartado.stock_separado_por = usuario.correo
    apartado.stock_separado_en = datetime.now(timezone.utc)
    return apartado


def marcar_entregado(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    """La encargada de la bodega da la "Salida": el pedido ya salió de la
    bodega y se entregó al cliente. No mueve inventario -- los metros del
    rollo se descuentan al registrar cada producción y el stock al marcar la
    producción terminada; esto solo cierra la cotización."""
    apartado = apartado_de_mi_bodega(db, apartado_id, usuario)
    if apartado.estado != EstadoApartado.PRODUCCION_TERMINADA:
        raise HTTPException(status_code=400, detail="Este apartado todavía no tiene la producción terminada.")
    exigir_despacho_autorizado(db, apartado)
    if apartado.orden_interna:
        raise HTTPException(status_code=400, detail="Una orden interna no tiene salida: se cierra sola cuando se conviertan sus láminas lisas.")
    if apartado.envio_estado == ENVIO_EN_CAMINO:
        raise HTTPException(status_code=400, detail=f"Va en camino a {apartado.envio_destino_nombre}: la Salida la da {apartado.envio_destino_nombre} cuando lo reciba.")
    _exigir_que_haya_llegado(apartado)
    apartado.estado = EstadoApartado.ENTREGADO
    apartado.fecha_entregado = datetime.now(timezone.utc)
    return apartado


# --- Lo producido en una bodega que se entrega en otra ---------------------
ENVIO_EN_CAMINO = "en_camino"
ENVIO_RECIBIDO = "recibido"


def enviar_parte_a_bodega(db: Session, apartado_id: int, *, bodega_destino_id: int, transporta: str,
                          observaciones: str, usuario: Usuario) -> Apartado:
    """La bodega que produjo esta parte la manda a otra bodega, que es la que
    la entrega al cliente. Queda "en camino" (aquí ya no se le puede dar
    Salida) hasta que la otra bodega la reciba. No mueve inventario: lo
    producido ya está ligado a la cotización y el stock ya se descontó al
    terminar la producción."""
    apartado = apartado_de_mi_bodega(db, apartado_id, usuario)
    if apartado.estado != EstadoApartado.PRODUCCION_TERMINADA:
        raise HTTPException(status_code=400, detail="Solo se envía a otra bodega cuando la producción ya está terminada.")
    if apartado.orden_interna or apartado.traslado_a:
        raise HTTPException(status_code=400, detail="Una orden interna o un traslado a San Gil no se envía a otra bodega.")
    if apartado.maquila:
        raise HTTPException(status_code=400, detail="Una maquila se entrega en la bodega donde el cliente dejó su material.")
    if any(item.rollo_id for item in apartado.items):
        raise HTTPException(status_code=400, detail="Esta parte lleva un rollo completo: el rollo se traslada como rollo (pedir traslado), no así.")
    if apartado.envio_estado == ENVIO_EN_CAMINO:
        raise HTTPException(status_code=400, detail=f"Ya va en camino a {apartado.envio_destino_nombre}.")
    if bodega_destino_id == apartado.bodega_id:
        raise HTTPException(status_code=400, detail="Escoge otra bodega: ya está en esta.")
    destino = db.get(Bodega, bodega_destino_id)
    if destino is None:
        raise HTTPException(status_code=400, detail="Esa bodega no existe.")
    ahora = datetime.now(timezone.utc)
    parte_destino = _parte_en_la_bodega(db, apartado, destino.id)
    if parte_destino is not None:
        # La cotización ya tiene su parte allá: lo producido pasa a esa parte
        # como líneas "en camino" (una sola cotización, nunca dos filas).
        transporta = " ".join((transporta or "").split())[:150]
        nota = (f"Llegará de {apartado.bodega_nombre}: lo produjo allá y lo envió el {ahora:%Y-%m-%d} {usuario.correo}"
                + (f" (lleva: {transporta})" if transporta else "")
                + (f". {observaciones.strip()}" if observaciones.strip() else "") + ".")
        return _pasar_lo_producido(db, apartado, parte_destino, usuario, en_camino=True, nota=nota)
    apartado.envio_estado = ENVIO_EN_CAMINO
    apartado.envio_destino_bodega_id = destino.id
    apartado.envio_origen_bodega_id = apartado.bodega_id
    apartado.envio_transporta = " ".join((transporta or "").split())[:150]
    apartado.envio_enviado_por = usuario.correo
    apartado.envio_fecha_envio = ahora
    apartado.envio_recibido_por, apartado.envio_fecha_recibido = "", None
    nota = (f"Enviada de {apartado.bodega_nombre} a {destino.nombre} el {ahora:%Y-%m-%d} por {usuario.correo}"
            + (f" (lleva: {apartado.envio_transporta})" if apartado.envio_transporta else "")
            + (f". {observaciones.strip()}" if observaciones.strip() else "") + ".")
    apartado.observaciones = (f"{apartado.observaciones} · " if apartado.observaciones else "") + nota
    db.flush()
    return apartado


def envios_en_camino_a(db: Session, usuario: Usuario) -> list[Apartado]:
    """Lo que viene en camino a la bodega de quien pregunta (Admin Inventario: todo):
    partes enviadas y líneas en camino dentro de una cotización de la bodega."""
    consulta = db.query(Apartado).filter(Apartado.envio_estado == ENVIO_EN_CAMINO,
                                         Apartado.estado == EstadoApartado.PRODUCCION_TERMINADA)
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO:
        consulta = consulta.filter(Apartado.envio_destino_bodega_id == usuario.bodega_id)
    partes = consulta.order_by(Apartado.envio_fecha_envio).all()
    con_lineas = db.query(Apartado).filter(
        Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
        Apartado.items.any(ApartadoItem.en_camino.is_(True)))
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO:
        con_lineas = con_lineas.filter(Apartado.bodega_id == usuario.bodega_id)
    vistos = {a.id for a in partes}
    return partes + [a for a in con_lineas.order_by(Apartado.id).all() if a.id not in vistos]


def _parte_en_la_bodega(db: Session, apartado: Apartado, bodega_id: int) -> Apartado | None:
    """La parte activa de la misma cotización en esa bodega (la que entrega)."""
    return (
        db.query(Apartado)
        .filter(Apartado.bodega_id == bodega_id, Apartado.numero_cotizacion == apartado.numero_cotizacion,
                Apartado.empresa == apartado.empresa, Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                Apartado.id != apartado.id, Apartado.orden_interna.is_(False), Apartado.traslado_a == "",
                Apartado.envio_estado != ENVIO_EN_CAMINO)
        .order_by(Apartado.id)
        .with_for_update()
        .first()
    )


def _pasar_lo_producido(db: Session, origen: Apartado, destino: Apartado, usuario: Usuario, *,
                        en_camino: bool, nota: str) -> Apartado:
    """Las líneas ya producidas de `origen` (otra bodega) pasan a `destino`,
    la parte de la misma cotización en la bodega que entrega. Ya están listas:
    no apartan nada allá (lo que les faltara queda en lo que se consumió) y no
    van a Planta. `origen` se borra, como al unir partes terminadas."""
    for item in origen.items:
        item.producida_en_id = item.producida_en_id or origen.bodega_id
        item.en_camino = en_camino
        if item.modalidad == ModalidadApartado.POR_ROLLO and item.metros_requeridos is not None:
            item.metros_requeridos = round(item.metros_consumidos or 0, 2)
    # Ya terminada: su stock ya se separó y se descontó.
    origen.stock_separado_confirmado = True
    _pasar_lineas_y_anular(db, destino, origen, usuario)
    destino.observaciones = f"{destino.observaciones}\n{nota}".strip() if destino.observaciones else nota
    db.delete(origen)
    db.flush()
    db.refresh(destino)
    return destino


def _exigir_que_haya_llegado(apartado: Apartado) -> None:
    pendientes = sorted({item.producida_en_nombre for item in apartado.items if item.en_camino})
    if pendientes:
        raise HTTPException(status_code=400, detail=f"Todavía viene en camino lo que se produjo en {', '.join(pendientes)}: "
                                                    "dale «Recibir» cuando llegue y después la Salida.")


def recibir_envio(db: Session, apartado_id: int, usuario: Usuario) -> Apartado:
    """La bodega destino confirma que llegó: la parte pasa a ser de esta bodega,
    que ya le puede dar la Salida al cliente."""
    apartado = db.query(Apartado).filter(Apartado.id == apartado_id).with_for_update().populate_existing().first()
    if apartado is not None and apartado.envio_estado != ENVIO_EN_CAMINO and any(it.en_camino for it in apartado.items):
        # Líneas producidas en otra bodega dentro de la cotización de esta bodega.
        if usuario.rol != RolUsuario.ADMIN_INVENTARIO and apartado.bodega_id != usuario.bodega_id:
            raise HTTPException(status_code=403, detail="Eso va para otra bodega.")
        origenes = sorted({it.producida_en_nombre for it in apartado.items if it.en_camino})
        for item in apartado.items:
            item.en_camino = False
        ahora = datetime.now(timezone.utc)
        nota = f"Llegó lo producido en {', '.join(origenes)}: lo recibió {usuario.correo} el {ahora:%Y-%m-%d}."
        apartado.observaciones = f"{apartado.observaciones}\n{nota}".strip() if apartado.observaciones else nota
        db.flush()
        return apartado
    if apartado is None or apartado.envio_estado != ENVIO_EN_CAMINO:
        raise HTTPException(status_code=404, detail="Ese envío ya no está en camino. Recarga la lista.")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and apartado.envio_destino_bodega_id != usuario.bodega_id:
        raise HTTPException(status_code=403, detail="Ese envío va para otra bodega.")
    ahora = datetime.now(timezone.utc)
    origen = apartado.bodega_nombre
    apartado.bodega_id = apartado.envio_destino_bodega_id
    apartado.envio_estado = ENVIO_RECIBIDO
    apartado.envio_recibido_por = usuario.correo
    apartado.envio_fecha_recibido = ahora
    db.flush()
    db.refresh(apartado)
    apartado.observaciones = (f"{apartado.observaciones} · " if apartado.observaciones else "") + (
        f"Recibida en {apartado.bodega_nombre} (desde {origen}) el {ahora:%Y-%m-%d} por {usuario.correo}.")
    db.flush()
    # Si la cotización ya tiene su parte en esta bodega, se une a ella: una sola cotización.
    parte = _parte_en_la_bodega(db, apartado, apartado.bodega_id)
    if parte is not None:
        nota = f"Llegó lo producido en {origen}: lo recibió {usuario.correo} el {ahora:%Y-%m-%d}."
        for item in apartado.items:
            item.producida_en_id = item.producida_en_id or apartado.envio_origen_bodega_id
        return _pasar_lo_producido(db, apartado, parte, usuario, en_camino=False, nota=nota)
    return apartado
