from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, literal, or_
from sqlalchemy.orm import Session

from pydantic import BaseModel

from app.api.deps import get_db, requiere_rol, usuario_actual
from app.api.routes.rollos import asignar_peso_actual, filtro_empresa
from app.models.apartado import Apartado, ApartadoItem, ModalidadApartado
from app.models.bodega import Bodega
from app.models.equivalencias import TablaEspesorEquivalencia
from app.models.nota_producto import NotaProducto
from app.models.producto import Producto
from app.models.rollo import EstadoRollo, Rollo
from app.models.solicitud import ESTADOS_TRASLADO_EN_CURSO, EstadoSolicitud, Solicitud
from app.models.usuario import RolUsuario, Usuario
from app.schemas.admin_inventario import ComparativoInventarioResponse, FilaComparativoResponse
from app.schemas.rollos import RolloResponse
from app.services.apartados import EMPRESA_DE_LINEA, ESTADOS_RESERVA_ACTIVA, de_la_empresa
from app.services.empresas import AMBAS_EMPRESAS, EMPRESAS_CONOCIDAS
from app.services.clasificacion import formatear_calibre
from app.services import codigo_provisional as srv_codigo
from app.services.revisar_codigo import responder_fuiste_tu, revisar_codigo as srv_revisar_codigo
from app.services import transferencias as srv_transferencias
from app.services.merma_rollo import asignar_merma_y_sobrante

# Todo este router es de solo lectura, por eso VENDEDOR también entra: es su
# única vista del inventario (todas las sedes). Si se agrega aquí un endpoint
# de escritura, debe restringirse solo a ADMIN_INVENTARIO en el endpoint.
router = APIRouter(
    prefix="/admin-inventario", tags=["Admin Inventario"],
    dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.VENDEDOR))],
)


def _agregar_apartados(filas: list[FilaComparativoResponse], reservas: dict[tuple[str, int], float]) -> None:
    """Descuenta lo apartado de cada código en cada sede: la tabla muestra
    lo físico, lo apartado y lo que de verdad queda libre para vender. Un
    código apartado sin material en la sede (viene en camino) también
    aparece, con 0 físico y el libre en negativo -- igual que en el Excel."""
    por_codigo = {fila.codigo: fila for fila in filas}
    for (codigo, bodega_id), reservado in reservas.items():
        if not reservado or not codigo:
            continue
        fila = por_codigo.get(codigo)
        if fila is None:
            fila = FilaComparativoResponse(codigo=codigo, descripcion="", por_bodega={}, total=0.0)
            filas.append(fila)
            por_codigo[codigo] = fila
        fila.por_bodega.setdefault(bodega_id, 0.0)
    filas.sort(key=lambda f: f.codigo)
    for fila in filas:
        for bodega_id, fisico in fila.por_bodega.items():
            reservado = round(reservas.get((fila.codigo, bodega_id), 0), 2)
            if reservado:
                fila.reservado_por_bodega[bodega_id] = reservado
            fila.libre_por_bodega[bodega_id] = round(fisico - reservado, 2)
        fila.reservado_total = round(sum(fila.reservado_por_bodega.values()), 2)
        fila.libre_total = round(fila.total - fila.reservado_total, 2)


def _consulta_reservas_rollos(db: Session, *columnas):
    return (
        db.query(*columnas, func.sum(ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos))
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.modalidad == ModalidadApartado.POR_ROLLO)
        .group_by(*columnas)
    )


def _reservas_rollos(db: Session, empresa: str = "") -> dict[tuple[str, int], float]:
    """Metros apartados por (código, sede). Con filtro de empresa, solo lo
    que se apartó de esa empresa (la de la que sale el material de cada línea)."""
    consulta = _consulta_reservas_rollos(db, ApartadoItem.codigo_interno, Apartado.bodega_id)
    if empresa:
        consulta = consulta.filter(de_la_empresa(filtro_empresa(empresa)))
    return {(codigo, bodega_id): max(float(total or 0), 0) for codigo, bodega_id, total in consulta.all()}


