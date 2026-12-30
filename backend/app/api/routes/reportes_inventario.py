"""Reportes de existencias (solo lectura): cuánto hay de cada tipo de
producto (UPVC, tornillos, tejas, rollos...) y qué rollos trajo cada
importación. Devuelve filas planas; la página agrupa, filtra y exporta."""
import re
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_db, requiere_rol
from app.models.apartado import Apartado, ApartadoItem, ModalidadApartado
from app.models.bodega import Bodega
from app.models.equivalencias import TablaEspesorEquivalencia
from app.models.material_en_camino import Cargamento, CargamentoRollo
from app.models.movimiento import Movimiento
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.models.usuario import RolUsuario
from app.services.clasificacion import peso_actual_del_rollo
from app.services.apartados import EMPRESA_DE_LINEA, ESTADOS_RESERVA_ACTIVA
from app.services.empresas import AMBAS_EMPRESAS
from app.models.envio import Envio, EnvioItem, EstadoEnvio
from app.models.solicitud import ESTADOS_TRASLADO_EN_CURSO, EstadoSolicitud, Solicitud
from app.services.material_en_camino import EN_CAMINO
from app.services.venta_entre_empresas import MOTIVO_COMPRA_OTRA_EMPRESA
from app.services.saldos_movimientos import inventario_a_fecha

router = APIRouter(
    prefix="/reportes-inventario", tags=["Reportes de inventario"],
    dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO, RolUsuario.SUPERADMIN))],
)

# Material de Admin Inventario que todavía no se ha repartido a una sede.
SIN_BODEGA = "Admin Inventario (por repartir)"
# El código de la lámina es tipo + inicial del color + RAL + espesor
# (LR30020,27 = RAL 3002 de 0,27; ver clasificacion.construir_codigo).
CODIGO_CON_RAL = re.compile(r"^[A-Z]{2}(\w+?)\d,\d+$")


def ral_de_codigo(codigo: str | None) -> str:
    encontrado = CODIGO_CON_RAL.match((codigo or "").strip().upper())
    return encontrado.group(1) if encontrado else ""

# "17ABGLR30020,24-01" → "17ABG": la referencia empieza con el número de la
# importación y la empresa (los rollos cargados antes de usar el Lote).
_PREFIJO_IMPORTACION = re.compile(r"^\s*(\d+)\s*(ABG|AR)", re.IGNORECASE)


def importacion_de(lote: str | None, referencia: str | None) -> str:
    """El Lote (número de importación elegido al subir el Excel) o, si está
    vacío, el prefijo de la referencia. "" = no se sabe de qué importación es."""
    if lote and lote.strip():
        return lote.strip().upper()
    encontrado = _PREFIJO_IMPORTACION.match(referencia or "")
    return f"{int(encontrado.group(1))}{encontrado.group(2).upper()}" if encontrado else ""


def _kilos(toneladas: float | None) -> float | None:
    return None if toneladas is None else round(toneladas * 1000, 1)


# Colombia (UTC-5, sin horario de verano): "al 30 de noviembre" = hasta el fin de ese día allá.
_COLOMBIA = timezone(timedelta(hours=-5))


def _fin_del_dia(fecha: date) -> datetime:
    return datetime.combine(fecha + timedelta(days=1), time.min, tzinfo=_COLOMBIA)


def _nombres_bodegas(db: Session) -> dict[int, str]:
    return {b.id: b.nombre for b in db.query(Bodega).all()}


