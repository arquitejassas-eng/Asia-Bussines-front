from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NotaProducto(Base):
    """Nota de Admin Inventario sobre un código en una bodega (ej. "2
    dañadas"). Solo es un aviso en Inventario total: no cambia el stock."""

    __tablename__ = "notas_producto"
    __table_args__ = (UniqueConstraint("bodega_id", "codigo", name="uq_notas_producto_bodega_codigo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    bodega_id: Mapped[int] = mapped_column(ForeignKey("bodegas.id"), nullable=False)
    codigo: Mapped[str] = mapped_column(String(50), nullable=False)
    nota: Mapped[str] = mapped_column(String(255), nullable=False)
    actualizado_por: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)
    actualizado_en: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