def _agregar_por_empresa(db: Session, filas: list[FilaComparativoResponse]) -> dict[str, dict[str, float]]:
    """Metros de cada empresa por código (físico de sus rollos en sedes,
    apartado de las cotizaciones de esa empresa, libre) y el total de la compañía."""
    fisico = (
        db.query(Rollo.codigo_interno, Rollo.empresa, func.sum(Rollo.metros_disponibles))
        # El material de clientes (maquila) no es inventario nuestro.
        .filter(Rollo.bodega_id.isnot(None), Rollo.metros_disponibles > 0, Rollo.maquila_apartado_id.is_(None))
        .group_by(Rollo.codigo_interno, Rollo.empresa)
        .all()
    )
    reservado = _consulta_reservas_rollos(db, ApartadoItem.codigo_interno, EMPRESA_DE_LINEA).all()
    por_codigo: dict[str, dict[str, dict[str, float]]] = {}
    for codigo, sigla, metros in fisico:
        datos = por_codigo.setdefault(codigo, {}).setdefault(sigla or "", {"fisico": 0.0, "reservado": 0.0})
        datos["fisico"] += float(metros or 0)
    for codigo, sigla, metros in reservado:
        # Lo de "las dos empresas" cuenta como apartado en las dos (no se sabe
        # todavía de cuál sale).
        for una in (EMPRESAS_CONOCIDAS if sigla == AMBAS_EMPRESAS else (sigla or "",)):
            datos = por_codigo.setdefault(codigo, {}).setdefault(una, {"fisico": 0.0, "reservado": 0.0})
            datos["reservado"] += max(float(metros or 0), 0)
    totales: dict[str, dict[str, float]] = {}
    for fila in filas:
        for sigla, datos in por_codigo.get(fila.codigo, {}).items():
            libre = datos["fisico"] - datos["reservado"]
            fila.por_empresa[sigla] = {"fisico": round(datos["fisico"], 2), "reservado": round(datos["reservado"], 2),
                                       "libre": round(libre, 2)}
            total = totales.setdefault(sigla, {"fisico": 0.0, "reservado": 0.0, "libre": 0.0})
            total["fisico"] += datos["fisico"]; total["reservado"] += datos["reservado"]; total["libre"] += libre
    return {sigla: {k: round(v, 2) for k, v in t.items()} for sigla, t in totales.items()}


def _reservas_productos(db: Session, empresa: str = "") -> dict[tuple[str, int], float]:
    """Unidades apartadas por (código, sede). Con filtro de empresa, solo las
    de los productos de esa empresa (antes se restaba lo apartado de las dos
    y la empresa filtrada se veía con menos libre del que tenía)."""
    filtro = [Producto.empresa == filtro_empresa(empresa)] if empresa else []
    filas = (
        db.query(Producto.codigo, Apartado.bodega_id, func.sum(ApartadoItem.cantidad))
        .join(ApartadoItem, ApartadoItem.producto_id == Producto.id)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
                ApartadoItem.stock_descontado.is_(False), ApartadoItem.hay_fisico.is_(False), *filtro)
        .group_by(Producto.codigo, Apartado.bodega_id)
        .all()
    )
    return {(codigo, bodega_id): float(total or 0) for codigo, bodega_id, total in filas}


def _agregar_por_empresa_productos(db: Session, filas: list[FilaComparativoResponse], empresa: str = "") -> None:
    """Stock de cada empresa por código (en cada sede y en total) y lo
    apartado de sus productos: el mismo código existe en Arquitejas y en
    Asia, y la tarjeta muestra cuánto es de cada una."""
    filtro = [Producto.empresa == filtro_empresa(empresa)] if empresa else []
    fisico = (
        db.query(Producto.codigo, Producto.bodega_id, Producto.empresa, func.sum(Producto.stock))
        .filter(Producto.bodega_id.isnot(None), Producto.familia != "Rollos de acero", *filtro)
        .group_by(Producto.codigo, Producto.bodega_id, Producto.empresa)
        .all()
    )
    reservado = (
        db.query(Producto.codigo, Producto.empresa, func.sum(ApartadoItem.cantidad))
        .join(ApartadoItem, ApartadoItem.producto_id == Producto.id)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
                ApartadoItem.stock_descontado.is_(False), ApartadoItem.hay_fisico.is_(False), *filtro)
        .group_by(Producto.codigo, Producto.empresa)
        .all()
    )
    por_codigo = {fila.codigo: fila for fila in filas}
    for codigo, bodega_id, sigla, stock in fisico:
        fila = por_codigo.get(codigo)
        if fila is None:
            continue
        sigla = sigla or ""
        cantidad = round(float(stock or 0), 2)
        fila.por_bodega_empresa.setdefault(bodega_id, {})[sigla] = cantidad
        datos = fila.por_empresa.setdefault(sigla, {"fisico": 0.0, "reservado": 0.0, "libre": 0.0})
        datos["fisico"] = round(datos["fisico"] + cantidad, 2)
    for codigo, sigla, cantidad in reservado:
        fila = por_codigo.get(codigo)
        if fila is None:
            continue
        datos = fila.por_empresa.setdefault(sigla or "", {"fisico": 0.0, "reservado": 0.0, "libre": 0.0})
        datos["reservado"] = round(datos["reservado"] + float(cantidad or 0), 2)
    for fila in filas:
        for datos in fila.por_empresa.values():
            datos["libre"] = round(datos["fisico"] - datos["reservado"], 2)


