"""Administración de bodegas: creación y eliminación (solo vacías). Exclusivo de SUPERADMIN — mismo
patrón que app/services/usuarios.py para la administración de cuentas."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.bodega import Bodega


def crear_bodega(db: Session, *, nombre: str) -> Bodega:
    nombre_limpio = nombre.strip()
    if not nombre_limpio:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="El nombre de la bodega es obligatorio.")

    existente = db.query(Bodega).filter(Bodega.nombre == nombre_limpio).first()
    if existente is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ya existe una bodega con ese nombre.")

    bodega = Bodega(nombre=nombre_limpio)
    db.add(bodega)
    return bodega


# Lo que una bodega puede tener adentro, con el nombre que ve el usuario.
# Una bodega con algo de esto no se borra: se perdería el kardex o el
# historial de cotizaciones, traslados y préstamos.
_LO_QUE_TIENE = {
    "productos": "productos", "rollos": "rollos", "movimientos": "movimientos del kardex",
    "apartados": "cotizaciones", "apartado_items": "líneas de cotización", "producciones": "producciones",
    "solicitudes": "traslados", "envios": "envíos", "recepciones": "recepciones",
    "prestamos_empresa": "préstamos", "notas_producto": "notas de productos",
    "alertas_importacion": "alertas de importación", "usuarios": "usuarios",
}


def eliminar_bodega(db: Session, bodega_id: int) -> None:
    from sqlalchemy import func, or_, select

    from app.db.base import Base
    from app.models.solicitud import EstadoSolicitud, Solicitud
    from app.models.usuario import usuario_bodegas

    bodega = db.get(Bodega, bodega_id)
    if bodega is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La bodega no existe.")

    # Todas las columnas que apuntan a bodegas, menos las cuentas con varias
    # bodegas (usuario_bodegas): esas solo pierden la opción.
    columnas: dict[str, list] = {}
    for tabla in Base.metadata.tables.values():
        if tabla.name == usuario_bodegas.name:
            continue
        for fk in tabla.foreign_keys:
            if fk.column.table.name == Bodega.__tablename__:
                columnas.setdefault(tabla.name, []).append(fk.parent)

    # Un traslado pendiente o rechazado nunca movió material: se borra con la
    # bodega. Los aceptados, despachados o recibidos sí son historial.
    sin_mover = (EstadoSolicitud.PENDIENTE, EstadoSolicitud.RECHAZADA)
    de_la_bodega = (Solicitud.bodega_solicitante_id == bodega_id) | (Solicitud.bodega_propietaria_id == bodega_id)

    tiene = []
    for nombre_tabla, cols in columnas.items():
        tabla = Base.metadata.tables[nombre_tabla]
        filtro = or_(*(c == bodega_id for c in cols))
        if nombre_tabla == Solicitud.__tablename__:
            filtro = filtro & tabla.c.estado.notin_(sin_mover)
        cuantos = db.execute(select(func.count()).select_from(tabla).where(filtro)).scalar() or 0
        if cuantos:
            tiene.append(f"{cuantos} {_LO_QUE_TIENE.get(nombre_tabla, nombre_tabla)}")
    if tiene:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No se puede eliminar {bodega.nombre}: tiene " + ", ".join(tiene) + ".",
        )

    db.query(Solicitud).filter(de_la_bodega, Solicitud.estado.in_(sin_mover)).delete(synchronize_session=False)
    db.execute(usuario_bodegas.delete().where(usuario_bodegas.c.bodega_id == bodega_id))
    db.delete(bodega)
