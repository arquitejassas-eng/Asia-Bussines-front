"""Administración de cuentas: creación (con las restricciones de alcance de
cada rol), listado, edición de rol/bodega, activar/desactivar y restablecer
contraseña. Dominio exclusivo de gestión de usuarios — no participa de
ningún flujo operativo (inventario, apartados, producción, etc.).
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.security import hashear_contrasena
from app.models.bodega import Bodega
from app.models.usuario import PERMISOS, RolUsuario, Usuario

# Las cuentas de una sede trabajan con SU bodega; las globales (Admin
# Inventario, superadmin, vendedor) no tienen bodega. Una combinación
# equivocada no fallaba al guardar, pero después nada le servía: Admin
# Inventario con bodega se volvía una sede, y una sede sin bodega veía y
# movía el inventario de Admin Inventario como si fuera suyo.
ROLES_CON_BODEGA = (RolUsuario.ADMINISTRATIVO, RolUsuario.JEFE_PLANTA)


def _validar_rol_y_bodega(db: Session, rol: RolUsuario, bodega_id: int | None) -> None:
    if rol in ROLES_CON_BODEGA:
        if bodega_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Una cuenta de bodega o de Planta tiene que tener su bodega: escógela.")
        if db.get(Bodega, bodega_id) is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Esa bodega no existe.")
    elif bodega_id is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Admin Inventario, superadmin y vendedor no llevan bodega (ven todas): deja \"Sin bodega fija\".")


def _validar_alcance_creacion(rol: RolUsuario, bodega_id: int | None, creador: Usuario) -> None:
    """SUPERADMIN no tiene restricción: crea cualquier rol en cualquier
    bodega. Un ADMINISTRATIVO solo puede crear cuentas de su propia bodega,
    con un rol que no exceda su propio alcance (ni ADMIN_INVENTARIO, ni
    SUPERADMIN, ni VENDEDOR, que ve el inventario de todas las sedes)."""
    if creador.rol == RolUsuario.SUPERADMIN:
        return
    if rol in (RolUsuario.ADMIN_INVENTARIO, RolUsuario.SUPERADMIN, RolUsuario.VENDEDOR):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No tienes permiso para crear una cuenta con ese rol.")
    if bodega_id != creador.bodega_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo puedes crear usuarios para tu propia bodega.")


def crear_usuario(
    db: Session, *, correo: str, contrasena: str, rol: RolUsuario, bodega_id: int | None, creador: Usuario,
) -> Usuario:
    _validar_alcance_creacion(rol, bodega_id, creador)
    _validar_rol_y_bodega(db, rol, bodega_id)

    existente = db.query(Usuario).filter(Usuario.correo == correo).first()
    if existente is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ese correo ya está registrado.")

    usuario = Usuario(correo=correo, contrasena_hash=hashear_contrasena(contrasena), rol=rol, bodega_id=bodega_id)
    db.add(usuario)
    return usuario


def listar_usuarios(db: Session) -> list[Usuario]:
    return db.query(Usuario).order_by(Usuario.correo.asc()).all()


def _usuario_o_404(db: Session, usuario_id: int) -> Usuario:
    usuario = db.get(Usuario, usuario_id)
    if usuario is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    return usuario


def actualizar_usuario(
    db: Session, usuario_id: int, *, rol: RolUsuario, bodega_id: int | None, superadmin: Usuario,
    bodegas_extra_ids: list[int] | None = None, permisos: list[str] | None = None,
) -> Usuario:
    usuario = _usuario_o_404(db, usuario_id)
    if usuario.id == superadmin.id:
        if rol != RolUsuario.SUPERADMIN:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No puedes quitarte a ti mismo el rol SUPERADMIN.")
        if bodega_id != usuario.bodega_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No puedes cambiar tu propia bodega como SUPERADMIN.")
    _validar_rol_y_bodega(db, rol, bodega_id)
    usuario.rol = rol
    usuario.bodega_id = bodega_id
    if bodegas_extra_ids is not None or bodega_id is None:
        # Solo las cuentas de bodega o de Planta manejan otras bodegas; la suya no se repite.
        ids = [] if bodega_id is None else [i for i in dict.fromkeys(bodegas_extra_ids or []) if i != bodega_id]
        bodegas = db.query(Bodega).filter(Bodega.id.in_(ids)).all() if ids else []
        if len(bodegas) != len(ids):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Alguna de las otras bodegas no existe.")
        usuario.bodegas_extra = bodegas
    if permisos is not None:
        desconocidos = [p for p in permisos if p not in PERMISOS]
        if desconocidos:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Permiso desconocido: {', '.join(desconocidos)}.")
        usuario.permisos_texto = ",".join(dict.fromkeys(permisos))
    return usuario


def desactivar_usuario(db: Session, usuario_id: int, *, superadmin: Usuario) -> Usuario:
    usuario = _usuario_o_404(db, usuario_id)
    if usuario.id == superadmin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No puedes desactivar tu propia cuenta.")
    usuario.activo = False
    return usuario


def eliminar_usuario(db: Session, usuario_id: int, *, superadmin: Usuario) -> None:
    """El historial (movimientos, cotizaciones, traslados) guarda el nombre
    o el correo de quien hizo cada cosa, no la cuenta: borrarla no lo daña."""
    from app.models.usuario import usuario_bodegas

    usuario = _usuario_o_404(db, usuario_id)
    if usuario.id == superadmin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No puedes eliminar tu propia cuenta.")
    db.execute(usuario_bodegas.delete().where(usuario_bodegas.c.usuario_id == usuario.id))
    db.delete(usuario)


def activar_usuario(db: Session, usuario_id: int) -> Usuario:
    usuario = _usuario_o_404(db, usuario_id)
    usuario.activo = True
    return usuario


def restablecer_contrasena(db: Session, usuario_id: int, *, contrasena_nueva: str) -> Usuario:
    usuario = _usuario_o_404(db, usuario_id)
    usuario.contrasena_hash = hashear_contrasena(contrasena_nueva)
    return usuario