@router.get("/productos")
def existencias_productos(fecha: date | None = Query(default=None), db: Session = Depends(get_db)) -> list[dict]:
    """Stock de cada producto (no rollos) en cada sede y en Admin
    Inventario, con lo apartado en cotizaciones activas. Con `fecha`, el stock
    que había al final de ese día (sin apartados: no se guardan por fecha)."""
    bodegas = _nombres_bodegas(db)
    if fecha is not None:
        return _productos_a_fecha(db, fecha, bodegas)
    apartado = {
        (producto_id, bodega_id): float(total or 0)
        for producto_id, bodega_id, total in (
            db.query(ApartadoItem.producto_id, Apartado.bodega_id, func.sum(ApartadoItem.cantidad))
            .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
            .filter(Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA), ApartadoItem.modalidad == ModalidadApartado.POR_STOCK,
                    ApartadoItem.stock_descontado.is_(False), ApartadoItem.hay_fisico.is_(False),
                    ApartadoItem.producto_id.isnot(None))
            .group_by(ApartadoItem.producto_id, Apartado.bodega_id)
        )
    }
    en_camino = _productos_en_camino(db, bodegas)
    filas = []
    plantillas: dict[tuple[str, str], Producto] = {}
    for p in db.query(Producto).filter(Producto.familia != "Rollos de acero").order_by(Producto.familia, Producto.codigo):
        plantillas.setdefault((p.codigo, p.empresa or ""), p)
        stock = float(p.stock or 0)
        reservado = apartado.get((p.id, p.bodega_id), 0.0)
        viaje = en_camino.pop((p.codigo, p.empresa or "", p.bodega_id), None)
        if stock == 0 and reservado == 0 and viaje is None:
            continue
        filas.append(_fila_producto(p, p.bodega_id, bodegas, stock, reservado, viaje))
    # Lo que va en camino de una bodega que ya no tiene fila de ese producto.
    for (codigo, empresa, bodega_id), viaje in en_camino.items():
        plantilla = plantillas.get((codigo, empresa))
        if plantilla is not None:
            filas.append(_fila_producto(plantilla, bodega_id, bodegas, 0.0, 0.0, viaje, segunda=0.0))
    return filas


def _fila_producto(p: Producto, bodega_id: int | None, bodegas: dict[int, str], stock: float, reservado: float,
                   viaje: tuple[float, list[str]] | None, segunda: float | None = None) -> dict:
    """Lo que va en camino (despachado, sin recibir) sigue contando en la
    bodega de donde salió, como apartado: no se puede vender."""
    cantidad, destinos = viaje or (0.0, [])
    stock += cantidad
    reservado += cantidad
    return {
        "codigo": p.codigo, "descripcion": p.descripcion, "familia": (p.familia or "").strip() or "SIN FAMILIA",
        "ral": (p.ral or "").strip().upper().removeprefix("RAL").strip() or ral_de_codigo(p.codigo_rollo_origen),
        "empresa": p.empresa or "", "bodega": bodegas.get(bodega_id, SIN_BODEGA) if bodega_id else SIN_BODEGA,
        "stock": round(stock, 2), "apartado": round(reservado, 2), "libre": round(stock - reservado, 2),
        "metros_por_unidad": float(p.metros_por_unidad) if p.metros_por_unidad else None,
        "segunda": round(float(p.stock_segunda or 0) if segunda is None else segunda, 2),
        "en_camino": round(cantidad, 2), "en_camino_a": ", ".join(dict.fromkeys(destinos)),
    }