def _pivotear(filas, *, con_color: bool, con_peso: bool = False, con_familia: bool = False) -> list[FilaComparativoResponse]:
    """`con_color=True` para rollos (pinta la fila por color_material en el
    frontend); productos no tienen ese concepto, solo llevan calibre.
    `con_peso=True` también agrega peso ACTUAL (toneladas, según metros
    disponibles hoy -- no el peso neto de ingreso) y cantidad de rollos por
    bodega -- solo aplica a rollos, un producto no se cuenta por unidad
    física. `con_familia=True` (solo productos) agrega la familia para
    resolver su unidad de medida en el frontend. `con_peso` y `con_familia`
    nunca se usan juntos, así que ambos reutilizan la posición 8 de `fila`."""
    agrupado: dict[str, dict] = {}
    for fila in filas:
        codigo, descripcion, bodega_id, total, extra, calibre, peso, cantidad_rollos = fila[:8]
        familia = fila[8] if con_familia else ""
        referencia, tipo_producto, metros_por_unidad = fila[9:12] if con_familia else ("", "", None)
        sin_peso_actual = fila[8] if con_peso else 0
        entrada = agrupado.setdefault(
            codigo, {"descripcion": "", "color_material": "", "calibre": "", "familia": "", "referencia": "", "tipo_producto": "",
                     "metros_por_unidad": None, "por_bodega": {}, "total": 0.0,
                     "peso_actual_por_bodega": {}, "peso_actual_total": 0.0, "rollos_sin_peso_actual": 0,
                     "cantidad_por_bodega": {}, "cantidad_total": 0}
        )
        cantidad = round(float(total or 0), 2)
        entrada["por_bodega"][bodega_id] = cantidad
        entrada["total"] = round(entrada["total"] + cantidad, 2)
        if descripcion and not entrada["descripcion"]:
            entrada["descripcion"] = descripcion
        if con_color and extra and not entrada["color_material"]:
            entrada["color_material"] = extra
        if calibre and not entrada["calibre"]:
            # Rollos: número (0.2 -> "0,20"). Productos: ya es texto ("31 - (0,25)").
            entrada["calibre"] = formatear_calibre(calibre) if isinstance(calibre, (int, float)) else str(calibre)
        if familia and not entrada["familia"]:
            entrada["familia"] = familia
        if referencia and not entrada["referencia"]:
            entrada["referencia"] = referencia
        if tipo_producto and not entrada["tipo_producto"]:
            entrada["tipo_producto"] = tipo_producto
        if metros_por_unidad is not None and entrada["metros_por_unidad"] is None:
            entrada["metros_por_unidad"] = float(metros_por_unidad)
        if con_peso:
            peso_valor = round(float(peso or 0), 2)
            entrada["peso_actual_por_bodega"][bodega_id] = peso_valor
            entrada["peso_actual_total"] = round(entrada["peso_actual_total"] + peso_valor, 2)
            entrada["rollos_sin_peso_actual"] += int(sin_peso_actual or 0)
            entrada["cantidad_por_bodega"][bodega_id] = int(cantidad_rollos or 0)
            entrada["cantidad_total"] += int(cantidad_rollos or 0)
    return [
        FilaComparativoResponse(codigo=codigo, descripcion=datos["descripcion"],
                                 color_material=datos["color_material"], calibre=datos["calibre"],
                                 familia=datos["familia"], referencia=datos["referencia"],
                                 tipo_producto=datos["tipo_producto"], metros_por_unidad=datos["metros_por_unidad"],
                                 por_bodega=datos["por_bodega"], total=datos["total"],
                                 peso_actual_por_bodega=datos["peso_actual_por_bodega"], peso_actual_total=datos["peso_actual_total"],
                                 rollos_sin_peso_actual=datos["rollos_sin_peso_actual"],
                                 cantidad_por_bodega=datos["cantidad_por_bodega"], cantidad_total=datos["cantidad_total"])
        for codigo, datos in sorted(agrupado.items())
    ]


