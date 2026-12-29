from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, requiere_rol, usuario_actual
from app.models.bodega import Bodega
from app.models.equivalencias import TablaEspesorEquivalencia
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.models.solicitud import ESTADOS_TRASLADO_EN_CURSO, EstadoSolicitud, Solicitud
from app.models.usuario import RolUsuario, Usuario
from app.schemas.bodegas import BodegaCrear, BodegaResponse, SolicitudCrear, SolicitudResponse
from app.schemas.inventario import ProductoResponse
from app.services import bodegas as srv_bodegas
from app.services.clasificacion import formatear_calibre, peso_actual_del_rollo
from app.services.transferencias import (
    aceptar_solicitud_transferencia,
    crear_solicitud_transferencia,
    despachar_solicitud,
    rechazar_solicitud_transferencia,
    recibir_solicitud,
)

router = APIRouter(prefix="/bodegas", tags=["Bodegas"])

DIAS_HISTORIAL_SOLICITUDES = 60


@router.post("", response_model=BodegaResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.SUPERADMIN))])
def crear_bodega(datos: BodegaCrear, db: Session = Depends(get_db)) -> Bodega:
    bodega = srv_bodegas.crear_bodega(db, nombre=datos.nombre)
    db.commit()
    db.refresh(bodega)
    return bodega