def _productos_en_camino(db: Session, bodegas: dict[int, str]) -> dict[tuple[str, str, int | None], tuple[float, list[str]]]:
    """(código, empresa, bodega de origen) -> (cantidad, bodegas destino) de
    los productos despachados que todavía no reciben: traslados entre
    bodegas y envíos de Admin Inventario. Ya salieron del stock de origen."""
    viajes: dict[tuple[str, str, int | None], tuple[float, list[str]]] = {}

    def sumar(clave, cantidad, destino_id):
        total, destinos = viajes.get(clave, (0.0, []))
        viajes[clave] = (total + float(cantidad or 0), [*destinos, bodegas.get(destino_id, "")])

    for codigo, empresa, origen, destino, cantidad in (
        db.query(Solicitud.producto_codigo, Solicitud.empresa, Solicitud.bodega_propietaria_id,
                 Solicitud.bodega_solicitante_id, Solicitud.cantidad)
        .filter(Solicitud.estado == EstadoSolicitud.DESPACHADA, Solicitud.rollo_id.is_(None))
    ):
        sumar((codigo, empresa or "", origen), cantidad, destino)
    for codigo, empresa, destino, cantidad in (
        db.query(EnvioItem.producto_codigo, EnvioItem.empresa, Envio.bodega_destino_id, EnvioItem.cantidad)
        .join(Envio, Envio.id == EnvioItem.envio_id)
        .filter(Envio.estado == EstadoEnvio.PENDIENTE_CONFIRMACION, EnvioItem.rollo_id.is_(None),
                EnvioItem.producto_codigo.isnot(None))
    ):
        sumar((codigo, empresa or "", None), cantidad, destino)
    return viajes


def _rollos_a_fecha(db: Session, fecha: date, bodegas: dict[int, str], espesores: dict) -> list[dict]:
    hasta = _fin_del_dia(fecha)
    _, a_fecha = inventario_a_fecha(db, hasta)
    otra = {"AR": "ABG", "ABG": "AR"}
    filas = []
    for r in db.query(Rollo).filter(Rollo.maquila_apartado_id.is_(None)).order_by(Rollo.identificador_rollo):
        ingreso = r.fecha_ingreso
        if ingreso is not None and (ingreso if ingreso.tzinfo else ingreso.replace(tzinfo=timezone.utc)) > hasta:
            continue
        metros, bodega_id, cambio_empresa = a_fecha.get(r.id, (0.0, None, False))
        if metros <= 0:
            continue
        total = float(r.metros_disponibles or 0) + float(r.metros_consumidos or 0)
        llegada = round(float(r.metros_proveedor or 0) or total, 2)
        empresa = otra.get(r.empresa or "", r.empresa or "") if cambio_empresa else (r.empresa or "")
        como_entonces = SimpleNamespace(metros_disponibles=metros, metros_consumidos=max(total - metros, 0),
                                        peso_neto=r.peso_neto, calibre=r.calibre)
        filas.append({
            "importacion": importacion_de(r.lote, r.identificador_rollo),
            "referencia": r.identificador_rollo, "codigo": r.codigo_interno, "descripcion": r.descripcion,
            "empresa": empresa, "empresa_origen": empresa,
            "color": r.color_material or "", "calibre": float(r.calibre or 0), "ral": ral_de_codigo(r.codigo_interno),
            "ancho": float(r.ancho_material) if r.ancho_material else None,
            "kilos": r.peso_neto, "metros_llegada": llegada,
            "kilos_actuales": _kilos(peso_actual_del_rollo(como_entonces, espesores)),
            "metros_disponibles": metros,
            "bodega": bodegas.get(bodega_id, SIN_BODEGA) if bodega_id else SIN_BODEGA,
            "estado": "cerrado" if metros >= llegada - 0.005 else "abierto",
            "fecha_ingreso": r.fecha_ingreso, "proveedor": r.proveedor or "",
            "apartado_completo": "", "en_traslado_a": "",
        })
    return filas