def _agregar_en_camino(db: Session, filas: dict[str, FilaComparativoResponse], bodegas: list[Bodega], empresa: str) -> None:
    """Productos despachados de una sede a otra que todavía no reciben: ya
    salieron del stock de origen, y la celda de origen dice a dónde van."""
    nombres = {b.id: b.nombre for b in bodegas}
    viajes: dict[tuple[str, int], dict[int, float]] = {}
    consulta = db.query(Solicitud.producto_codigo, Solicitud.bodega_propietaria_id, Solicitud.bodega_solicitante_id,
                        Solicitud.cantidad).filter(Solicitud.estado == EstadoSolicitud.DESPACHADA, Solicitud.rollo_id.is_(None))
    if empresa:
        consulta = consulta.filter(Solicitud.empresa == filtro_empresa(empresa))
    for codigo, origen, destino, cantidad in consulta:
        if codigo in filas:
            destinos = viajes.setdefault((codigo, origen), {})
            destinos[destino] = destinos.get(destino, 0.0) + float(cantidad or 0)
    for (codigo, origen), destinos in viajes.items():
        filas[codigo].en_camino_por_bodega[origen] = ", ".join(
            f"{round(c, 2):g} a {nombres.get(d, 'otra bodega')}" for d, c in destinos.items())


