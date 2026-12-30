import logging
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_db, requiere_permiso, requiere_rol, usuario_actual
from app.models.apartado import Apartado, ApartadoItem, EstadoApartado, ModalidadApartado
from app.models.bodega import Bodega
from app.models.producto import Producto
from app.services.productos import FAMILIA_ROLLOS
from app.models.usuario import RolUsuario, Usuario
from app.schemas.apartados import (
    ApartadoCrear, ApartadoResponse, DisponibilidadCodigoResponse, DisponibilidadProductoResponse, EnviarABodegaRequest, ReservaCodigoResponse,
    RolloParaApartarResponse, SiguienteNumeroResponse,
)
from app.models.envio import Envio, EnvioItem, EstadoEnvio
from app.models.rollo import Rollo
from app.core.config import settings
from app.schemas.apartados import (
    ApartadoEditar, ApartadoItemCrear, ApartadoItemEditar, CompletarConStockRequest, RegistrarSalidaRequest, SepararApartadoRequest, UnirApartadoRequest,
    StockParaCompletarResponse, DevolverMaterialClienteRequest, RecibirMaterialClienteRequest,
)
from app.schemas.inventario import ProductoResponse
from app.services import apartados as srv
from app.services import siigo, siigo_cotizacion
from app.services import importaciones_controladas, importar_cotizaciones, maquila, precios
from app.services.capuchon import exigir_linea_de_capuchon
from app.services.salida_apartado import registrar_salida
from app.services.seccionados import CONVERSIONES_DE_LAMINA, LAMINA_LISA, SECCIONES_POR_TIPO_PRODUCTO

router = APIRouter(prefix="/apartados", tags=["Apartados"])
logger = logging.getLogger(__name__)


def _con_faltantes(db: Session, apartados: list[Apartado]) -> list[Apartado]:
    """Anota en cada apartado lo que le falta por llegar (material en camino)."""
    faltantes, sin_camino = srv.faltantes_que_no_vienen(db, apartados)
    partes = srv.otras_partes(db, apartados)
    material = maquila.material_de(db, apartados)
    for apartado in apartados:
        apartado.faltantes = faltantes.get(apartado.id, [])
        # Todo lo que falta ya viene en camino: se puede enviar a producción.
        apartado.faltantes_en_camino = bool(apartado.faltantes) and not sin_camino.get(apartado.id)
        apartado.otras_partes = partes.get(apartado.id, [])
        if apartado.maquila:
            # Lo que falta lo trae el cliente (no se pide a otra bodega).
            apartado.material_cliente = material.get(apartado.id)
            apartado.faltantes = [f"el cliente todavía no trae {f}" for f in (apartado.material_cliente or {}).get("faltan", [])]
            apartado.faltantes_en_camino = False
    return apartados


def _texto_alerta_importacion(alerta, empresa_cotizacion: str) -> tuple[str, str]:
    """(aviso, dónde hay) de una alerta de importación pendiente, con las mismas
    palabras que el aviso de Apartados."""
    import json
    try:
        opciones = json.loads(alerta.opciones) if alerta.opciones else {}
    except ValueError:
        opciones = {}
    compra = alerta.empresa_linea if alerta.empresa_linea in srv.EMPRESAS_CONOCIDAS else empresa_cotizacion
    donde = "; ".join(
        f"{o.get('bodega', '')}: {srv._metros(float(o.get('metros') or 0))}"
        + (f" de {srv.EMPRESAS_CONOCIDAS.get(o.get('empresa'), o.get('empresa'))}" if compra and o.get("empresa") != compra else "")
        for o in opciones.get("otras_bodegas") or [])
    libres = sum(1 for r in opciones.get("rollos_controlados") or [] if not r.get("vendido"))
    rollos = f"{libres} rollo{'' if libres == 1 else 's'} de importación (solo completo{'' if libres == 1 else 's'})"
    return f"Necesita tu autorización en Apartados: {rollos}." if libres else "Necesita tu autorización en Apartados.", donde


@router.get("/esperando-material")
def esperando_material(bodega_id: int | None = None, db: Session = Depends(get_db),
                       usuario: Usuario = Depends(usuario_actual)) -> list[dict]:
    """Cotizaciones activas de la bodega a las que les falta material que NO
    viene en camino: la encargada tiene que pedirlo (traslado) para poder
    cumplirlas. Por cada código: cuánto falta, cuánto ya pidió (traslado
    pendiente o aceptado, sin despachar) y dónde hay."""
    from app.models.solicitud import EstadoSolicitud, Solicitud

    # Con material del cliente no se pide nada a otra bodega: lo trae el cliente.
    consulta = db.query(Apartado).options(selectinload(Apartado.items)).filter(
        Apartado.estado.in_(srv.ESTADOS_RESERVA_ACTIVA), Apartado.traslado_a == "", Apartado.maquila.is_(False))
    if usuario.rol == RolUsuario.ADMIN_INVENTARIO:
        if bodega_id is not None:
            consulta = consulta.filter(Apartado.bodega_id == bodega_id)
    elif usuario.bodega_id is not None:
        consulta = consulta.filter(Apartado.bodega_id == usuario.bodega_id)
    else:
        return []
    apartados = consulta.order_by(Apartado.fecha_creacion, Apartado.id).all()
    detalle: dict[int, list[tuple[str, str, float, bool]]] = {}
    # Lo que hay que pedir es lo que falta en TOTAL (todas las que piden el
    # código), no lo que le falta a cada una sola.
    textos = srv.faltantes_de_apartados(db, apartados, detalle, por_fecha=True)
    viene: dict[tuple, float] = {}
    pedido: dict[tuple, float] = {}
    # Lo que viene y lo ya pedido de un código se reparte UNA vez entre las
    # cotizaciones (de la más vieja a la más nueva): antes se restaba entero a
    # cada una y, con 30 pedidos para dos cotizaciones de 30 y 27, las dos
    # quedaban "cubiertas" aunque faltaban 57.
    viene_libre: dict[tuple, float] = {}
    pedido_libre: dict[tuple, float] = {}
    # Lo libre de la OTRA empresa en la misma bodega: no se pide traslado si
    # se puede usar (préstamo entre empresas); el aviso lo dice.
    otra_aqui: dict[tuple, tuple[str, float]] = {}

    def de_la_otra_empresa(bodega_id: int, codigo: str, empresa: str, es_rollo: bool) -> tuple[str, float]:
        clave = (bodega_id, codigo, empresa, es_rollo)
        if clave not in otra_aqui:
            otra = {"AR": "ABG", "ABG": "AR"}.get(empresa, "")
            libre = 0.0
            if otra and es_rollo:
                libre = srv._libre_por_bodega_codigos(db, {(codigo, otra)}).get((codigo, otra), {}).get(bodega_id, 0.0)
            elif otra:
                producto = db.query(Producto).filter(Producto.bodega_id == bodega_id, Producto.codigo == codigo,
                                                     Producto.empresa == otra).first()
                if producto is not None:
                    libre = float(producto.stock or 0) - srv.cantidad_reservada_producto(
                        db, bodega_id=bodega_id, producto_id=producto.id)
            otra_aqui[clave] = (otra, round(libre, 2) if libre > 0.005 else 0.0)
        return otra_aqui[clave]

    # Admin Inventario: las cotizaciones que esperan su autorización por rollos
    # de importación (el mismo aviso de Apartados). Pide material no las veía:
    # contaba esos rollos, que solo se venden completos, como si se pudieran cortar.
    alertas_de: dict[int, list] = {}
    if usuario.rol == RolUsuario.ADMIN_INVENTARIO and apartados:
        from app.models.importacion_controlada import AlertaImportacion
        from app.services import importaciones_controladas as ic
        for alerta in db.query(AlertaImportacion).filter(
                AlertaImportacion.estado == ic.PENDIENTE,
                AlertaImportacion.apartado_id.in_([a.id for a in apartados])).order_by(AlertaImportacion.id):
            alertas_de.setdefault(alerta.apartado_id, []).append(alerta)

    resultado = []
    for apartado in apartados:
        por_codigo: dict[tuple, float] = {}
        for codigo, empresa, falta, es_rollo in detalle.get(apartado.id, []):
            por_codigo[(codigo, empresa, es_rollo)] = por_codigo.get((codigo, empresa, es_rollo), 0.0) + falta
        lineas = []
        for (codigo, empresa, es_rollo), falta in por_codigo.items():
            clave = (apartado.bodega_id, codigo, empresa, es_rollo)
            if clave not in viene:
                viene[clave] = srv._cuanto_viene_hacia(db, *clave)
                pedidas = db.query(func.coalesce(func.sum(Solicitud.cantidad), 0)).filter(
                    Solicitud.estado.in_((EstadoSolicitud.PENDIENTE, EstadoSolicitud.ACEPTADA)),
                    Solicitud.bodega_solicitante_id == apartado.bodega_id, Solicitud.producto_codigo == codigo,
                    Solicitud.rollo_id.isnot(None) if es_rollo else Solicitud.rollo_id.is_(None))
                if empresa and empresa != srv.AMBAS_EMPRESAS:
                    pedidas = pedidas.filter(Solicitud.empresa == empresa)
                pedido[clave] = round(float(pedidas.scalar() or 0), 2)
                viene_libre[clave], pedido_libre[clave] = viene[clave], pedido[clave]
            cubre = min(falta, viene_libre[clave])
            viene_libre[clave] = round(viene_libre[clave] - cubre, 2)
            sin_camino = round(falta - cubre, 2)
            if sin_camino <= 0.005:
                continue
            ya_pedido = round(min(sin_camino, pedido_libre[clave]), 2)
            pedido_libre[clave] = round(pedido_libre[clave] - ya_pedido, 2)
            texto = next((t for t in textos.get(apartado.id, []) if f" de {codigo}" in t), f"faltan {sin_camino:g} de {codigo}")
            otra, libre_otra = de_la_otra_empresa(apartado.bodega_id, codigo, empresa, es_rollo)
            lineas.append({
                "otra_empresa": otra if libre_otra > 0 else "", "otra_empresa_aqui": libre_otra,
                "codigo": codigo, "empresa": empresa, "unidad": "m" if es_rollo else "und", "falta": sin_camino,
                "ya_pedido": ya_pedido, "por_pedir": round(max(sin_camino - ya_pedido, 0), 2),
                "pedido_total": pedido[clave],
                "detalle": texto.replace("faltan ", "", 1),
            })
        for alerta in alertas_de.get(apartado.id, []):
            texto, donde = _texto_alerta_importacion(alerta, apartado.empresa or "")
            linea = next((l for l in lineas if l["codigo"] == alerta.codigo and l["unidad"] == "m"), None)
            if linea is not None:
                linea["autorizacion"] = texto
                continue
            falta = round(float(alerta.metros_faltantes or 0), 2)
            lineas.append({
                "otra_empresa": "", "otra_empresa_aqui": 0, "codigo": alerta.codigo, "empresa": alerta.empresa_linea,
                "unidad": "m", "falta": falta, "ya_pedido": 0, "por_pedir": falta, "pedido_total": 0,
                "detalle": f"{falta:g} m de {alerta.codigo}" + (f" (hay en {donde})" if donde else ""),
                "autorizacion": texto,
            })
        if lineas:
            resultado.append({
                "id": apartado.id, "numero_cotizacion": apartado.numero_cotizacion, "cliente": apartado.cliente or "",
                "bodega_id": apartado.bodega_id, "bodega_nombre": apartado.bodega.nombre if apartado.bodega else "",
                "estado": apartado.estado.value, "lineas": lineas,
                "por_pedir": any(l["por_pedir"] > 0.005 for l in lineas),
            })
    return resultado