@router.delete("/{bodega_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(requiere_rol(RolUsuario.SUPERADMIN))])
def eliminar_bodega(bodega_id: int, db: Session = Depends(get_db)) -> None:
    srv_bodegas.eliminar_bodega(db, bodega_id)
    db.commit()


@router.get("", response_model=list[BodegaResponse])
def listar_bodegas(
    nombre: str = "", db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> list[Bodega]:
    consulta = db.query(Bodega)
    # Admin Inventario (bodega_id None) no tiene "su propia bodega" que
    # excluir — ve todas, las necesita para elegir destino de un envío.
    if usuario.bodega_id is not None:
        consulta = consulta.filter(Bodega.id != usuario.bodega_id)
    if nombre:
        consulta = consulta.filter(Bodega.nombre.ilike(f"%{nombre}%"))
    return consulta.all()


@router.get("/{bodega_id}/inventario", response_model=list[ProductoResponse])
def inventario_de_bodega(
    bodega_id: int, busqueda: str = "", db: Session = Depends(get_db),
    usuario: Usuario = Depends(usuario_actual),
) -> list[Producto | dict]:
    consulta = db.query(Producto).filter(
        Producto.bodega_id == bodega_id, Producto.familia != "Rollos de acero", Producto.stock > 0
    )
    if busqueda:
        termino = f"%{busqueda.lower()}%"
        consulta = consulta.filter(Producto.descripcion.ilike(termino) | Producto.codigo.ilike(termino))
    productos = list(consulta.all())
    # El material de clientes (maquila) no es inventario nuestro: no se muestra ni se pide.
    rollos = db.query(Rollo).filter(Rollo.bodega_id == bodega_id, Rollo.metros_disponibles > 0,
                                    Rollo.maquila_apartado_id.is_(None)).all()
    espesores = {e.espesor: e for e in db.query(TablaEspesorEquivalencia).all()}
    filas_rollos = []
    for rollo in rollos:
        toneladas = peso_actual_del_rollo(rollo, espesores)
        filas_rollos.append({
            "id": -rollo.id, "bodega_id": rollo.bodega_id, "empresa": rollo.empresa or "",
            "codigo_importacion": rollo.codigo_proveedor or "", "codigo": rollo.codigo_interno,
            "descripcion": rollo.descripcion, "familia": "Rollos de acero", "calibre": formatear_calibre(rollo.calibre),
            "peso_neto": rollo.peso_neto, "entrada": round(rollo.metros_disponibles + rollo.metros_consumidos, 2),
            "stock": round(rollo.metros_disponibles, 2), "rollo_id": rollo.id,
            "identificador_rollo": rollo.identificador_rollo,
            # Varios rollos del mismo código pueden tener los mismos metros: el
            # estado y los kilos (los de la etiqueta y los que le quedan) ayudan
            # a saber cuál es cuál al pedirlo.
            "estado_rollo": rollo.estado.value if rollo.estado else "",
            "peso_actual_kg": round(toneladas * 1000) if toneladas is not None else None,
        })
    if busqueda:
        termino = busqueda.lower()
        filas_rollos = [fila for fila in filas_rollos if termino in fila["codigo"].lower()
                         or termino in fila["descripcion"].lower()
                         or termino in fila["identificador_rollo"].lower()
                         or _kilos_coinciden(termino, fila["peso_neto"], fila["peso_actual_kg"])]
    return [*productos, *filas_rollos]


def _kilos_coinciden(termino: str, *pesos: float | None) -> bool:
    """Buscar "4458" o "4.458" encuentra el rollo de 4458 kg (etiqueta o actual)."""
    digitos = termino.replace(".", "").replace(",", "").strip()
    if not digitos.isdigit():
        return False
    return any(peso is not None and digitos in str(round(peso)) for peso in pesos)


@router.post("/solicitudes", response_model=SolicitudResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def enviar_solicitud(
    datos: SolicitudCrear, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> Solicitud:
    solicitud = crear_solicitud_transferencia(db, datos, usuario)
    db.add(solicitud)
    db.commit()
    db.refresh(solicitud)
    return solicitud


@router.get("/solicitudes/recibidas", response_model=list[SolicitudResponse])
def solicitudes_pendientes_para_mi(
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> list[Solicitud]:
    return db.query(Solicitud).filter(
        Solicitud.bodega_propietaria_id == usuario.bodega_id,
        Solicitud.estado == EstadoSolicitud.PENDIENTE,
    ).order_by(Solicitud.fecha.desc()).all()


@router.get("/solicitudes/enviadas", response_model=list[SolicitudResponse])
def mis_solicitudes_enviadas(
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> list[Solicitud]:
    # Las pendientes siempre; las ya respondidas solo de los últimos
    # DIAS_HISTORIAL_SOLICITUDES días: esta lista se refresca sola cada 10 s
    # y mandar todo el histórico en cada recarga gastaba datos de Supabase.
    desde = datetime.now(timezone.utc) - timedelta(days=DIAS_HISTORIAL_SOLICITUDES)
    return db.query(Solicitud).filter(
        Solicitud.bodega_solicitante_id == usuario.bodega_id,
        Solicitud.estado.in_((EstadoSolicitud.PENDIENTE, *ESTADOS_TRASLADO_EN_CURSO)) | (Solicitud.fecha >= desde),
    ).order_by(Solicitud.fecha.desc()).all()


@router.get("/solicitudes/por-despachar", response_model=list[SolicitudResponse])
def traslados_por_despachar(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> list[Solicitud]:
    """Lo que esta bodega aceptó trasladar y todavía no ha salido."""
    return db.query(Solicitud).filter(
        Solicitud.bodega_propietaria_id == usuario.bodega_id, Solicitud.estado == EstadoSolicitud.ACEPTADA,
    ).order_by(Solicitud.fecha_aceptada).all()


@router.get("/solicitudes/por-despachar/imprimir")
def traslados_por_despachar_para_imprimir(
    bodega_id: int | None = None, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[dict]:
    """Hoja de Reportes > Traslados con lo aceptado que todavía no sale, para
    alistar el camión. Superadmin y Admin Inventario ven el de todas las
    bodegas (o el de una, con bodega_id); los demás, lo que sale de la suya."""
    consulta = db.query(Solicitud).filter(Solicitud.estado == EstadoSolicitud.ACEPTADA)
    if usuario.rol in (RolUsuario.SUPERADMIN, RolUsuario.ADMIN_INVENTARIO):
        if bodega_id is not None:
            consulta = consulta.filter((Solicitud.bodega_propietaria_id == bodega_id) | (Solicitud.bodega_solicitante_id == bodega_id))
    else:
        consulta = consulta.filter(Solicitud.bodega_propietaria_id == usuario.bodega_id)
    solicitudes = consulta.order_by(Solicitud.fecha_aceptada).all()
    nombres = {b.id: b.nombre for b in db.query(Bodega).all()}
    ids_rollos = {s.rollo_id for s in solicitudes if s.rollo_id}
    rollos = {r.id: r for r in db.query(Rollo).filter(Rollo.id.in_(ids_rollos)).all()} if ids_rollos else {}
    filas = []
    for s in solicitudes:
        rollo = rollos.get(s.rollo_id)
        filas.append({
            "id": s.id, "origen": nombres.get(s.bodega_propietaria_id, ""), "destino": nombres.get(s.bodega_solicitante_id, ""),
            "producto_codigo": s.producto_codigo, "producto_descripcion": s.producto_descripcion,
            "rollo": rollo.identificador_rollo if rollo else "",
            # Un rollo sale entero: lo que le queda hoy, como al despacharlo.
            "cantidad": float(rollo.metros_disponibles) if rollo else float(s.cantidad),
            "es_rollo": rollo is not None, "empresa": s.empresa or "", "cotizacion": s.numero_cotizacion or "",
            "solicitado_por": s.solicitado_por, "observaciones": s.observaciones or "",
        })
    return filas


@router.get("/solicitudes/en-camino", response_model=list[SolicitudResponse])
def traslados_en_camino(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> list[Solicitud]:
    """Lo que otras bodegas ya despacharon hacia esta y falta recibir."""
    return db.query(Solicitud).filter(
        Solicitud.bodega_solicitante_id == usuario.bodega_id, Solicitud.estado == EstadoSolicitud.DESPACHADA,
    ).order_by(Solicitud.fecha_despachada).all()


@router.patch("/solicitudes/{solicitud_id}/despachar", response_model=SolicitudResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def despachar(solicitud_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Solicitud:
    solicitud = despachar_solicitud(db, solicitud_id, usuario)
    db.commit()
    db.refresh(solicitud)
    return solicitud


@router.patch("/solicitudes/{solicitud_id}/recibir", response_model=SolicitudResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def recibir(solicitud_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Solicitud:
    solicitud = recibir_solicitud(db, solicitud_id, usuario)
    db.commit()
    db.refresh(solicitud)
    return solicitud


@router.patch("/solicitudes/{solicitud_id}/aceptar", response_model=SolicitudResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def aceptar_solicitud(
    solicitud_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> Solicitud:
    solicitud = aceptar_solicitud_transferencia(db, solicitud_id, usuario)
    db.commit()
    db.refresh(solicitud)
    return solicitud


@router.patch("/solicitudes/{solicitud_id}/rechazar", response_model=SolicitudResponse,
              dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO))])
def rechazar_solicitud(
    solicitud_id: int, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)
) -> Solicitud:
    solicitud = rechazar_solicitud_transferencia(db, solicitud_id, usuario)
    db.commit()
    db.refresh(solicitud)
    return solicitud