@router.get("/comparativo", response_model=ComparativoInventarioResponse)
def comparativo_inventario(empresa: str = "", db: Session = Depends(get_db)) -> dict:
    """Compara el inventario de todas las sedes en un solo lugar. Solo
    lectura (SELECT + GROUP BY) — no reasigna la propiedad de ningún rollo
    ni producto. Admin Inventario nunca aparece: su propio material sin
    asignar (bodega_id IS NULL) se consulta en /rollos e
    /inventario/productos, no aquí. `empresa` (sigla o "sin_empresa")
    filtra rollos y productos (cada producto lleva su empresa)."""
    bodegas = db.query(Bodega).order_by(Bodega.nombre).all()

    # Peso ACTUAL por rollo (no el peso neto de ingreso): metros disponibles
    # hoy / mt_por_ton del espesor real. Si el calibre del rollo no está en
    # la tabla de equivalencias, mt_por_ton sale NULL del LEFT JOIN y ese
    # rollo queda fuera del SUM (SUM ignora NULL) -- se cuenta aparte en
    # sin_peso_actual_expr para poder avisarlo en el frontend, en vez de
    # subestimar el peso total en silencio.
    peso_actual_expr = case(
        (TablaEspesorEquivalencia.mt_por_ton > 0, Rollo.metros_disponibles / TablaEspesorEquivalencia.mt_por_ton),
        else_=None,
    )
    sin_peso_actual_expr = case(
        (or_(TablaEspesorEquivalencia.mt_por_ton.is_(None), TablaEspesorEquivalencia.mt_por_ton <= 0), 1),
        else_=0,
    )

    consulta_rollos = (
        db.query(
            Rollo.codigo_interno, func.max(Rollo.descripcion), Rollo.bodega_id, func.sum(Rollo.metros_disponibles),
            func.max(Rollo.color_material), func.max(Rollo.calibre), func.sum(peso_actual_expr), func.count(Rollo.id),
            func.sum(sin_peso_actual_expr),
        )
        .outerjoin(TablaEspesorEquivalencia, TablaEspesorEquivalencia.espesor == Rollo.calibre)
        # Solo rollos con material: un agotado inflaba la cantidad de rollos por
        # bodega que ven los vendedores y los avisos de calibre sin equivalencia.
        .filter(Rollo.bodega_id.isnot(None), Rollo.metros_disponibles > 0)
    )
    if empresa:
        consulta_rollos = consulta_rollos.filter(Rollo.empresa == filtro_empresa(empresa))
    filas_rollos = consulta_rollos.group_by(Rollo.codigo_interno, Rollo.bodega_id).all()

    consulta_faltantes = (
        db.query(Rollo.calibre).distinct()
        .outerjoin(TablaEspesorEquivalencia, TablaEspesorEquivalencia.espesor == Rollo.calibre)
        .filter(Rollo.bodega_id.isnot(None), Rollo.metros_disponibles > 0,
                or_(TablaEspesorEquivalencia.mt_por_ton.is_(None), TablaEspesorEquivalencia.mt_por_ton <= 0))
    )
    if empresa:
        consulta_faltantes = consulta_faltantes.filter(Rollo.empresa == filtro_empresa(empresa))
    calibres_sin_equivalencia = sorted(float(c or 0) for (c,) in consulta_faltantes.all())
    filas_productos = (
        db.query(
            # _pivotear desempaqueta por posición (codigo, descripcion, bodega_id,
            # total, extra, calibre, peso, cantidad_rollos, familia); productos no
            # usa "extra" (con_color=False) ni "peso"/"cantidad_rollos" (con_peso=False
            # por defecto) — solo el calibre real (posición 5) y familia importan aquí.
            Producto.codigo, func.max(Producto.descripcion), Producto.bodega_id, func.sum(Producto.stock),
            literal(None), func.max(Producto.calibre), literal(None), literal(None),
            func.max(Producto.familia), func.max(Producto.referencia), func.max(Producto.tipo_producto),
            func.max(Producto.metros_por_unidad),
        )
        .filter(Producto.bodega_id.isnot(None), Producto.familia != "Rollos de acero",
                # Con filtro de empresa, solo el stock de esa empresa.
                *([Producto.empresa == filtro_empresa(empresa)] if empresa else []))
        .group_by(Producto.codigo, Producto.bodega_id)
        .all()
    )

    rollos_pivotados = _pivotear(filas_rollos, con_color=True, con_peso=True)
    productos_pivotados = _pivotear(filas_productos, con_color=False, con_familia=True)
    # Con filtro de empresa se descuenta lo apartado de esa empresa; sin
    # filtro, todo lo apartado (y además el desglose por empresa).
    _agregar_apartados(rollos_pivotados, _reservas_rollos(db, empresa))
    totales_por_empresa = {} if empresa else _agregar_por_empresa(db, rollos_pivotados)
    _agregar_apartados(productos_pivotados, _reservas_productos(db, empresa))
    _agregar_por_empresa_productos(db, productos_pivotados, empresa)
    rollos_por_codigo = {fila.codigo: fila for fila in rollos_pivotados}
    consulta_notas_rollos = (
        db.query(Rollo.codigo_interno, func.count(Rollo.id))
        .filter(Rollo.bodega_id.isnot(None), Rollo.metros_disponibles > 0, Rollo.nota != "")
    )
    if empresa:
        consulta_notas_rollos = consulta_notas_rollos.filter(Rollo.empresa == filtro_empresa(empresa))
    for codigo, cantidad in consulta_notas_rollos.group_by(Rollo.codigo_interno).all():
        if codigo in rollos_por_codigo:
            rollos_por_codigo[codigo].rollos_con_nota = int(cantidad)
    notas = {fila.codigo: fila for fila in productos_pivotados}
    for nota in db.query(NotaProducto).all():
        if nota.codigo in notas:
            notas[nota.codigo].nota_por_bodega[nota.bodega_id] = nota.nota
    consulta_segunda = (
        db.query(Producto.codigo, Producto.bodega_id, func.sum(Producto.stock_segunda))
        .filter(Producto.bodega_id.isnot(None), Producto.stock_segunda > 0,
                *([Producto.empresa == filtro_empresa(empresa)] if empresa else []))
        .group_by(Producto.codigo, Producto.bodega_id)
    )
    for codigo, bodega_id, segunda in consulta_segunda.all():
        if codigo in notas:
            notas[codigo].segunda_por_bodega[bodega_id] = round(float(segunda or 0), 2)
            notas[codigo].segunda_total = round(notas[codigo].segunda_total + float(segunda or 0), 2)
    _agregar_en_camino(db, notas, bodegas, empresa)
    peso_actual_total_por_bodega: dict[int, float] = {}
    for fila in rollos_pivotados:
        for bodega_id, peso in fila.peso_actual_por_bodega.items():
            peso_actual_total_por_bodega[bodega_id] = round(peso_actual_total_por_bodega.get(bodega_id, 0) + peso, 2)

    return {
        "bodegas": bodegas,
        "rollos": rollos_pivotados,
        "productos": productos_pivotados,
        "peso_actual_total_por_bodega": peso_actual_total_por_bodega,
        "peso_actual_total_general": round(sum(peso_actual_total_por_bodega.values()), 2),
        "rollos_sin_peso_actual_total": sum(fila.rollos_sin_peso_actual for fila in rollos_pivotados),
        "totales_por_empresa": totales_por_empresa,
        "calibres_sin_equivalencia": calibres_sin_equivalencia,
    }