@router.get("/disponibilidad", response_model=DisponibilidadCodigoResponse)
def consultar_disponibilidad(
    codigo_interno: str = Query(..., min_length=1), bodega_id: int | None = None, empresa: str = "",
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Cuánto material hay de un código de clasificación (color + calibre) antes
    de apartarlo: rollos, metros disponibles, reservados y consumidos. Con
    `empresa` (la de la cotización), solo lo de esa empresa."""
    bodega = srv.bodega_de_consulta(db, usuario, bodega_id, otra_bodega=True)
    empresa = empresa.strip().upper()
    if empresa == srv.AMBAS_EMPRESAS:
        empresa = ""  # "Material de las dos empresas": lo de las dos sumado
    resultado = srv.disponibilidad_por_codigo(db, bodega_id=bodega, codigo_interno=codigo_interno, empresa=empresa)
    total_empresa, donde = srv.disponible_empresa_codigo(db, codigo_interno=codigo_interno, bodega_despacho=bodega, empresa=empresa)
    # La otra empresa: lo libre en ESTA bodega y en todas.
    otras_empresas = []
    for otra in srv.EMPRESAS_CONOCIDAS:
        if empresa and otra != empresa:
            aqui = srv.disponibilidad_por_codigo(db, bodega_id=bodega, codigo_interno=codigo_interno, empresa=otra)["metros_disponibles"]
            total, _ = srv.disponible_empresa_codigo(db, codigo_interno=codigo_interno, bodega_despacho=bodega, empresa=otra)
            if aqui > 0.005 or total > 0.005:
                otras_empresas.append({"empresa": otra, "cantidad": max(aqui, 0), "total": max(total, 0)})
    return {**resultado, "disponible_empresa": total_empresa, "otras_bodegas": _con_id_de_bodega(db, donde),
            "otras_empresas": otras_empresas}


def _con_id_de_bodega(db: Session, donde: list[tuple[str, float]]) -> list[dict]:
    """[("SANTANDER", 1200)] -> [{bodega_id, bodega, cantidad}] para que la
    pantalla ofrezca "Despachar desde SANTANDER"."""
    ids = {b.nombre: b.id for b in db.query(Bodega)}
    return [{"bodega_id": ids[n], "bodega": n, "cantidad": c} for n, c in donde if n in ids]


@router.get("/siguiente-numero", response_model=SiguienteNumeroResponse,
            dependencies=[Depends(requiere_rol(RolUsuario.VENDEDOR, RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def consultar_siguiente_numero(
    empresa: str = Query(..., min_length=1), orden_interna: bool = False, db: Session = Depends(get_db),
    usuario: Usuario = Depends(usuario_actual),
) -> dict:
    # La jefe de bodega solo crea órdenes internas y traslados (con su propio número).
    if usuario.rol == RolUsuario.ADMINISTRATIVO and not orden_interna:
        raise HTTPException(status_code=403, detail="Las cotizaciones las crean el vendedor y Admin Inventario.")
    if orden_interna:
        return {"numero": srv.siguiente_numero_orden_interna(db)}
    """El número que sigue en las cotizaciones de esa empresa (cada una lleva
    su consecutivo). Se puede cambiar a mano en el formulario."""
    return {"numero": srv.siguiente_numero(db, empresa.strip().upper())}


@router.get("/rollos-para-apartar", response_model=list[RolloParaApartarResponse])
def rollos_para_apartar(
    bodega_id: int | None = None,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Rollo]:
    """Rollos de la bodega que se pueden vender completos: con metros, sin
    otra cotización que los tenga apartados completos (un rollo en un envío
    pendiente todavía no está en ninguna bodega).
    La búsqueda (código, referencia, kilos) se hace en la pantalla."""
    bodega = srv.bodega_de_consulta(db, usuario, bodega_id, otra_bodega=True)
    rollos = (
        db.query(Rollo)
        # El material de un cliente (maquila) no se vende: es de él.
        .filter(Rollo.bodega_id == bodega, Rollo.metros_disponibles > 0.005, Rollo.maquila_apartado_id.is_(None))
        .order_by(Rollo.codigo_interno, Rollo.identificador_rollo)
        .all()
    )
    # Y los que Admin Inventario le envió a esta bodega y todavía no confirma:
    # se pueden vender antes de que lleguen (salen "en camino").
    en_camino = (
        db.query(Rollo)
        .join(EnvioItem, EnvioItem.rollo_id == Rollo.id)
        .join(Envio, Envio.id == EnvioItem.envio_id)
        .filter(Envio.bodega_destino_id == bodega, Envio.estado == EstadoEnvio.PENDIENTE_CONFIRMACION,
                Rollo.metros_disponibles > 0.005)
        .order_by(Rollo.codigo_interno, Rollo.identificador_rollo)
        .all()
    )
    for rollo in en_camino:
        rollo.en_camino = True
    rollos = rollos + [r for r in en_camino if r.id not in {x.id for x in rollos}]
    ocupados = srv.rollos_apartados_completos(db, (r.id for r in rollos))
    libres = [r for r in rollos if r.id not in ocupados]
    espesores = srv.tabla_espesores(db)
    for rollo in libres:
        rollo.peso_actual_kg = srv.kilos_actuales_rollo(db, rollo, espesores)
    return libres


@router.get("/disponibilidad-producto", response_model=DisponibilidadProductoResponse)
def consultar_disponibilidad_producto(
    producto_id: int = Query(..., gt=0), bodega_id: int | None = None,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Cuánto stock hay de un `Producto` concreto antes de apartarlo (POR_STOCK):
    stock físico, cantidad ya reservada por apartados activos, y disponible."""
    bodega = srv.bodega_de_consulta(db, usuario, bodega_id, otra_bodega=True)
    producto = db.get(Producto, producto_id)
    if producto is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")
    # El buscador también ofrece productos de otras bodegas (se traen con un
    # traslado): aquí se responde por la fila de ESE producto en la bodega de
    # la cotización, o con 0 si todavía no existe ahí.
    if producto.bodega_id != bodega:
        propio = (
            db.query(Producto)
            .filter(Producto.bodega_id == bodega, Producto.codigo == producto.codigo, Producto.empresa == (producto.empresa or ""))
            .first()
        )
        resumen = (srv.disponibilidad_producto(db, bodega_id=bodega, producto_id=propio.id) if propio else
                   {"producto_id": producto.id, "codigo": producto.codigo, "descripcion": producto.descripcion,
                    "stock": 0.0, "cantidad_reservada": 0.0, "cantidad_disponible": 0.0})
    else:
        resumen = srv.disponibilidad_producto(db, bodega_id=bodega, producto_id=producto_id)
    empresa, donde = srv.disponible_empresa_producto(db, producto=producto, bodega_despacho=bodega)
    # El mismo producto de la otra empresa en ESTA bodega, si tiene libre.
    otras_empresas = []
    for otro in (db.query(Producto).filter(Producto.bodega_id == bodega, Producto.codigo == producto.codigo,
                                           Producto.empresa != (producto.empresa or ""), Producto.empresa != "")):
        libre = srv.disponibilidad_producto(db, bodega_id=bodega, producto_id=otro.id)["cantidad_disponible"]
        total, _ = srv.disponible_empresa_producto(db, producto=otro, bodega_despacho=bodega)
        if libre > 0.005 or total > 0.005:
            otras_empresas.append({"empresa": otro.empresa, "cantidad": max(libre, 0), "total": max(total, 0)})
    return {**resumen, "disponible_empresa": empresa, "en_otras_bodegas": ", ".join(f"{n} {c:g}" for n, c in donde),
            "otras_bodegas": _con_id_de_bodega(db, donde), "otras_empresas": otras_empresas}


@router.get("/stock-hecho")
def stock_hecho_en_vez_de_fabricar(
    codigo_interno: str = Query(..., min_length=2), tipo_producto: str = Query(...), medida: float | None = None,
    bodega_id: int | None = None, desarrollo: float | None = None,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[dict]:
    """Caballetes o flanches YA HECHOS en la bodega que sirven para una línea
    "por fabricar" (mismo material y largo): la cotización los puede sacar de
    stock en vez de producirlos. Sin los de segunda. Los que tienen libres."""
    if tipo_producto not in ("caballete", "flanche"):
        return []
    bodega = srv.bodega_de_consulta(db, usuario, bodega_id, otra_bodega=True)
    codigo = codigo_interno.strip().upper()
    # LT80040,33 -> caballete CT80040,33 / flanche FC24T80040,33; o el que dejó Producción con ese rollo de origen.
    de_60 = tipo_producto == "caballete" and desarrollo is not None and round(desarrollo) == 60
    codigos = ["C60" + codigo[1:]] if de_60 else ["C" + codigo[1:]] if tipo_producto == "caballete" else ["FC24" + codigo[1:]]
    candidatos = (
        db.query(Producto)
        .filter(Producto.bodega_id == bodega, Producto.stock > 0,
                or_(Producto.codigo.in_(codigos),
                    and_(Producto.tipo_producto == tipo_producto,
                         or_(func.upper(func.coalesce(Producto.codigo_rollo_origen, "")) == codigo,
                             Producto.descripcion.ilike(f"%rollo {codigo}%")))))
        .order_by(Producto.codigo)
        .all()
    )
    resultado = []
    for producto in candidatos:
        texto = f"{producto.codigo} {producto.descripcion}".upper()
        if producto.codigo.startswith("2") or "SEGUNDA" in texto:
            continue
        if tipo_producto == "caballete" and ("DESARROLLO 60" in texto or producto.codigo.upper().startswith("C60")) != de_60:
            continue  # caballete de otro desarrollo
        if medida and producto.metros_por_unidad and abs(float(producto.metros_por_unidad) - medida) > 0.005:
            continue  # otro largo
        libre = srv.disponibilidad_producto(db, bodega_id=bodega, producto_id=producto.id)["cantidad_disponible"]
        # En metros: se dice en piezas del largo de la línea (la línea cuenta piezas).
        from app.services.piezas_en_metros import en_metros, metros_de_piezas
        if en_metros(producto):
            libre = round(libre / metros_de_piezas(1, medida), 2)
        if libre > 0.005:
            resultado.append({"producto": ProductoResponse.model_validate(producto).model_dump(), "disponible": libre})
    return resultado


@router.get("/productos", response_model=list[ProductoResponse])
def buscar_productos_para_apartar(
    busqueda: str = Query(..., min_length=1), bodega_id: int | None = None, empresa: str = "",
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Producto]:
    """Productos de stock de la bodega elegida para una línea POR_STOCK. Admin
    Inventario no tiene bodega propia, por eso no sirve /inventario/productos."""
    bodega = srv.bodega_de_consulta(db, usuario, bodega_id, otra_bodega=True)
    texto = busqueda.strip()
    termino = f"%{texto}%"
    coincide = Producto.codigo.ilike(termino) | Producto.codigo_importacion.ilike(termino) | Producto.descripcion.ilike(termino)
    # Primero lo que EMPIEZA con lo buscado ("perfil" -> PERFIL...), después lo
    # que solo lo tiene en medio ("per" también está en SUPERMIL).
    empieza = case((Producto.codigo.ilike(f"{texto}%") | Producto.descripcion.ilike(f"{texto}%"), 0), else_=1)
    # Una cotización de Asia Business solo usa material de Asia (y una de
    # Arquitejas, de Arquitejas): los de la otra empresa no salen.
    if empresa.strip():
        coincide = coincide & (Producto.empresa == empresa.strip().upper())
    propios = (
        db.query(Producto)
        .filter(Producto.bodega_id == bodega, Producto.familia != FAMILIA_ROLLOS, coincide)
        .order_by(empieza, Producto.codigo)
        .limit(20)
        .all()
    )
    # Lo que no está en esta bodega pero sí en otra (se trae con un traslado;
    # lo de San Gil no cuenta, queda muy lejos): una fila por código y empresa,
    # la de más stock.
    ya = {(p.codigo, p.empresa) for p in propios}
    lejana = {b.id for b in db.query(Bodega).all() if b.lejana}
    otros: dict[tuple, Producto] = {}
    for p in (
        db.query(Producto)
        .filter(Producto.bodega_id.isnot(None), Producto.bodega_id != bodega, Producto.familia != FAMILIA_ROLLOS,
                Producto.stock > 0, coincide)
        .order_by(empieza, Producto.stock.desc())
        .limit(40)
    ):
        clave = (p.codigo, p.empresa)
        if clave not in ya and clave not in otros and p.bodega_id not in lejana:
            otros[clave] = p
    def empieza_con(p: Producto) -> bool:
        return any((v or "").lower().startswith(texto.lower()) for v in (p.codigo, p.descripcion))

    # Lo de esta bodega primero dentro de cada grupo (los que empiezan y los demás).
    resultado = sorted(propios + list(otros.values()), key=lambda p: (not empieza_con(p), p.bodega_id != bodega))[:20]
    # El código EXACTO siempre sale si existe (aunque esté en 0 o en otra
    # bodega): así se ve que ya existe y nadie lo vuelve a crear.
    vistos = {(p.codigo.upper(), p.empresa) for p in resultado}
    exactos = (
        db.query(Producto)
        .filter(func.upper(Producto.codigo) == texto.upper(), Producto.familia != FAMILIA_ROLLOS,
                *((Producto.empresa == empresa.strip().upper(),) if empresa.strip() else ()))
        .order_by(case((Producto.bodega_id == bodega, 0), else_=1), Producto.stock.desc())
        .all()
    )
    for p in exactos:
        if (p.codigo.upper(), p.empresa) not in vistos:
            vistos.add((p.codigo.upper(), p.empresa))
            resultado.insert(0, p)
    # Cuánto se puede prometer de cada uno en toda la empresa: la pantalla no
    # deja escoger lo que no tiene (ej. un caballete en negativo).
    disponibles = srv.disponible_empresa_productos(db, resultado, bodega_despacho=bodega)
    for p in resultado:
        p.disponible_empresa = disponibles[p.id][0]
    return resultado


@router.get("/reservas", response_model=list[ReservaCodigoResponse])
def listar_reservas_por_codigo(
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[dict]:
    """Metros reservados por código para toda la bodega, en un solo llamado —
    usado en "Rollos almacenados" para mostrar el stock físico ya descontado
    por apartados activos, sin esperar a que producción los consuma."""
    return srv.metros_reservados_por_bodega(db, bodega_id=usuario.bodega_id)


@router.get("/cotizacion-siigo", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def cotizacion_de_siigo(empresa: str, numero: str) -> dict:
    """Muestra una cotización hecha directo en Siigo (para los traslados a San Gil). Solo lectura."""
    empresa = (empresa or "").strip().upper()
    if empresa not in siigo.EMPRESAS_CONOCIDAS:
        raise HTTPException(status_code=400, detail="Elige primero de qué empresa es el material.")
    try:
        cotizacion = siigo.buscar_cotizacion(empresa, numero)
    except siigo.ErrorSiigo as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    if cotizacion is None:
        raise HTTPException(status_code=404, detail=f"No encuentro la cotización {numero} en el Siigo de {siigo.EMPRESAS_CONOCIDAS[empresa]}.")
    return cotizacion


@router.get("/impresion", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def datos_para_imprimir(ids: str = Query(..., description="ids de las partes de la cotización, separados por coma"),
                        db: Session = Depends(get_db)) -> dict:
    """Lo que la hoja impresa de una cotización no tiene en la lista: los
    kilos de lámina de todas sus partes (como en el formulario, ver
    siigo_cotizacion.cantidad_sugerida) y el nombre del vendedor en Siigo."""
    numeros = [int(i) for i in ids.split(",") if i.strip().isdigit()]
    partes = db.query(Apartado).options(selectinload(Apartado.items)).filter(Apartado.id.in_(numeros)).all()
    kilos, sin_peso = 0.0, 0
    for parte in partes:
        for item in parte.items:
            calculado = siigo_cotizacion.cantidad_sugerida(
                db, parte.empresa, modalidad=ModalidadApartado(item.modalidad).value, codigo_interno=item.codigo_interno,
                descripcion=item.descripcion or "", cantidad=item.cantidad or 0, medida=item.medida,
                tipo_producto=item.tipo_producto, producto_id=item.producto_id, rollo_id=item.rollo_id)
            if calculado["kilos"]:
                kilos += calculado["kilos"]
            elif calculado["unidad"] in ("kg", "cm"):
                sin_peso += 1
    vendedor = ""
    con_vendedor = next((p for p in partes if p.siigo_vendedor), None)
    if con_vendedor is not None and siigo.esta_configurada(con_vendedor.empresa):
        vendedor = siigo.nombre_vendedor(con_vendedor.empresa, con_vendedor.siigo_vendedor)
    return {"kilos": round(kilos, 2), "lineas_sin_peso": sin_peso, "vendedor": vendedor}


@router.post("/importar", dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def importar_desde_excel(
    archivo: UploadFile, confirmar: bool = False,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Carga las cotizaciones que siguen apartadas en el Excel de control
    (hoja SALIDA, REFERENCIA vacía). Sin `confirmar` solo muestra lo que
    se va a crear; con `confirmar=true` lo crea (ver importar_cotizaciones)."""
    nombre = archivo.filename or ""
    if not nombre.lower().endswith((".xlsx", ".xls", ".xlsm")):
        raise HTTPException(status_code=415, detail="Solo se aceptan archivos Excel (.xlsx o .xls).")
    contenido = archivo.file.read(settings.MAX_ARCHIVO_RECEPCION_BYTES + 1)
    if len(contenido) > settings.MAX_ARCHIVO_RECEPCION_BYTES:
        limite_mb = settings.MAX_ARCHIVO_RECEPCION_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"El archivo supera el límite de {limite_mb} MB.")
    resultado = importar_cotizaciones.analizar(db, contenido)
    respuesta = importar_cotizaciones.resumen(resultado)
    if confirmar:
        if not resultado.apartados and not resultado.mermas:
            raise HTTPException(status_code=400, detail="No hay cotizaciones ni mermas nuevas para cargar en este archivo.")
        creados = importar_cotizaciones.crear(db, resultado, usuario, nombre)
        db.commit()
        respuesta["creados"] = len(creados)
        respuesta["mermas_registradas"] = resultado.mermas_registradas
        respuesta["esperando_material"] = importar_cotizaciones.cuantos_esperan_material(db, creados)
    return respuesta


@router.post("/{apartado_id}/registrar-salida", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def registrar_salida_con_hoja_de_vida(
    apartado_id: int, datos: RegistrarSalidaRequest,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> Apartado:
    """Admin Inventario registra la salida con la hoja de vida física: la
    referencia del rollo usado y los metros (ver salida_apartado)."""
    apartado = registrar_salida(db, apartado_id, datos, usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


# Los apartados los crean el vendedor o Admin Inventario (cotización
# aprobada) eligiendo la bodega; la bodega solo decide cuándo enviarlo a
# producción y Admin Inventario es quien los anula.
@router.post("", response_model=ApartadoResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.VENDEDOR, RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def crear_apartado(datos: ApartadoCrear, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Cada línea dice de qué bodega y de qué empresa sale su material. La
    cotización es UNA, de la empresa elegida: una línea con material de la
    otra empresa se queda en ella (marcada; al salir queda como préstamo).
    Solo se parte por bodega de despacho: una parte por bodega, con el mismo
    número, todo junto o nada. Devuelve la parte de la primera línea."""
    # Las cotizaciones las crean el vendedor y Admin Inventario; las órdenes de
    # producción interna (para stock), solo Admin Inventario.
    if usuario.rol == RolUsuario.VENDEDOR and datos.orden_interna:
        raise HTTPException(status_code=403, detail="Las órdenes de producción interna las crea Admin Inventario.")
    exigir_linea_de_capuchon(db, datos.items)
    precios.revisar_cotizacion(db, datos, usuario)
    # La encargada de la bodega solo crea traslados a una bodega sin
    # inventario (San Gil). Pueden salir de otra bodega (ej. la de Santander
    # lo pide con material de Ricaurte): esa bodega lo envía a producción y le
    # da la salida; quien lo creó lo ve en su lista.
    # También crea órdenes de producción interna, solo de su bodega.
    if usuario.rol == RolUsuario.ADMINISTRATIVO:
        if not datos.traslado_a and not datos.orden_interna:
            raise HTTPException(status_code=403, detail="Las cotizaciones las crean el vendedor y Admin Inventario.")
        if datos.orden_interna and not usuario.bodega_id:
            raise HTTPException(status_code=403, detail="Tu usuario no tiene bodega: no puede crear órdenes internas.")
        bodega = usuario.bodega_id if datos.orden_interna else (datos.bodega_id or usuario.bodega_id)
        if datos.orden_interna and any(i.bodega_id and i.bodega_id != bodega for i in datos.items):
            raise HTTPException(status_code=403, detail="Tus órdenes internas son solo de tu bodega.")
        datos = datos.model_copy(update={
            "bodega_id": bodega,
            "items": [i.model_copy(update={"bodega_id": i.bodega_id or bodega}) for i in datos.items],
        })
    if datos.traslado_a:
        if usuario.rol == RolUsuario.VENDEDOR:
            raise HTTPException(status_code=403, detail="Los traslados los crean la encargada de la bodega y Admin Inventario.")
        # Sin cliente, sin precios y sin Siigo; número propio "TR-0001".
        datos = datos.model_copy(update={
            "numero_cotizacion": srv.siguiente_numero_traslado(db), "material_en_camino": False,
            "cliente": "", "cliente_identificacion": "", "siigo_vendedor": None, "siigo_centro_costo": None,
            "items": [i.model_copy(update={"precio": None, "siigo_cantidad": None, "siigo_producto": "", "siigo_incluido": False})
                      for i in datos.items],
        })
    # Con la empresa conectada a Siigo, toda cotización va a Siigo y el número
    # lo pone Siigo: mientras tanto, uno provisional que no choca con nada.
    a_siigo = not datos.orden_interna and not datos.traslado_a and siigo.esta_configurada(datos.empresa)
    # Ya la hicieron a mano en Siigo: lleva ese número desde ya.
    a_mano = re.sub(r"\s+", "", datos.siigo_hecha_a_mano or "").upper() if a_siigo else ""
    if a_mano:
        encontrado = re.fullmatch(r"(?:C-\d+-)?(\d+)", a_mano)
        if encontrado is None:
            raise HTTPException(status_code=400, detail="Escribe el número de la cotización de Siigo (ej. 4330).")
        datos = datos.model_copy(update={"numero_cotizacion": encontrado.group(1)})
    elif a_siigo:
        datos = datos.model_copy(update={"numero_cotizacion": f"PEND-{secrets.token_hex(6)}"})
    # El número no se repite en la misma empresa (las partes de esta cotización
    # en varias bodegas se crean aquí mismo, juntas).
    srv.exigir_numero_libre_en_la_empresa(db, datos.numero_cotizacion, datos.empresa)
    por_parte: dict[int | None, list] = {}
    # Dónde iba cada línea de cada parte en la cotización (ver _en_el_orden_escrito).
    posiciones: dict[int | None, list[int]] = {}
    for posicion, item in enumerate(datos.items):
        bodega = item.bodega_id or datos.bodega_id
        por_parte.setdefault(bodega, []).append(item.model_copy(update={"bodega_id": None}))
        posiciones.setdefault(bodega, []).append(posicion)
    nombres = {b.id: b.nombre for b in db.query(Bodega).filter(Bodega.id.in_([b for b in por_parte if b]))}
    if datos.maquila and len(por_parte) > 1:
        raise HTTPException(status_code=400, detail="Con material del cliente, todo se fabrica en una sola bodega (donde el cliente deja su material).")
    if len(por_parte) == 1:
        bodega, items = next(iter(por_parte.items()))
        partes = [datos.model_copy(update={"bodega_id": bodega, "items": items})]
    else:
        todas = ", ".join(nombres.get(b, str(b)) for b in por_parte)
        partes = [
            datos.model_copy(update={
                "bodega_id": bodega, "items": items,
                "observaciones": (f"{datos.observaciones} · " if datos.observaciones else "")
                + f"Cotización con material de varias bodegas ({todas}): esta es la de {nombres.get(bodega, bodega)}.",
            })
            for bodega, items in por_parte.items()
        ]
    creados = []
    for parte in partes:
        try:
            creados.append(srv.crear_apartado(db, parte, usuario))
        except HTTPException as exc:
            if len(partes) > 1:  # que se sepa de cuál bodega es el problema
                nombre = db.get(Bodega, parte.bodega_id).nombre if parte.bodega_id else ""
                raise HTTPException(status_code=exc.status_code, detail=f"{nombre}: {exc.detail}") from exc
            raise
    if len(creados) > 1:
        _en_el_orden_escrito(db, creados, [posiciones[parte.bodega_id] for parte in partes])
    if a_mano:
        db.flush()
        for parte in creados:
            parte.siigo_pendiente, parte.siigo_numero = True, a_mano
        siigo_cotizacion.sincronizar(db, creados[0], usuario)
        siigo_cotizacion.guardar_o_deshacer_en_siigo(db, creados[0], "")
    elif a_siigo:
        _subir_recien_creada_a_siigo(db, creados, usuario)
        siigo_cotizacion.guardar_o_deshacer_en_siigo(db, creados[0], "")
    else:
        db.commit()
    # Recargadas con sus líneas y producciones de una vez (con refresh, la
    # respuesta pedía las producciones línea por línea).
    ids = [a.id for a in creados]
    por_id = {a.id: a for a in db.query(Apartado).options(
        selectinload(Apartado.items).selectinload(ApartadoItem.producciones),
        selectinload(Apartado.items).selectinload(ApartadoItem.rollo),
        selectinload(Apartado.items).selectinload(ApartadoItem.producto),
    ).filter(Apartado.id.in_(ids)).populate_existing()}
    _revisar_importaciones(db, {por_id[i].numero_cotizacion for i in ids})
    return _con_faltantes(db, [por_id[i] for i in ids])[0]


def _revisar_importaciones(db: Session, numeros: set[str]) -> None:
    """Después de guardar: ¿a alguna línea le falta material en su bodega y
    hay de una importación controlada? Crea o cierra la alerta para Admin
    Inventario. Si esto falla la cotización ya quedó guardada (Planta igual
    no puede cortar esos rollos: ver exigir_rollo_no_controlado)."""
    try:
        for numero in numeros:
            importaciones_controladas.evaluar_cotizacion(db, numero)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("No se pudieron revisar las importaciones controladas de %s", numeros)


def _subir_recien_creada_a_siigo(db: Session, creados: list[Apartado], usuario: Usuario) -> None:
    """La cotización recién creada (todas sus partes) va a Siigo y queda con
    el número que Siigo le dio. Si Siigo falla, se guarda igual con un número
    provisional "PEND-<id>" y queda pendiente de subir (ver siigo_cotizacion.sincronizar)."""
    db.flush()
    provisional = f"PEND-{creados[0].id}"
    for parte in creados:
        parte.numero_cotizacion, parte.siigo_pendiente = provisional, True
    siigo_cotizacion.sincronizar(db, creados[0], usuario)


def _en_el_orden_escrito(db: Session, creados: list[Apartado], posiciones: list[list[int]]) -> None:
    """Las líneas se muestran en el orden de su id; al partir la cotización
    por bodega, cada parte guardaba las suyas seguidas (líneas 1, 3 en una y
    2, 4 en otra) y al juntarlas quedaban 1, 3, 2, 4. Recién creadas (nada
    las usa todavía), se vuelven a guardar en el orden en que se escribieron."""
    columnas = [c.key for c in ApartadoItem.__table__.columns if c.key != "id"]
    lineas = []
    db.flush()
    for apartado, lugares in zip(creados, posiciones, strict=True):
        db.refresh(apartado, ["items"])
        for lugar, item in zip(lugares, sorted(apartado.items, key=lambda it: it.id), strict=True):
            lineas.append((lugar, {c: getattr(item, c) for c in columnas}))
        for item in list(apartado.items):
            apartado.items.remove(item)
    db.flush()
    for _, campos in sorted(lineas, key=lambda par: par[0]):
        db.add(ApartadoItem(**campos))
        db.flush()  # una a la vez: el id sigue el orden escrito


@router.get("", response_model=list[ApartadoResponse])
def listar_apartados(
    estado: EstadoApartado | None = None, numero_cotizacion: str = "",
    # Varios estados a la vez (?estados=a&estados=b). El globo de Planta y
    # Registrar Producción solo necesitan los que están en producción y se
    # refrescan solos: pedir todo el histórico (entregados, cancelados...)
    # en cada recarga gastaba datos de Supabase sin razón.
    estados: list[EstadoApartado] = Query(default=[]),
    bodega_id: int | None = None,
    # Solo la pantalla de Apartados de una bodega: también las partes de sus
    # cotizaciones que salen de OTRAS bodegas, para verlas completas (solo
    # mirar: imprime y envía a producción solo lo suyo).
    con_otras_partes: bool = False,
    # Entregadas y canceladas solo de los últimos N días (las activas siempre):
    # el historial completo pesaba cada vez más al abrir Apartados.
    recientes_dias: int | None = Query(default=None, ge=1),
    # Búsqueda en TODO el historial: número / cliente / número de Siigo, o un
    # código de la línea (código interno o del producto; basta una parte).
    buscar: str = "", codigos: list[str] = Query(default=[]),
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Apartado]:
    def consulta_base():
        return db.query(Apartado).options(
            joinedload(Apartado.items).joinedload(ApartadoItem.producciones), joinedload(Apartado.items).joinedload(ApartadoItem.rollo),
            joinedload(Apartado.items).joinedload(ApartadoItem.producto), joinedload(Apartado.bodega))
    consulta = consulta_base()
    # Admin Inventario ve los de todas las bodegas (puede filtrar por una);
    # el vendedor, solo los que creó; los demás roles, solo los de su bodega.
    if usuario.rol in (RolUsuario.ADMIN_INVENTARIO, RolUsuario.VENDEDOR):
        if usuario.rol == RolUsuario.VENDEDOR: consulta = consulta.filter(Apartado.creado_por == usuario.correo)
        if bodega_id is not None: consulta = consulta.filter(Apartado.bodega_id == bodega_id)
    else:
        # También los traslados que creó para que salgan de otra bodega, y lo
        # producido en otra bodega que viene en camino para entregarlo aquí.
        consulta = consulta.filter(or_(Apartado.bodega_id == usuario.bodega_id,
                                       and_(Apartado.traslado_a != "", Apartado.creado_por == usuario.correo),
                                       and_(Apartado.envio_estado == srv.ENVIO_EN_CAMINO,
                                            Apartado.envio_destino_bodega_id == usuario.bodega_id)))
    if estado: consulta = consulta.filter(Apartado.estado == estado)
    if estados: consulta = consulta.filter(Apartado.estado.in_(estados))
    if numero_cotizacion: consulta = consulta.filter(Apartado.numero_cotizacion.ilike(f"%{numero_cotizacion}%"))
    if recientes_dias:
        desde = datetime.now(timezone.utc) - timedelta(days=recientes_dias)
        cerradas = (EstadoApartado.ENTREGADO, EstadoApartado.CANCELADO)
        consulta = consulta.filter(or_(
            Apartado.estado.notin_(cerradas),
            func.coalesce(Apartado.fecha_entregado, Apartado.fecha_cancelado, Apartado.fecha_creacion) >= desde))
    if buscar.strip():
        termino = f"%{buscar.strip()}%"
        consulta = consulta.filter(or_(Apartado.numero_cotizacion.ilike(termino), Apartado.cliente.ilike(termino),
                                       Apartado.siigo_numero.ilike(termino)))
    codigos = [c.strip() for c in codigos if c.strip()]
    if codigos:
        consulta = consulta.filter(Apartado.items.any(or_(*[
            or_(ApartadoItem.codigo_interno.ilike(f"%{c}%"), ApartadoItem.producto.has(Producto.codigo.ilike(f"%{c}%")))
            for c in codigos])))
    propios = consulta.order_by(Apartado.fecha_creacion.desc()).all()
    if con_otras_partes and usuario.rol == RolUsuario.ADMINISTRATIVO and propios:
        numeros = {srv.numero_sin_empresa(a.numero_cotizacion).upper() for a in propios if not a.orden_interna and not a.traslado_a}
        variantes = [f"{n}{sufijo}" for n in numeros for sufijo in ("", "-AR", "-ABG")]
        otras = []
        for i in range(0, len(variantes), 500):
            otras += (
                consulta_base()
                .filter(Apartado.bodega_id != usuario.bodega_id, Apartado.estado != EstadoApartado.CANCELADO,
                        func.upper(Apartado.numero_cotizacion).in_(variantes[i:i + 500]))
                .all()
            )
        propios += otras
    return _con_faltantes(db, propios)


@router.get("/envios-en-camino", response_model=list[ApartadoResponse])
def envios_en_camino(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> list[Apartado]:
    """Lo producido en otra bodega que viene en camino a la mía (para recibirlo)."""
    return _con_faltantes(db, srv.envios_en_camino_a(db, usuario))


@router.get("/{apartado_id}", response_model=ApartadoResponse)
def obtener_apartado(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    return _con_faltantes(db, [srv.apartado_de_mi_bodega(db, apartado_id, usuario)])[0]


@router.delete("/{apartado_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def eliminar_apartado(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> None:
    srv.eliminar_apartado_cancelado(db, apartado_id, usuario)
    db.commit()


def _editar_traslado(db: Session, original: Apartado, datos: ApartadoEditar, usuario: Usuario) -> dict:
    """Traslado a San Gil: lo corrige la encargada de la bodega de donde sale
    (o Admin Inventario) mientras no se haya enviado a producción ni tenga
    salida. Conserva su número TR y su destino; sin cliente, precios ni
    Siigo. Una línea que en realidad sale de OTRA bodega pasa al mismo
    traslado en esa bodega (se le suma si ya existe ahí, o se crea); si
    todas pasan, la parte de aquí se borra."""
    if original.estado != EstadoApartado.APARTADO:
        raise HTTPException(status_code=400, detail="Este traslado ya se envió a producción o ya salió: no se puede editar.")
    if datos.otras_partes_ids:
        return _editar_traslado_completo(db, original, datos, usuario)
    limpiar = {"precio": None, "siigo_cantidad": None, "siigo_producto": "", "siigo_incluido": False}
    propias = [i.model_copy(update={**limpiar, "bodega_id": None}) for i in datos.items
               if not i.bodega_id or i.bodega_id == original.bodega_id]
    por_bodega: dict[int, list] = {}
    for linea in datos.items:
        if linea.bodega_id and linea.bodega_id != original.bodega_id:
            por_bodega.setdefault(linea.bodega_id, []).append(linea.model_copy(update={**limpiar, "id": None, "bodega_id": None}))
    numero, creador, siigo_numero = original.numero_cotizacion, original.creado_por, original.siigo_numero
    comunes = {
        "numero_cotizacion": numero, "cliente": original.cliente, "traslado_a": original.traslado_a,
        "orden_interna": False, "material_en_camino": False,
        "cliente_identificacion": "", "siigo_vendedor": None, "siigo_centro_costo": None, "otras_partes_ids": [],
    }
    # Primero lo que pasa a otras bodegas (si algo falla allá, no se toca nada aquí).
    for otra, lineas in por_bodega.items():
        bodega = db.get(Bodega, otra)
        nombre = bodega.nombre if bodega else str(otra)
        try:
            hermana = (
                db.query(Apartado)
                .filter(Apartado.bodega_id == otra, Apartado.numero_cotizacion == numero, Apartado.traslado_a != "",
                        Apartado.estado == EstadoApartado.APARTADO)
                .first()
            )
            if hermana is not None:
                actuales = [ApartadoItemEditar(
                    id=it.id, modalidad=it.modalidad, descripcion=it.descripcion, cantidad=it.cantidad,
                    codigo_interno=it.codigo_interno, medida=it.medida, producto_id=it.producto_id, rollo_id=it.rollo_id,
                    tipo_producto=it.tipo_producto or "", empresa=it.empresa_material or "",
                ) for it in hermana.items]
                srv.editar_apartado(db, hermana.id, datos.model_copy(update={
                    **comunes, "bodega_id": otra, "empresa": hermana.empresa or datos.empresa,
                    "observaciones": hermana.observaciones, "items": actuales + lineas,
                }), usuario, traslado_propio=True)
            else:
                nueva = srv.crear_apartado(db, ApartadoCrear(**{
                    **comunes, "bodega_id": otra, "empresa": datos.empresa, "items": lineas,
                    "observaciones": datos.observaciones,
                }), usuario)
                nueva.creado_por = creador or nueva.creado_por
                nueva.siigo_numero = siigo_numero
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"{nombre}: {exc.detail}") from exc
    if not propias:
        srv.quitar_parte(db, original.id, usuario, pasa_a_otra_bodega=True, traslado_propio=True)
        db.commit()
        restante = (db.query(Apartado).filter(Apartado.numero_cotizacion == numero, Apartado.traslado_a != "",
                                              Apartado.estado == EstadoApartado.APARTADO)
                    .order_by(Apartado.id.desc()).first())
        return _con_faltantes(db, [restante])[0]
    apartado = srv.editar_apartado(db, original.id, datos.model_copy(update={
        **comunes, "bodega_id": original.bodega_id, "items": propias,
    }), usuario, traslado_propio=True)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


def _editar_traslado_completo(db: Session, original: Apartado, datos: ApartadoEditar, usuario: Usuario) -> dict:
    """Admin Inventario abre el traslado completo (todas sus partes sin enviar
    a producción): cada línea dice de qué bodega sale y al guardar cada parte
    queda con las suyas. Una bodega nueva crea su parte; la que se queda sin
    líneas se borra. Todo junto o nada."""
    # Admin Inventario, o la encargada que lo creó (también las partes de otras bodegas).
    es_suyo = usuario.rol == RolUsuario.ADMINISTRATIVO and original.creado_por == usuario.correo
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and not es_suyo:
        raise HTTPException(status_code=403, detail="El traslado completo solo lo edita Admin Inventario o quien lo creó.")
    numero = original.numero_cotizacion
    partes = [original]
    for otro_id in dict.fromkeys(datos.otras_partes_ids):
        if otro_id == original.id:
            continue
        otra = db.get(Apartado, otro_id)
        if otra is None or otra.numero_cotizacion != numero or not otra.traslado_a:
            raise HTTPException(status_code=400, detail="Una de las partes no es de este traslado.")
        if es_suyo and otra.creado_por != usuario.correo and otra.bodega_id != usuario.bodega_id:
            raise HTTPException(status_code=403, detail="Una de las partes de este traslado no la creaste tú.")
        if otra.estado != EstadoApartado.APARTADO:
            raise HTTPException(status_code=400, detail="Una parte de este traslado ya se envió a producción o ya salió: no se puede editar.")
        partes.append(otra)
    parte_de_bodega: dict[int, Apartado] = {}
    for parte in partes:
        parte_de_bodega.setdefault(parte.bodega_id, parte)
    limpiar = {"precio": None, "siigo_cantidad": None, "siigo_producto": "", "siigo_incluido": False}
    por_bodega: dict[int, list] = {}
    for linea in datos.items:
        bodega = linea.bodega_id or original.bodega_id
        parte = parte_de_bodega.get(bodega)
        # Una línea que cambia de bodega entra como nueva en la parte de allá.
        conserva_id = parte is not None and linea.id is not None and any(it.id == linea.id for it in parte.items)
        por_bodega.setdefault(bodega, []).append(
            linea.model_copy(update={**limpiar, "bodega_id": None, "id": linea.id if conserva_id else None}))
    creador, siigo_numero = original.creado_por, original.siigo_numero
    comunes = {
        "numero_cotizacion": numero, "cliente": original.cliente, "traslado_a": original.traslado_a,
        "orden_interna": False, "material_en_camino": False,
        "cliente_identificacion": "", "siigo_vendedor": None, "siigo_centro_costo": None, "otras_partes_ids": [],
    }
    for bodega_id, lineas in por_bodega.items():
        bodega = db.get(Bodega, bodega_id)
        nombre = bodega.nombre if bodega else str(bodega_id)
        try:
            parte = parte_de_bodega.get(bodega_id)
            if parte is not None:
                srv.editar_apartado(db, parte.id, datos.model_copy(update={
                    **comunes, "bodega_id": bodega_id, "empresa": parte.empresa or datos.empresa, "items": lineas,
                }), usuario, traslado_propio=True)
            else:
                nueva = srv.crear_apartado(db, ApartadoCrear(**{
                    **comunes, "bodega_id": bodega_id, "empresa": datos.empresa, "items": lineas,
                    "observaciones": datos.observaciones,
                }), usuario)
                nueva.creado_por = creador or nueva.creado_por
                nueva.siigo_numero = siigo_numero
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"{nombre}: {exc.detail}") from exc
    for parte in partes:
        if parte.bodega_id not in por_bodega or parte_de_bodega.get(parte.bodega_id) is not parte:
            srv.quitar_parte(db, parte.id, usuario, pasa_a_otra_bodega=True, traslado_propio=True)
    db.commit()
    restante = (db.query(Apartado).filter(Apartado.numero_cotizacion == numero, Apartado.traslado_a != "",
                                          Apartado.estado == EstadoApartado.APARTADO)
                .order_by(Apartado.id).first())
    return _con_faltantes(db, [restante])[0]


class OrdenDeLineas(BaseModel):
    item_ids: list[int] = Field(min_length=1)


@router.put("/{apartado_id}/orden-lineas",
            dependencies=[Depends(requiere_rol(RolUsuario.VENDEDOR, RolUsuario.ADMIN_INVENTARIO))])
def ordenar_lineas(
    apartado_id: int, datos: OrdenDeLineas, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Solo acomoda el orden de las líneas (así sale en la hoja impresa y en
    Siigo): no cambia cantidades, apartados ni stock. Las líneas pueden ser de
    cualquier parte (bodega) de la misma cotización."""
    apartado = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    numero = srv.numero_sin_empresa(apartado.numero_cotizacion).upper()
    items = db.query(ApartadoItem).filter(ApartadoItem.id.in_(datos.item_ids)).all()
    if len(items) != len(set(datos.item_ids)):
        raise HTTPException(status_code=404, detail="Alguna línea ya no existe. Recarga la página.")
    for item in items:
        parte = srv.apartado_de_mi_bodega(db, item.apartado_id, usuario) if item.apartado_id != apartado.id else apartado
        if srv.numero_sin_empresa(parte.numero_cotizacion).upper() != numero:
            raise HTTPException(status_code=400, detail="Esa línea es de otra cotización.")
    posicion = {item_id: k for k, item_id in enumerate(datos.item_ids)}
    for item in items:
        item.orden = posicion[item.id]
    db.commit()
    return {"ok": True}


@router.put("/{apartado_id}", response_model=ApartadoResponse,
            dependencies=[Depends(requiere_rol(RolUsuario.VENDEDOR, RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def editar_apartado(
    apartado_id: int, datos: ApartadoEditar, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> Apartado:
    # Ya aprobada, solo Admin Inventario la corrige.
    actual = db.get(Apartado, apartado_id)
    if (actual is not None and usuario.rol != RolUsuario.ADMIN_INVENTARIO
            and srv.necesita_aprobacion(actual) and srv.esta_aprobada(db, actual)):
        raise HTTPException(status_code=403, detail=(
            f"La cotización {actual.numero_cotizacion} ya está aprobada: solo Admin Inventario la puede editar."))
    exigir_linea_de_capuchon(db, datos.items)
    precios.revisar_cotizacion(db, datos, usuario)
    resultado = _editar_apartado(apartado_id, datos, db, usuario)
    numero = resultado.get("numero_cotizacion") if isinstance(resultado, dict) else getattr(resultado, "numero_cotizacion", "")
    _revisar_importaciones(db, {numero} if numero else set())
    return resultado


def _editar_apartado(apartado_id: int, datos: ApartadoEditar, db: Session, usuario: Usuario) -> Apartado:
    """El vendedor (las suyas) o Admin Inventario (cualquiera, y sus órdenes internas) corrige una cotización activa (ver srv.editar_apartado).
    Las líneas que salen de OTRA bodega se pasan a la misma cotización en esa
    bodega: se le suman si ya existe ahí, o se crea. Todo junto o nada."""
    # Una cotización no se vuelve orden interna ni al revés.
    original = srv.apartado_de_mi_bodega(db, apartado_id, usuario, traslado_propio=True)
    if original.traslado_a:
        return _editar_traslado(db, original, datos, usuario)
    if usuario.rol == RolUsuario.ADMINISTRATIVO:
        # Sus órdenes internas (de su bodega) sí, mientras no estén en producción; todo en su bodega.
        if not original.orden_interna:
            raise HTTPException(status_code=403, detail="Las cotizaciones las edita el vendedor o Admin Inventario.")
        if datos.otras_partes_ids or any(getattr(i, "bodega_id", None) and i.bodega_id != usuario.bodega_id for i in datos.items):
            raise HTTPException(status_code=403, detail="Tus órdenes internas son solo de tu bodega.")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO:
        _exigir_que_no_este_en_produccion(db, original, datos.otras_partes_ids)
    datos = datos.model_copy(update={"orden_interna": original.orden_interna})
    # La que va a Siigo conserva el número que le dio Siigo (o el provisional)
    # y su empresa: los cambios se pasan a esa misma cotización de Siigo.
    de_siigo = siigo_cotizacion.es_de_siigo(original)
    siigo_id_antes = original.siigo_id
    if de_siigo:
        if datos.empresa != original.empresa:
            raise HTTPException(status_code=400, detail="Esta cotización ya es del Siigo de su empresa: no se le puede cambiar la empresa.")
        datos = datos.model_copy(update={"numero_cotizacion": srv.numero_sin_empresa(original.numero_cotizacion)})
    # Si le cambian el número o la empresa, que no choque con otra cotización de
    # esa empresa. Sus propias partes no cuentan, tampoco las que ya terminaron
    # (ej. la de Ricaurte en "Pendientes por dar salida", que no viene al editar).
    sus_partes = [apartado_id, *datos.otras_partes_ids]
    if datos.empresa == original.empresa and srv.numero_base(datos.numero_cotizacion) == srv.numero_base(original.numero_cotizacion):
        base = srv.numero_base(original.numero_cotizacion)
        sus_partes += [a.id for a in db.query(Apartado).filter(
            Apartado.empresa == original.empresa, Apartado.numero_cotizacion.like(f"{base}%"))
            if srv.numero_base(a.numero_cotizacion) == base]
    srv.exigir_numero_libre_en_la_empresa(db, datos.numero_cotizacion, datos.empresa, excepto=sus_partes)
    if datos.items:
        apartado = _editar_cotizacion_completa(db, apartado_id, datos, usuario)
        if de_siigo:
            siigo_cotizacion.sincronizar(db, apartado, usuario)
            apartado = db.get(Apartado, apartado.id)
            siigo_cotizacion.guardar_o_deshacer_en_siigo(db, apartado, siigo_id_antes)
        else:
            db.commit()
        db.refresh(apartado)
        return _con_faltantes(db, [apartado])[0]
    bodega = srv.bodega_de_consulta(db, usuario, datos.bodega_id)
    propias = [linea for linea in datos.items if not linea.bodega_id or linea.bodega_id == bodega]
    por_bodega: dict[int, list] = {}
    for linea in datos.items:
        if linea.bodega_id and linea.bodega_id != bodega:
            # Una línea que ya existía y cambia de bodega sale de esta
            # cotización (si ya tuvo salida, editar_apartado no lo permite)
            # y entra como línea nueva en la otra.
            por_bodega.setdefault(linea.bodega_id, []).append(linea.model_copy(update={"id": None, "bodega_id": None}))
    if not propias:
        # Se quitaron todas las líneas de esta parte (o todas pasan a otra
        # bodega): la parte se borra y queda lo de las otras bodegas.
        origen = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
        numero, bodega_nombre, creador = origen.numero_cotizacion, origen.bodega_nombre, origen.creado_por
        srv.quitar_parte(db, apartado_id, usuario, pasa_a_otra_bodega=bool(por_bodega))
        _pasar_a_otras_bodegas(db, numero, bodega_nombre, por_bodega, datos, usuario, creador)
        db.commit()
        restante = (
            db.query(Apartado)
            .filter(Apartado.numero_cotizacion.in_([numero, srv.numero_base(numero)]) | Apartado.numero_cotizacion.like(f"{srv.numero_base(numero)}-%"),
                    Apartado.estado.in_(srv.ESTADOS_RESERVA_ACTIVA))
            .order_by(Apartado.id)
            .first()
        )
        if restante is None:
            raise HTTPException(status_code=500, detail="No se encontró la otra parte de la cotización.")
        if de_siigo:
            siigo_cotizacion.sincronizar(db, restante, usuario)
            siigo_cotizacion.guardar_o_deshacer_en_siigo(db, restante, siigo_id_antes)
            restante = db.get(Apartado, restante.id)
        return _con_faltantes(db, [restante])[0]
    apartado = srv.editar_apartado(db, apartado_id, datos.model_copy(update={"items": propias}), usuario)
    _pasar_a_otras_bodegas(db, apartado.numero_cotizacion, apartado.bodega_nombre, por_bodega, datos, usuario, apartado.creado_por)
    if de_siigo:
        siigo_cotizacion.sincronizar(db, apartado, usuario)
        apartado = db.get(Apartado, apartado.id)
        siigo_cotizacion.guardar_o_deshacer_en_siigo(db, apartado, siigo_id_antes)
    else:
        db.commit()
    db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


ESTADOS_SIN_EDICION = (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION)


def _exigir_que_no_este_en_produccion(db: Session, original: Apartado, otras_partes_ids: list[int]) -> None:
    """Regla del negocio: una cotización que ya se envió a producción (o que
    Planta ya está produciendo) solo la corrige Admin Inventario; el vendedor
    ya no. Cuenta cualquiera de sus partes (la misma cotización en otra bodega)."""
    numero = srv.numero_sin_empresa(original.numero_cotizacion)
    partes = db.query(Apartado).filter(
        Apartado.estado.in_(ESTADOS_SIN_EDICION),
        (Apartado.id.in_([original.id, *otras_partes_ids]))
        | ((Apartado.empresa == original.empresa) & Apartado.numero_cotizacion.like(f"{numero}%")),
    ).all()
    if any(p.id == original.id or p.id in otras_partes_ids or srv.numero_sin_empresa(p.numero_cotizacion) == numero
           for p in partes):
        raise HTTPException(
            status_code=400,
            detail="Esta cotización ya se envió a producción: solo Admin Inventario la puede corregir.",
        )


def _editar_cotizacion_completa(db: Session, apartado_id: int, datos: ApartadoEditar, usuario: Usuario) -> Apartado:
    """El vendedor o Admin Inventario edita la cotización completa (todas sus partes a la
    vez): cada línea dice de qué bodega y de qué empresa sale y aquí se
    reparte, una parte por bodega (la empresa del material queda en cada
    línea). La parte que se queda sin líneas se borra, la nueva se crea y
    las demás se editan. Lo que se reduce va primero, para que lo que se
    libera alcance a lo que aumenta en otra parte. Sin commit: todo junto o nada."""
    principal = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    partes = [principal]
    for otro_id in dict.fromkeys(datos.otras_partes_ids):
        if otro_id == apartado_id:
            continue
        parte = srv.apartado_de_mi_bodega(db, otro_id, usuario)
        if srv.numero_sin_empresa(parte.numero_cotizacion) != srv.numero_sin_empresa(principal.numero_cotizacion):
            raise HTTPException(status_code=400, detail="Las partes no son de la misma cotización. Recarga e intenta de nuevo.")
        if parte.bodega_id in {p.bodega_id for p in partes}:
            raise HTTPException(
                status_code=400,
                detail=f"La cotización tiene dos partes en {parte.bodega_nombre} ({parte.numero_cotizacion} y otra): "
                "edítalas por separado.",
            )
        partes.append(parte)
    if any(p.estado not in srv.ESTADOS_RESERVA_ACTIVA for p in partes):
        raise HTTPException(status_code=400, detail="Solo se pueden editar cotizaciones activas (no terminadas, entregadas ni anuladas).")
    if not datos.items:
        raise HTTPException(status_code=400, detail="La cotización debe tener al menos un producto solicitado.")

    bodega_principal = srv.bodega_de_consulta(db, usuario, datos.bodega_id)
    parte_de_item = {item.id: parte for parte in partes for item in parte.items}
    por_parte: dict[int, list] = {}
    for linea in datos.items:
        clave = linea.bodega_id or bodega_principal
        if linea.id:
            duena = parte_de_item.get(linea.id)
            if duena is None:
                raise HTTPException(status_code=400, detail="Alguna línea no pertenece a esta cotización. Recarga e intenta de nuevo.")
            if duena.bodega_id != clave:
                # Cambió de bodega: sale de su parte y entra como nueva en la otra.
                linea = linea.model_copy(update={"id": None})
        por_parte.setdefault(clave, []).append(linea.model_copy(update={"bodega_id": None}))

    nombres = {b.id: b.nombre for b in db.query(Bodega)}
    parte_por_clave = {p.bodega_id: p for p in partes}
    base_nueva = srv.numero_sin_empresa(datos.numero_cotizacion)

    def numero(clave: int) -> str:
        """El número de la cotización (con el nuevo si se cambió). Una parte
        vieja "-AR"/"-ABG" pasa al número sin sufijo: ya es la misma cotización."""
        existente = parte_por_clave.get(clave)
        # "-SAL" (ver importar_cotizaciones): lo que ya salió va aparte de lo pendiente.
        if existente is not None and existente.numero_cotizacion.strip().upper().endswith("-SAL"):
            return f"{base_nueva}-SAL"
        return base_nueva

    def con_parte(nombre: str, accion):
        try:
            return accion()
        except HTTPException as exc:
            if len(partes) == 1 and len(por_parte) == 1:
                raise
            raise HTTPException(status_code=exc.status_code, detail=f"{nombre}: {exc.detail}") from exc

    # Lo de Siigo de la cotización, ANTES de borrar partes: si todas las líneas
    # se pasan a otra bodega, la parte nueva sigue siendo la MISMA cotización de
    # Siigo (antes quedaba sin su id y al guardar se creaba otra en Siigo:
    # la 4189 editada quedó como 4190).
    con_siigo = next((p for p in partes if p.siigo_id), None)
    siigo_de_la_cotizacion = None if con_siigo is None else {
        "siigo_id": con_siigo.siigo_id, "siigo_numero": con_siigo.siigo_numero, "siigo_total": con_siigo.siigo_total,
        "fecha_siigo": con_siigo.fecha_siigo, "siigo_pendiente": con_siigo.siigo_pendiente,
    }

    # 1. Las partes que quedan sin líneas se borran (su material queda libre).
    for clave, parte in parte_por_clave.items():
        if clave not in por_parte:
            con_parte(parte.bodega_nombre, lambda: srv.quitar_parte(db, parte.id, usuario, pasa_a_otra_bodega=True))

    # 2. Las que siguen se editan, primero las que piden menos que antes.
    def cambio(clave: int) -> float:
        parte = parte_por_clave[clave]
        antes = sum((it.metros_requeridos or 0) if it.modalidad == ModalidadApartado.POR_ROLLO else it.cantidad for it in parte.items)
        despues = sum(srv.metros_de_linea(l.cantidad, l.medida, l.tipo_producto, l.descripcion) if l.modalidad == ModalidadApartado.POR_ROLLO else l.cantidad
                      for l in por_parte[clave])
        return despues - antes
    for clave in sorted((c for c in parte_por_clave if c in por_parte), key=cambio):
        parte = parte_por_clave[clave]
        cambios = datos.model_copy(update={
            "bodega_id": clave, "items": por_parte[clave], "otras_partes_ids": [],
            "numero_cotizacion": numero(clave),
            "observaciones": datos.observaciones if parte.id == principal.id else parte.observaciones,
        })
        con_parte(parte.bodega_nombre, lambda: srv.editar_apartado(db, parte.id, cambios, usuario))

    # 3. Las partes nuevas (otra bodega) se crean.
    nuevas = []
    for clave, lineas in por_parte.items():
        if clave in parte_por_clave:
            continue
        nombre = nombres.get(clave, str(clave))
        nuevas.append(con_parte(nombre, lambda: srv.crear_apartado(db, ApartadoCrear(
            bodega_id=clave, material_en_camino=datos.material_en_camino, numero_cotizacion=numero(clave),
            empresa=datos.empresa, cliente=datos.cliente,
            observaciones=f"Parte de la cotización {base_nueva} con material de {nombre}.",
            items=lineas, cliente_identificacion=datos.cliente_identificacion, siigo_iva=datos.siigo_iva,
            siigo_retefuente=datos.siigo_retefuente, siigo_vendedor=datos.siigo_vendedor,
            siigo_centro_costo=datos.siigo_centro_costo,
        ), usuario)))
        # Sigue siendo del vendedor que la creó (si no, al moverla Admin
        # Inventario de bodega, el vendedor dejaba de verla).
        nuevas[-1].creado_por = principal.creado_por
        if siigo_de_la_cotizacion:
            for campo, valor in siigo_de_la_cotizacion.items():
                setattr(nuevas[-1], campo, valor)
    db.flush()
    principal_sigue = next((p for c, p in parte_por_clave.items() if p.id == principal.id and c in por_parte), None)
    if principal_sigue is not None:
        return principal_sigue
    restantes = [p for c, p in parte_por_clave.items() if c in por_parte] + nuevas
    return restantes[0]


def _pasar_a_otras_bodegas(
    db: Session, numero: str, bodega_nombre: str, por_bodega: dict[int, list], datos: ApartadoEditar, usuario: Usuario,
    creado_por: str,
) -> None:
    """Las líneas que al editar pasan a otra bodega se suman a la misma
    cotización en esa bodega, o se crea ahí."""
    for otra, lineas in por_bodega.items():
        nombre = db.get(Bodega, otra).nombre if db.get(Bodega, otra) else str(otra)
        try:
            hermana = (
                db.query(Apartado)
                .filter(Apartado.bodega_id == otra, Apartado.numero_cotizacion == numero,
                        Apartado.estado.in_(srv.ESTADOS_RESERVA_ACTIVA))
                .first()
            )
            if hermana is not None:
                actuales = [
                    ApartadoItemEditar(
                        id=it.id, modalidad=it.modalidad, descripcion=it.descripcion, cantidad=it.cantidad,
                        codigo_interno=it.codigo_interno, medida=it.medida, producto_id=it.producto_id, rollo_id=it.rollo_id,
                    )
                    for it in hermana.items
                ]
                srv.editar_apartado(db, hermana.id, ApartadoEditar(
                    bodega_id=otra, material_en_camino=datos.material_en_camino, numero_cotizacion=hermana.numero_cotizacion,
                    empresa=hermana.empresa or datos.empresa, cliente=hermana.cliente, observaciones=hermana.observaciones,
                    orden_interna=hermana.orden_interna, items=actuales + lineas,
                ), usuario)
            else:
                nueva = srv.crear_apartado(db, ApartadoCrear(
                    bodega_id=otra, material_en_camino=datos.material_en_camino, numero_cotizacion=numero,
                    empresa=datos.empresa, cliente=datos.cliente, orden_interna=datos.orden_interna,
                    observaciones=f"Parte de la cotización {numero} de {bodega_nombre} "
                    f"con material de {nombre}.",
                    items=lineas,
                ), usuario)
                nueva.creado_por = creado_por or nueva.creado_por
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"{nombre}: {exc.detail}") from exc


@router.get("/items/{item_id}/stock-para-completar", response_model=StockParaCompletarResponse,
            dependencies=[Depends(requiere_rol(RolUsuario.JEFE_PLANTA, RolUsuario.ADMIN_INVENTARIO))])
def consultar_stock_para_completar(
    item_id: int, busqueda: str = "", db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Tejas (u otro producto) de stock con las que Planta puede completar una
    línea en vez de producir todas sus unidades."""
    return srv.stock_para_completar(db, item_id, usuario, busqueda)


@router.post("/items/{item_id}/completar-con-stock", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.JEFE_PLANTA, RolUsuario.ADMIN_INVENTARIO))])
def completar_linea_con_stock(
    item_id: int, datos: CompletarConStockRequest, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> Apartado:
    """Ej. 13 de 14 tejas se producen y 1 sale de stock: ver srv.completar_con_stock."""
    apartado = srv.completar_con_stock(db, item_id, datos.producto_id, datos.cantidad, usuario, hay_fisico=datos.hay_fisico)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.post("/items/{item_id}/devolver-a-bodega", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def devolver_linea_a_bodega(item_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Línea de stock descontada que no salió: vuelve a la bodega (ver srv.devolver_linea_a_bodega)."""
    apartado = srv.devolver_linea_a_bodega(db, item_id, usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.post("/{apartado_id}/separar", response_model=ApartadoResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def separar_apartado(
    apartado_id: int, datos: SepararApartadoRequest, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> Apartado:
    """El cliente no se lleva todo (o el carro solo se lleva una parte): lo
    elegido pasa a una cotización nueva (ver srv.separar_apartado). La
    encargada de la bodega solo puede con producción terminada. Devuelve la
    cotización nueva."""
    nueva = srv.separar_apartado(db, apartado_id, datos, usuario)
    # Pasó a una cotización que ya está en Siigo (otra bodega, mismo número):
    # el cobro se pasa con las líneas, en las dos de Siigo. A un número nuevo
    # no: solo se dividió el despacho y Siigo sigue cobrando en la original.
    original = db.get(Apartado, apartado_id)
    if nueva.siigo_id and original is not None and original.siigo_id and original.siigo_id != nueva.siigo_id:
        siigo_cotizacion.sincronizar(db, original, usuario)
        siigo_cotizacion.sincronizar(db, nueva, usuario)
    db.commit(); db.refresh(nueva)
    return _con_faltantes(db, [nueva])[0]


@router.post("/{apartado_id}/unir", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def unir_apartado(
    apartado_id: int, datos: UnirApartadoRequest, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> Apartado:
    """Lo contrario de Separar: la otra cotización pasa sus líneas a esta y
    queda anulada (ver srv.unir_apartado). Devuelve esta cotización."""
    apartado = srv.unir_apartado(db, apartado_id, datos, usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.patch("/{apartado_id}/cancelar", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.ADMINISTRATIVO))])
def cancelar_apartado(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    # La encargada de la bodega solo anula sus traslados a San Gil; las cotizaciones, Admin Inventario.
    # ...y sus órdenes internas, mientras sigan «Apartado» (no enviadas a producción).
    if usuario.rol == RolUsuario.ADMINISTRATIVO:
        propia = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
        if propia.orden_interna:
            if propia.estado != EstadoApartado.APARTADO:
                raise HTTPException(status_code=400, detail="Esta orden ya se envió a producción: la anula Admin Inventario.")
        elif not propia.traslado_a:
            raise HTTPException(status_code=403, detail="Las cotizaciones las anula Admin Inventario.")
    apartado = srv.cancelar_apartado(db, apartado_id, usuario)
    if apartado.siigo_id:
        _anular_en_siigo(db, apartado, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


class CopiarConNitRequest(BaseModel):
    cliente_identificacion: str = Field(min_length=1, max_length=20)
    # Nombre del cliente de ese NIT ("" = el mismo de la cotización).
    cliente: str = Field(default="", max_length=150)


@router.post("/{apartado_id}/copiar-con-nit", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.VENDEDOR, RolUsuario.ADMIN_INVENTARIO))])
def copiar_con_otro_nit(apartado_id: int, datos: CopiarConNitRequest, db: Session = Depends(get_db),
                        usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Siigo no deja cambiar el cliente de una cotización ya creada: se crea
    una nueva igual (mismas líneas, bodegas, precios e impuestos) con el NIT
    correcto, Siigo le da su número (ej. 4151) y queda enlazada con ella. La
    vieja (ej. 4150) se anula en el programa y su material pasa a la nueva;
    sigue enlazada con la suya de Siigo, que se anula allá a mano. Todo o
    nada: si Siigo no crea la nueva, la vieja queda como estaba."""
    original = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    if original.orden_interna or original.traslado_a or not original.siigo_id:
        raise HTTPException(status_code=400, detail="Solo una cotización que ya está en Siigo se copia con otro NIT.")
    nit = re.sub(r"[^0-9A-Za-z]", "", datos.cliente_identificacion)
    if not nit:
        raise HTTPException(status_code=400, detail="Escribe el NIT o la cédula correcta.")
    # Con el mismo NIT también se puede: sirve para rehacerla y agregarle líneas.
    mismo_nit = nit == re.sub(r"[^0-9A-Za-z]", "", original.cliente_identificacion or "")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and srv.esta_aprobada(db, original):
        raise HTTPException(status_code=403, detail=(
            f"La cotización {original.numero_cotizacion} ya está aprobada: solo Admin Inventario la puede copiar."))
    partes = siigo_cotizacion.partes_de_la_cotizacion(db, original) or [original]
    if any(p.estado != EstadoApartado.APARTADO for p in partes):
        raise HTTPException(status_code=400, detail=(
            "Solo se copia con otro NIT mientras está «Apartado» (ninguna parte enviada a producción ni entregada)."))
    numero_viejo, siigo_viejo = original.numero_cotizacion, original.siigo_numero or original.numero_cotizacion
    lineas_por_parte = [(p, sorted(p.items, key=lambda it: it.id)) for p in partes]
    # 1. La vieja se anula primero: así su material queda libre para la nueva.
    for parte in partes:
        srv.cancelar_apartado(db, parte.id, usuario)
    db.flush()
    # 2. La nueva, parte por parte (misma bodega de cada una), con número provisional.
    provisional = f"PEND-{secrets.token_hex(6)}"
    creados = []
    for parte, lineas in lineas_por_parte:
        nueva = ApartadoCrear(
            bodega_id=parte.bodega_id, numero_cotizacion=provisional, empresa=parte.empresa,
            cliente=(datos.cliente.strip() or parte.cliente or ""),
            observaciones=(parte.observaciones or ""),
            cliente_identificacion=nit, siigo_iva=parte.siigo_iva, siigo_retefuente=parte.siigo_retefuente,
            siigo_vendedor=parte.siigo_vendedor, siigo_centro_costo=parte.siigo_centro_costo,
            items=[ApartadoItemCrear(
                modalidad=ModalidadApartado(it.modalidad), descripcion=it.descripcion or "", cantidad=it.cantidad,
                codigo_interno=None if it.rollo_id else it.codigo_interno, medida=None if it.rollo_id else it.medida,
                tipo_producto=it.tipo_producto or "", producto_id=it.producto_id, rollo_id=it.rollo_id,
                empresa=it.empresa_material or "", precio=it.precio, siigo_cantidad=it.siigo_cantidad,
                siigo_producto=it.siigo_producto or "", siigo_incluido=bool(it.siigo_incluido),
            ) for it in lineas],
        )
        creados.append(srv.crear_apartado(db, nueva, usuario))
    # 3. A Siigo: si no la crea, se deshace todo (la vieja sigue como estaba).
    _subir_recien_creada_a_siigo(db, creados, usuario)
    db.refresh(creados[0])
    if creados[0].siigo_pendiente or not creados[0].siigo_id:
        motivo = creados[0].siigo_error or "Siigo no creó la cotización."
        db.rollback()
        raise HTTPException(status_code=502, detail=(
            f"No se copió: {motivo} La {numero_viejo} quedó como estaba. Si Siigo estaba lento, revisa en Siigo "
            "que no se haya creado antes de volver a intentarlo."))
    numero_nuevo = creados[0].numero_cotizacion
    for parte in partes:
        parte.siigo_error = f"Recuerda anular {siigo_viejo} en Siigo: se copió como {numero_nuevo}" + ("." if mismo_nit else f" con el NIT {nit}.")
        parte.observaciones = ((parte.observaciones + " · ") if parte.observaciones else "") + (
            f"Copiada como {numero_nuevo}." if mismo_nit
            else f"Copiada como {numero_nuevo} con el NIT {nit} (la {numero_viejo} tenía otro NIT).")
    for parte in creados:
        parte.observaciones = ((parte.observaciones + " · ") if parte.observaciones else "") + (
            f"Copia de la {numero_viejo}; esa quedó anulada." if mismo_nit
            else f"Copia de la {numero_viejo} (tenía otro NIT); esa quedó anulada.")
    siigo_cotizacion.guardar_o_deshacer_en_siigo(db, creados[0], "")
    _revisar_importaciones(db, {numero_nuevo})
    nueva = db.query(Apartado).options(
        selectinload(Apartado.items).selectinload(ApartadoItem.producciones),
        selectinload(Apartado.items).selectinload(ApartadoItem.rollo),
        selectinload(Apartado.items).selectinload(ApartadoItem.producto),
    ).filter(Apartado.id == creados[0].id).populate_existing().one()
    return _con_faltantes(db, [nueva])[0]


def _anular_en_siigo(db: Session, anulada: Apartado, usuario: Usuario) -> None:
    """La API de Siigo no anula cotizaciones (solo las borra, y borrarla la
    pierde allá): la anulada NO se toca en Siigo y se avisa que la anulen a
    mano. Si era solo una parte (otra bodega sigue activa), en Siigo se
    actualiza sin esas líneas."""
    db.flush()
    activas = siigo_cotizacion.partes_de_la_cotizacion(db, anulada)
    if activas:
        siigo_cotizacion.sincronizar(db, activas[0], usuario)
        return
    anulada.siigo_error = (f"Recuerda anular {anulada.siigo_numero} en Siigo: el programa no la toca allá "
                           "(Siigo no deja anular cotizaciones desde otro programa).")


@router.patch("/{apartado_id}/enviar-a-produccion", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def enviar_a_produccion(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    apartado = srv.enviar_a_produccion(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/aprobar", response_model=ApartadoResponse)
def aprobar(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(requiere_permiso("aprobar"))) -> Apartado:
    apartado = srv.aprobar_cotizacion(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/quitar-aprobacion", response_model=ApartadoResponse)
def quitar_aprobacion(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(requiere_permiso("aprobar"))) -> Apartado:
    apartado = srv.quitar_aprobacion(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/autorizar-despacho", response_model=ApartadoResponse)
def autorizar_despacho(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(requiere_permiso("aprobar"))) -> Apartado:
    apartado = srv.autorizar_despacho(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/quitar-autorizacion-despacho", response_model=ApartadoResponse)
def quitar_autorizacion_despacho(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(requiere_permiso("aprobar"))) -> Apartado:
    apartado = srv.quitar_autorizacion_despacho(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/quitar-de-produccion", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def quitar_de_produccion(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    apartado = srv.quitar_de_produccion(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/marcar-terminado", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.JEFE_PLANTA))])
def marcar_produccion_terminada(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    apartado = srv.marcar_produccion_terminada(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.patch("/{apartado_id}/confirmar-separacion-stock", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.JEFE_PLANTA))])
def confirmar_separacion_stock(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    apartado = srv.confirmar_separacion_stock(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


class CotizacionSiigoTrasladoRequest(BaseModel):
    numero: str = Field(default="", max_length=30)


@router.patch("/{apartado_id}/cotizacion-siigo-traslado", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def conectar_cotizacion_siigo_traslado(apartado_id: int, datos: CotizacionSiigoTrasladoRequest,
                                       db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Conecta (o cambia, o quita con "") la cotización hecha directo en Siigo
    de un traslado ya creado, en cualquier estado menos anulado. Solo la
    escribe en el traslado: nunca toca Siigo. La pueden poner Admin
    Inventario, la bodega de donde sale y la encargada que lo creó."""
    apartado = db.get(Apartado, apartado_id)
    if apartado is None or not apartado.traslado_a:
        raise HTTPException(status_code=404, detail="Traslado no encontrado.")
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and apartado.bodega_id != usuario.bodega_id and apartado.creado_por != usuario.correo:
        raise HTTPException(status_code=404, detail="Traslado no encontrado.")
    if apartado.estado == EstadoApartado.CANCELADO:
        raise HTTPException(status_code=400, detail="Este traslado está anulado.")
    # Todas las partes del mismo traslado (ej. una en Santander y otra en Maxitejas).
    numero = srv.numero_siigo_de_traslado(db, datos.numero, excepto_numero=apartado.numero_cotizacion)
    for parte in db.query(Apartado).filter(Apartado.numero_cotizacion == apartado.numero_cotizacion, Apartado.traslado_a != "",
                                           Apartado.estado != EstadoApartado.CANCELADO):
        parte.siigo_numero = numero
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.post("/{apartado_id}/salida-traslado", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def salida_de_traslado(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Sale el camión con un traslado a una bodega sin inventario (San Gil):
    se descuentan sus productos de stock y sus rollos (enteros) y queda
    Entregado. La encargada de la bodega solo los de la suya."""
    apartado = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    if not apartado.traslado_a:
        raise HTTPException(status_code=400, detail="Esta no es un traslado: dale la salida como a una cotización.")
    # Con tejas por producir (material por rollo), el traslado pasa por
    # Planta: al marcarlo terminado ya se descontó el stock, así que aquí
    # solo sale el camión (y los rollos completos, si los lleva).
    if apartado.estado == EstadoApartado.PRODUCCION_TERMINADA:
        apartado.estado = EstadoApartado.ENTREGADO
        apartado.fecha_entregado = datetime.now(timezone.utc)
        db.commit(); db.refresh(apartado)
        return _con_faltantes(db, [apartado])[0]
    if apartado.estado not in srv.ESTADOS_RESERVA_ACTIVA:
        raise HTTPException(status_code=400, detail="Este traslado ya salió o está anulado.")
    por_producir = [it for it in apartado.items if it.modalidad == ModalidadApartado.POR_ROLLO and not it.rollo_id
                    and (it.metros_requeridos or 0) - (it.metros_consumidos or 0) > 0.005]
    if por_producir and apartado.estado == EstadoApartado.APARTADO:
        raise HTTPException(status_code=400, detail="Este traslado tiene material por producir: primero envíalo a producción.")
    if apartado.estado != EstadoApartado.APARTADO and not apartado.salida_pendiente:
        raise HTTPException(status_code=400, detail="Este traslado está en producción: se le da salida cuando Planta lo termine.")
    rollos = [{"item_id": it.id, "referencia": it.rollo.identificador_rollo, "metros": max(it.rollo.metros_disponibles, 0.01)}
              for it in apartado.items if it.rollo_id and (it.metros_requeridos or 0) - (it.metros_consumidos or 0) > 0.005]
    stock = [it.id for it in apartado.items if it.modalidad == ModalidadApartado.POR_STOCK and not it.stock_descontado]
    if rollos or stock:
        apartado = registrar_salida(db, apartado.id, RegistrarSalidaRequest(rollos=rollos, items_stock=stock), usuario)
    if apartado.estado != EstadoApartado.ENTREGADO:
        apartado.estado = EstadoApartado.ENTREGADO
        apartado.fecha_entregado = datetime.now(timezone.utc)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


def _salida_de_rollos_completos(db: Session, apartado: Apartado, usuario: Usuario) -> Apartado:
    """La bodega le da "Salida" a una cotización que Planta ya terminó y solo
    espera sus rollos completos: el rollo ya está escogido en la línea, así que
    sale entero sin escribir nada (o cambia de dueño si el cliente es la otra
    empresa). Si falta saber de qué rollo salió una lámina (cotización vieja
    del Excel), eso lo cierra Admin Inventario con "Registrar salida"."""
    pendientes = [it for it in apartado.items if it.modalidad == ModalidadApartado.POR_ROLLO
                  and (it.metros_requeridos or 0) - (it.metros_consumidos or 0) > 0.005]
    if any(not it.rollo_id for it in pendientes):
        raise HTTPException(
            status_code=400,
            detail="Falta saber de qué rollo salió la lámina de esta cotización: Admin Inventario le da la salida con \"Registrar salida\".",
        )
    rollos = [{"item_id": it.id, "referencia": it.rollo.identificador_rollo, "metros": max(it.rollo.metros_disponibles, 0.01)}
              for it in pendientes]
    if rollos:
        apartado = registrar_salida(db, apartado.id, RegistrarSalidaRequest(rollos=rollos), usuario)
    if apartado.estado != EstadoApartado.ENTREGADO:
        apartado.estado = EstadoApartado.ENTREGADO
        apartado.fecha_entregado = datetime.now(timezone.utc)
    return apartado


@router.patch("/{apartado_id}/enviar-a-bodega", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def enviar_a_bodega(apartado_id: int, datos: EnviarABodegaRequest, db: Session = Depends(get_db),
                    usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Lo producido aquí se entrega en otra bodega: queda en camino hasta que la reciban.
    Si la cotización ya tiene su parte en esa bodega, devuelve esa parte (ahí quedó)."""
    apartado = srv.enviar_parte_a_bodega(db, apartado_id, bodega_destino_id=datos.bodega_destino_id,
                                         transporta=datos.transporta, observaciones=datos.observaciones, usuario=usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.patch("/{apartado_id}/recibir-envio", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def recibir_envio(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Llegó lo que mandó la otra bodega: la parte pasa a esta bodega, que le da la Salida."""
    apartado = srv.recibir_envio(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.patch("/{apartado_id}/marcar-entregado", response_model=ApartadoResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def marcar_entregado(apartado_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    pendiente = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    srv._exigir_que_haya_llegado(pendiente)
    if not pendiente.orden_interna:
        srv.exigir_despacho_autorizado(db, pendiente)
    if pendiente.salida_pendiente and pendiente.estado in srv.ESTADOS_RESERVA_ACTIVA:
        apartado = _salida_de_rollos_completos(db, pendiente, usuario)
        db.commit(); db.refresh(apartado)
        return apartado
    apartado = srv.marcar_entregado(db, apartado_id, usuario)
    db.commit(); db.refresh(apartado)
    return apartado


@router.post("/{apartado_id}/material-cliente", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO, RolUsuario.VENDEDOR))])
def recibir_material_cliente(apartado_id: int, datos: RecibirMaterialClienteRequest, db: Session = Depends(get_db),
                             usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Fabricación con material del cliente: llegó su rollo (o un pedazo)."""
    maquila.recibir_material(db, apartado_id, datos, usuario)
    db.commit()
    apartado = db.get(Apartado, apartado_id)
    db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


@router.post("/{apartado_id}/material-cliente/devolver", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO, RolUsuario.VENDEDOR))])
def devolver_material_cliente(apartado_id: int, datos: DevolverMaterialClienteRequest, db: Session = Depends(get_db),
                              usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Lo que sobró del material del cliente se le devuelve."""
    apartado = maquila.devolver_sobrante(db, apartado_id, datos.observaciones, usuario)
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]


class ConversionDeLinea(BaseModel):
    item_id: int
    convertir_en: str
    bodega_conversion_id: int | None = None


class DefinirConversionRequest(BaseModel):
    lineas: list[ConversionDeLinea]


@router.post("/{apartado_id}/definir-conversion", response_model=ApartadoResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def definir_conversion(apartado_id: int, datos: DefinirConversionRequest, db: Session = Depends(get_db),
                       usuario: Usuario = Depends(usuario_actual)) -> Apartado:
    """Orden interna cuya lámina lisa se produjo sin decir en qué se convierte
    (la orden se cerró sola): Admin Inventario dice ahora caballete o flanche y
    qué bodega la convierte. La orden vuelve a quedar abierta hasta que esa
    Planta convierta las láminas (ver produccion.conversiones_pendientes)."""
    apartado = srv.apartado_de_mi_bodega(db, apartado_id, usuario)
    if not apartado.orden_interna:
        raise HTTPException(status_code=400, detail="Solo una orden de producción interna lleva lámina lisa para convertir.")
    if apartado.estado == EstadoApartado.CANCELADO:
        raise HTTPException(status_code=400, detail="Esa orden está anulada.")
    items = {it.id: it for it in apartado.items}
    for linea in datos.lineas:
        item = items.get(linea.item_id)
        if item is None or item.tipo_producto != LAMINA_LISA:
            raise HTTPException(status_code=400, detail="Esa línea no es de lámina lisa de esta orden.")
        if linea.convertir_en not in CONVERSIONES_DE_LAMINA:
            raise HTTPException(status_code=400, detail="Escoge si se convierte en caballete, flanche o desarrollo 40.")
        if (item.laminas_convertidas or 0) > 0.005 and linea.convertir_en != item.convertir_en:
            raise HTTPException(status_code=400, detail="Esa lámina ya se empezó a convertir: no se puede cambiar en qué se convierte.")
        if linea.bodega_conversion_id is not None and db.get(Bodega, linea.bodega_conversion_id) is None:
            raise HTTPException(status_code=400, detail="Esa bodega no existe.")
        item.convertir_en = linea.convertir_en
        item.bodega_conversion_id = linea.bodega_conversion_id
    # Se había cerrado sola por no tener nada que convertir: vuelve a esperar la conversión.
    if apartado.estado == EstadoApartado.ENTREGADO and any(it.laminas_por_convertir > 0.005 for it in apartado.items):
        apartado.estado = EstadoApartado.PRODUCCION_TERMINADA
        apartado.fecha_entregado = None
    db.commit(); db.refresh(apartado)
    return _con_faltantes(db, [apartado])[0]