def _productos_a_fecha(db: Session, fecha: date, bodegas: dict[int, str]) -> list[dict]:
    stock_a_fecha, _ = inventario_a_fecha(db, _fin_del_dia(fecha))
    # Descripción, familia y RAL: los del producto de ese código (de esa empresa si existe).
    datos: dict[tuple[str, str], Producto] = {}
    for p in db.query(Producto).filter(Producto.familia != "Rollos de acero").order_by(Producto.id):
        datos.setdefault((p.codigo, p.empresa or ""), p)
        datos.setdefault((p.codigo, "*"), p)
    filas = []
    for (codigo, bodega_id, empresa), stock in stock_a_fecha.items():
        p = datos.get((codigo, empresa)) or datos.get((codigo, "*"))
        if abs(stock) < 0.005 or p is None:
            continue
        filas.append({
            "codigo": codigo, "descripcion": p.descripcion, "familia": (p.familia or "").strip() or "SIN FAMILIA",
            "ral": (p.ral or "").strip().upper().removeprefix("RAL").strip() or ral_de_codigo(p.codigo_rollo_origen),
            "empresa": empresa, "bodega": bodegas.get(bodega_id, SIN_BODEGA),
            "stock": round(stock, 2), "apartado": 0.0, "libre": round(stock, 2),
            # Lo de segunda no se guarda por fecha.
            "metros_por_unidad": float(p.metros_por_unidad) if p.metros_por_unidad else None, "segunda": None,
        })
    return sorted(filas, key=lambda f: (f["familia"], f["codigo"], f["empresa"]))


@router.get("/rollos-apartados")
def metros_apartados_de_rollos(db: Session = Depends(get_db)) -> list[dict]:
    """Metros apartados por código, bodega y empresa (cotizaciones activas que
    piden metros de un código, no un rollo en particular): lo que no está
    libre para vender aunque los rollos digan "Sin usar". Las líneas sin
    empresa o de "las dos empresas" cuentan para las dos (como al validar)."""
    bodegas = _nombres_bodegas(db)
    filas = (
        db.query(ApartadoItem.codigo_interno, Apartado.bodega_id, EMPRESA_DE_LINEA, Apartado.numero_cotizacion,
                 ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos)
        .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
        .filter(ApartadoItem.modalidad == ModalidadApartado.POR_ROLLO, ApartadoItem.rollo_id.is_(None),
                ApartadoItem.codigo_interno.isnot(None), Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos > 0.005)
    )
    grupos: dict[tuple, dict] = {}
    for codigo, bodega_id, empresa, numero, pendientes in filas:
        empresas = ("AR", "ABG") if (empresa or "") in ("", AMBAS_EMPRESAS) else (empresa,)
        for emp in empresas:
            clave = (codigo, emp, bodega_id)
            g = grupos.setdefault(clave, {"codigo": codigo, "empresa": emp, "bodega": bodegas.get(bodega_id, SIN_BODEGA),
                                          "metros_apartados": 0.0, "cotizaciones": []})
            g["metros_apartados"] = round(g["metros_apartados"] + float(pendientes or 0), 2)
            if numero not in g["cotizaciones"]:
                g["cotizaciones"].append(numero)
    return list(grupos.values())