@router.get("/rollos", response_model=list[RolloResponse])
def buscar_rollos_todas_las_bodegas(
    estado: str = "", db: Session = Depends(get_db),
) -> list[Rollo]:
    """Rollos de TODAS las bodegas (uno por uno) para la búsqueda de
    Inventario total: por código, referencia o kilos se filtra en pantalla.
    Sin estado = los que están en bodega (cerrados y abiertos); los agotados
    solo si se piden (estado=agotado), para que no hagan bulto."""
    # estado=todos: todo lo que ha habido (en bodega, agotados, vendidos y sin bodega).
    consulta = db.query(Rollo) if estado == "todos" else db.query(Rollo).filter(Rollo.bodega_id.isnot(None))
    if estado == "todos":
        pass
    elif estado:
        try:
            consulta = consulta.filter(Rollo.estado == EstadoRollo(estado))
        except ValueError:
            raise HTTPException(status_code=400, detail="Estado no válido: usa cerrado, abierto o agotado.")
    else:
        consulta = consulta.filter(Rollo.estado != EstadoRollo.AGOTADO)
    rollos = consulta.order_by(Rollo.codigo_interno.asc(), Rollo.bodega_id.asc(), Rollo.identificador_rollo.asc()).all()
    asignar_peso_actual(db, rollos)
    asignar_merma_y_sobrante(db, rollos)
    return rollos


@router.get("/rollos-por-codigo", response_model=list[RolloResponse])
def rollos_por_codigo(
    codigo_interno: str = Query(..., min_length=1), empresa: str = "", db: Session = Depends(get_db),
) -> list[Rollo]:
    """Rollos individuales (uno por uno, con su propio peso, bodega,
    empresa y estado) de un código específico, en todas las sedes — para
    poder ver, desde una fila del resumen comparativo, exactamente cuál rollo
    pesa cuánto, de quién es y en qué sede está. `empresa` aplica el mismo
    filtro que el resumen."""
    consulta = (
        db.query(Rollo)
        .filter(
            # Solo los que tienen metros: los agotados (aunque tengan merma) se ven en el menú Merma.
            Rollo.codigo_interno == codigo_interno, Rollo.bodega_id.isnot(None), Rollo.metros_disponibles > 0.005,
        )
    )
    if empresa:
        consulta = consulta.filter(Rollo.empresa == filtro_empresa(empresa))
    rollos = consulta.order_by(Rollo.bodega_id.asc(), Rollo.fecha_ingreso.desc()).all()
    asignar_peso_actual(db, rollos)
    asignar_merma_y_sobrante(db, rollos)
    return rollos


