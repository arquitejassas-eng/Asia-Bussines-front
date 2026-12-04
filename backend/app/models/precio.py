from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PrecioLista(Base):
    """Una fila de la lista de precios: categoría + espesor, con el precio por
    metro (lo que paga el cliente) para cliente final, mayorista y exento.
    None = N/A (no aplica). La editan solo las cuentas con el permiso
    "precios"; la cotización no deja guardar una línea por debajo (ver
    services/precios.py)."""

    __tablename__ = "lista_precios"

    id: Mapped[int] = mapped_column(primary_key=True)
    categoria: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    calibre: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    espesor: Mapped[float] = mapped_column(Float, nullable=False)
    precio_cliente_final: Mapped[float | None] = mapped_column(Float, nullable=True)
    precio_mayorista: Mapped[float | None] = mapped_column(Float, nullable=True)
    precio_exento: Mapped[float | None] = mapped_column(Float, nullable=True)
    actualizado_por: Mapped[str] = mapped_column(String(150), nullable=False, default="", server_default="")
    fecha_actualizado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    orden: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
