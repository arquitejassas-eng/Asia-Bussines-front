"""Lista de precios: todos la leen (la cotización revisa contra ella); solo
la cambian las cuentas con el permiso "precios" (lo da el superadmin)."""

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import requiere_permiso, usuario_actual
from app.db.session import get_db
from app.models.apartado import ModalidadApartado
from app.models.usuario import Usuario
from app.services import precios as srv

router = APIRouter(prefix="/precios", tags=["Lista de precios"])


class PrecioGuardar(BaseModel):
    categoria: str = Field(max_length=60)
    calibre: str = Field(default="", max_length=40)
    espesor: float = Field(default=0, ge=0, lt=10)
    precio_cliente_final: float | None = Field(default=None, ge=0)
    precio_mayorista: float | None = Field(default=None, ge=0)
    precio_exento: float | None = Field(default=None, ge=0)


def _fila(p) -> dict:
    return {"id": p.id, "categoria": p.categoria, "calibre": p.calibre, "espesor": p.espesor,
            "precio_cliente_final": p.precio_cliente_final, "precio_mayorista": p.precio_mayorista,
            "precio_exento": p.precio_exento, "actualizado_por": p.actualizado_por, "fecha_actualizado": p.fecha_actualizado}


@router.get("", dependencies=[Depends(usuario_actual)])
def listar(db: Session = Depends(get_db)) -> dict:
    return {"categorias": [{"nombre": c, "unidad": u, "clave": k} for c, (u, k) in srv.CATEGORIAS_INFO.items()],
            "precios": [_fila(p) for p in srv.listar(db)]}


class LineaRevisar(BaseModel):
    modalidad: ModalidadApartado
    codigo_interno: str | None = None
    descripcion: str = ""
    cantidad: float = 0
    medida: float | None = None
    tipo_producto: str = ""
    producto_id: int | None = None
    rollo_id: int | None = None
    precio: float | None = None
    siigo_cantidad: float | None = None
    siigo_incluido: bool = False


class RevisarRequest(BaseModel):
    tipo_cliente: str = ""
    siigo_iva: bool = True
    lineas: list[LineaRevisar] = []


@router.post("/revisar", dependencies=[Depends(usuario_actual)])
def revisar(datos: RevisarRequest, db: Session = Depends(get_db)) -> list[dict | None]:
    """Lo que dice la lista de cada línea del formulario (la pantalla avisa antes de guardar)."""
    return srv.revisar_lineas(db, datos.tipo_cliente, datos.siigo_iva, datos.lineas)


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