@router.get("/rollos")
def rollos_con_importacion(fecha: date | None = Query(default=None), db: Session = Depends(get_db)) -> list[dict]:
    """Todos los rollos (también los agotados) y los que vienen en camino,
    cada uno con su importación. Con `fecha`, los rollos como estaban al final
    de ese día: metros, bodega y dueña de entonces (sin apartados ni en camino)."""
    bodegas = _nombres_bodegas(db)
    espesores = {e.espesor: e for e in db.query(TablaEspesorEquivalencia).all()}
    if fecha is not None:
        return _rollos_a_fecha(db, fecha, bodegas, espesores)
    # Rollos vendidos completos en una cotización activa y rollos que van en un
    # traslado: no se pueden ofrecer para otra venta aunque digan "Sin usar".
    apartados_completos = {
        rollo_id: f"{numero}{f' ({cliente})' if cliente else ''}"
        for rollo_id, numero, cliente in (
            db.query(ApartadoItem.rollo_id, Apartado.numero_cotizacion, Apartado.cliente)
            .join(Apartado, Apartado.id == ApartadoItem.apartado_id)
            .filter(ApartadoItem.rollo_id.isnot(None), Apartado.estado.in_(ESTADOS_RESERVA_ACTIVA),
                    ApartadoItem.metros_requeridos - ApartadoItem.metros_consumidos > 0.005)
        )
    }
    en_traslado = {
        rollo_id: bodegas.get(destino, "otra bodega")
        for rollo_id, destino in db.query(Solicitud.rollo_id, Solicitud.bodega_solicitante_id)
        .filter(Solicitud.rollo_id.isnot(None), Solicitud.estado.in_(ESTADOS_TRASLADO_EN_CURSO))
    }
    # Rollos que hoy son de la otra empresa porque se le vendieron completos:
    # siguen contando en la importación de la empresa con la que entraron.
    # (Un número impar de compras = cambió de dueño; par = volvió.)
    compras: dict[int, int] = {}
    for (rollo_id,) in db.query(Movimiento.rollo_id).filter(
            Movimiento.motivo == MOTIVO_COMPRA_OTRA_EMPRESA, Movimiento.rollo_id.isnot(None)):
        compras[rollo_id] = compras.get(rollo_id, 0) + 1
    otra = {"AR": "ABG", "ABG": "AR"}

    def empresa_origen(r: Rollo) -> str:
        actual = r.empresa or ""
        return otra.get(actual, actual) if compras.get(r.id, 0) % 2 else actual

    filas = []
    # El material de clientes (maquila) no es inventario nuestro: no va en el reporte.
    for r in db.query(Rollo).filter(Rollo.maquila_apartado_id.is_(None)).order_by(Rollo.identificador_rollo):
        disponibles = float(r.metros_disponibles or 0)
        consumidos = float(r.metros_consumidos or 0)
        filas.append({
            "importacion": importacion_de(r.lote, r.identificador_rollo),
            "referencia": r.identificador_rollo, "codigo": r.codigo_interno, "descripcion": r.descripcion,
            "empresa": r.empresa or "", "empresa_origen": empresa_origen(r),
            "color": r.color_material or "", "calibre": float(r.calibre or 0),
            "ral": ral_de_codigo(r.codigo_interno),
            "ancho": float(r.ancho_material) if r.ancho_material else None,
            "kilos": r.peso_neto, "metros_llegada": round(float(r.metros_proveedor or 0) or (disponibles + consumidos), 2),
            # Lo que pesa HOY según los metros que le quedan (None si su calibre
            # no está en la tabla de equivalencias).
            "kilos_actuales": _kilos(peso_actual_del_rollo(r, espesores)),
            "metros_disponibles": round(disponibles, 2),
            "bodega": bodegas.get(r.bodega_id, SIN_BODEGA) if r.bodega_id else SIN_BODEGA,
            "estado": r.estado.value if hasattr(r.estado, "value") else str(r.estado),
            "fecha_ingreso": r.fecha_ingreso, "proveedor": r.proveedor or "",
            "apartado_completo": apartados_completos.get(r.id, ""),
            "en_traslado_a": en_traslado.get(r.id, ""),
        })
    en_camino = (
        db.query(CargamentoRollo, Cargamento)
        .join(Cargamento, Cargamento.id == CargamentoRollo.cargamento_id)
        .filter(Cargamento.estado == EN_CAMINO, CargamentoRollo.llego.is_(False))
    )
    for r, cargamento in en_camino:
        filas.append({
            "importacion": importacion_de(r.lote, r.identificador_rollo),
            "referencia": r.identificador_rollo, "codigo": r.codigo_interno, "descripcion": r.descripcion,
            "empresa": r.empresa or "", "empresa_origen": r.empresa or "",
            "color": r.color_material or "", "calibre": float(r.calibre or 0),
            "ral": ral_de_codigo(r.codigo_interno),
            "kilos": r.peso_neto, "metros_llegada": round(float(r.metros or 0), 2), "metros_disponibles": round(float(r.metros or 0), 2),
            "kilos_actuales": r.peso_neto,
            "bodega": "En camino", "estado": "en_camino", "fecha_ingreso": cargamento.fecha_creacion,
            "proveedor": r.proveedor or cargamento.proveedor or "",
        })
    return filas
