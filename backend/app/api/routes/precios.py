"""Lista de precios: todos la leen (la cotización revisa contra ella); solo
la cambian las cuentas con el permiso "precios" (lo da el superadmin)."""

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import requiere_permiso, usuario_actual
from app.db.session import get_db
from app.models.usuario import Usuario
from app.services import precios as srv

router = APIRouter(prefix="/precios", tags=["Lista de precios"])


class PrecioGuardar(BaseModel):
    categoria: str = Field(max_length=60)
    calibre: str = Field(default="", max_length=40)
    espesor: float = Field(gt=0, lt=10)
    precio_cliente_final: float | None = Field(default=None, ge=0)
    precio_mayorista: float | None = Field(default=None, ge=0)
    precio_exento: float | None = Field(default=None, ge=0)


def _fila(p) -> dict:
    return {"id": p.id, "categoria": p.categoria, "calibre": p.calibre, "espesor": p.espesor,
            "precio_cliente_final": p.precio_cliente_final, "precio_mayorista": p.precio_mayorista,
            "precio_exento": p.precio_exento, "actualizado_por": p.actualizado_por, "fecha_actualizado": p.fecha_actualizado}


@router.get("", dependencies=[Depends(usuario_actual)])
def listar(db: Session = Depends(get_db)) -> dict:
    return {"categorias": list(srv.CATEGORIAS), "precios": [_fila(p) for p in srv.listar(db)]}


@router.post("", status_code=status.HTTP_201_CREATED)
def crear(datos: PrecioGuardar, db: Session = Depends(get_db), usuario: Usuario = Depends(requiere_permiso("precios"))) -> dict:
    fila = srv.guardar(db, datos, usuario.correo)
    db.commit()
    return _fila(fila)


@router.put("/{precio_id}")
def cambiar(precio_id: int, datos: PrecioGuardar, db: Session = Depends(get_db),
            usuario: Usuario = Depends(requiere_permiso("precios"))) -> dict:
    fila = srv.guardar(db, datos, usuario.correo, precio_id)
    db.commit()
    return _fila(fila)


@router.delete("/{precio_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(requiere_permiso("precios"))])
def borrar(precio_id: int, db: Session = Depends(get_db)) -> None:
    srv.borrar(db, precio_id)
    db.commit()