@router.get("/traslados-rollos", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def traslados_de_rollos_en_curso(db: Session = Depends(get_db)) -> list[dict]:
    """Lo que una bodega le pidió a otra y todavía no llega (pedido sin
    responder, aceptado o en camino), rollos y productos: Admin Inventario no
    participa en el traslado, pero ve qué se pidió, cuánto y para qué."""
    bodegas = {b.id: b.nombre for b in db.query(Bodega).all()}
    solicitudes = (
        db.query(Solicitud, Rollo)
        .outerjoin(Rollo, Rollo.id == Solicitud.rollo_id)
        .filter(Solicitud.estado.in_((EstadoSolicitud.PENDIENTE, *ESTADOS_TRASLADO_EN_CURSO)))
        .order_by(Solicitud.fecha.desc())
        .all()
    )
    return [
        {
            "id": s.id, "estado": s.estado.value, "rollo_id": r.id if r else None,
            "referencia": r.identificador_rollo if r else s.producto_codigo,
            "codigo": r.codigo_interno if r else s.producto_codigo, "descripcion": s.producto_descripcion or "",
            "empresa": (r.empresa if r else s.empresa) or "",
            "metros": round(float(r.metros_disponibles or 0), 2) if r else None,
            "cantidad": round(float(s.cantidad or 0), 2),
            "kilos": r.peso_neto if r else None, "desde": bodegas.get(s.bodega_propietaria_id, ""),
            "hacia": bodegas.get(s.bodega_solicitante_id, ""), "tipo": s.tipo_operacion.value,
            "cotizacion": s.numero_cotizacion or "", "motivo": s.observaciones or "",
            "fecha": s.fecha, "solicitado_por": s.solicitado_por or "",
        }
        for s, r in solicitudes
    ]


@router.get("/revisar-codigo", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def revisar_codigo(codigo: str, bodega_id: int | None = None, db: Session = Depends(get_db)) -> dict:
    """Historial de un código en una bodega (sin bodega_id: todas juntas) con el saldo de cada empresa y lo que parece error."""
    return srv_revisar_codigo(db, codigo, bodega_id)


class FuisteTuRequest(BaseModel):
    respuesta: str  # "si" o "no"


@router.post("/movimientos/{movimiento_id}/fuiste-tu", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def fuiste_tu(movimiento_id: int, datos: FuisteTuRequest, db: Session = Depends(get_db),
              usuario: Usuario = Depends(usuario_actual)) -> dict:
    """«¿Fuiste tú?» en un ajuste de Revisar código: Sí deja de avisar, No avisa que nadie lo reconoce."""
    m = responder_fuiste_tu(db, movimiento_id, datos.respuesta, usuario.correo)
    db.commit()
    return {"id": m.id, "confirmacion": m.confirmacion, "confirmado_por": m.confirmado_por, "fecha_confirmado": m.fecha_confirmado}


@router.get("/productos-sin-codigo", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def productos_sin_codigo(db: Session = Depends(get_db)) -> list[dict]:
    """Lo que Planta mandó al stock sin que existiera el producto: tiene un
    código provisional de la producción y le falta el código real."""
    return srv_codigo.productos_sin_codigo(db)


@router.get("/rollos-prestados", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def rollos_prestados(db: Session = Depends(get_db)) -> list[dict]:
    """Rollos que una bodega le prestó a otra: vuelven solo cuando Admin Inventario dice."""
    return srv_transferencias.rollos_prestados(db)


@router.post("/rollos-prestados/{rollo_id}/devolver", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def devolver_rollo_prestado(rollo_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> dict:
    rollo = srv_transferencias.devolver_prestamo(db, rollo_id, usuario)
    db.commit()
    return {"rollo_id": rollo.id, "bodega_id": rollo.bodega_id}


class PonerCodigoRequest(BaseModel):
    codigo_provisional: str
    codigo: str
    descripcion: str = ""


class NotaProductoRequest(BaseModel):
    bodega_id: int
    codigo: str
    nota: str = ""


@router.put("/notas-producto", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def guardar_nota_producto(datos: NotaProductoRequest, db: Session = Depends(get_db),
                          usuario: Usuario = Depends(usuario_actual)) -> dict:
    """Pone, cambia o (vacía) quita la nota de un código en una bodega."""
    codigo = datos.codigo.strip()
    texto = datos.nota.strip()[:255]
    if not codigo or db.get(Bodega, datos.bodega_id) is None:
        raise HTTPException(status_code=400, detail="Bodega o código no válido.")
    nota = db.query(NotaProducto).filter(NotaProducto.bodega_id == datos.bodega_id, NotaProducto.codigo == codigo).first()
    if not texto:
        if nota is not None:
            db.delete(nota)
    elif nota is None:
        db.add(NotaProducto(bodega_id=datos.bodega_id, codigo=codigo, nota=texto, actualizado_por=usuario.correo))
    else:
        nota.nota = texto
        nota.actualizado_por = usuario.correo
    db.commit()
    return {"nota": texto}


class NotaRolloRequest(BaseModel):
    nota: str = ""


@router.put("/rollos/{rollo_id}/nota", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def guardar_nota_rollo(rollo_id: int, datos: NotaRolloRequest, db: Session = Depends(get_db)) -> dict:
    """Pone, cambia o (vacía) quita la nota de un rollo (ej. "espichado")."""
    rollo = db.get(Rollo, rollo_id)
    if rollo is None:
        raise HTTPException(status_code=404, detail="Rollo no encontrado.")
    rollo.nota = datos.nota.strip()[:255]
    db.commit()
    return {"nota": rollo.nota}


@router.post("/productos-sin-codigo/poner-codigo", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def poner_codigo(datos: PonerCodigoRequest, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> dict:
    cambiados = srv_codigo.poner_codigo(db, datos.codigo_provisional, datos.codigo, usuario, datos.descripcion)
    db.commit()
    return {"cambiados": cambiados}
