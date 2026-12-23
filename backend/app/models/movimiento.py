import enum

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Index, String, Text, event, false, inspect
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base


class TipoMovimiento(str, enum.Enum):
    ENTRADA = "entrada"
    SALIDA = "salida"
    TRASLADO = "traslado"
    TRANSFERENCIA = "transferencia"  # aceptación de una solicitud entre bodegas


class Movimiento(Base):
    """Historial global de inventario — cada bodega ve solo los movimientos
    donde participó como origen o destino."""

    __tablename__ = "movimientos"
    __table_args__ = (
        Index("ix_movimientos_origen_fecha", "bodega_origen_id", "fecha"),
        Index("ix_movimientos_destino_fecha", "bodega_destino_id", "fecha"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    fecha: Mapped[DateTime] = mapped_column(DateTime(timezone=True))
    tipo: Mapped[TipoMovimiento] = mapped_column(Enum(TipoMovimiento), nullable=False)
    motivo: Mapped[str] = mapped_column(String(60), default="")

    # Índice creado en la migración 20260903_01 (aquí para que el modelo lo diga también).
    producto_codigo: Mapped[str] = mapped_column(String(60), default="", index=True)
    producto_descripcion: Mapped[str] = mapped_column(String(255), default="")

    rollo_id: Mapped[int | None] = mapped_column(ForeignKey("rollos.id"), nullable=True, index=True)
    identificador_rollo: Mapped[str] = mapped_column(String(60), default="")

    bodega_origen_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)
    bodega_destino_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)

    cantidad: Mapped[float] = mapped_column(Float, nullable=False)
    usuario: Mapped[str] = mapped_column(String(150), default="")
    observaciones: Mapped[str] = mapped_column(Text, default="")
    cotizacion: Mapped[str] = mapped_column(String(32), default="")
    # Solo se informa en salidas hacia terceros (intercambio con otra
    # empresa, motivo="intercambio_externo") -- vacío en todo lo demás.
    empresa_externa: Mapped[str] = mapped_column(String(150), default="", index=True)
    # Empresa dueña de lo que se movió (AR/ABG; "" = no se supo). Se llena sola
    # al guardar (ver _empresa_de_movimientos): un mismo código puede ser de las
    # dos empresas en una bodega y el inventario a una fecha las separa con esto.
    empresa: Mapped[str] = mapped_column(String(10), default="", server_default="", nullable=False)
    # Salieron (o entraron) unidades de segunda del producto.
    de_segunda: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)
    # Revisar código: Admin Inventario responde «¿Fuiste tú?» en los ajustes
    # ("si" / "no"; "" = sin responder), quién respondió y cuándo.
    confirmacion: Mapped[str] = mapped_column(String(10), default="", server_default="", nullable=False)
    confirmado_por: Mapped[str] = mapped_column(String(150), default="", server_default="", nullable=False)
    fecha_confirmado: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@event.listens_for(Session, "before_flush")
def _empresa_de_movimientos(session: Session, _contexto, _instancias) -> None:
    """Pone la empresa a los movimientos nuevos que no la traen: la del rollo,
    o la del producto de ese código cuyo stock cambió en la misma operación (o,
    si en esas bodegas el código es de una sola empresa, esa)."""
    nuevos = [o for o in session.new if isinstance(o, Movimiento) and not (o.empresa or "") and o.producto_codigo]
    if not nuevos:
        return
    from app.models.producto import Producto
    from app.models.rollo import Rollo

    tocados = [o for o in session.new if isinstance(o, Producto)] + [
        o for o in session.dirty if isinstance(o, Producto) and inspect(o).attrs.stock.history.has_changes()]
    with session.no_autoflush:
        for m in nuevos:
            if m.rollo_id is not None:
                rollo = session.get(Rollo, m.rollo_id)
                if rollo is not None and rollo.empresa:
                    m.empresa = rollo.empresa
                continue
            bodegas = {b for b in (m.bodega_origen_id, m.bodega_destino_id) if b is not None}
            empresas = {p.empresa or "" for p in tocados if p.codigo == m.producto_codigo and p.bodega_id in bodegas}
            if not empresas and bodegas:
                empresas = {e or "" for (e,) in session.query(Producto.empresa).filter(
                    Producto.codigo == m.producto_codigo, Producto.bodega_id.in_(bodegas)).distinct()}
            if len(empresas) == 1:
                m.empresa = empresas.pop()
