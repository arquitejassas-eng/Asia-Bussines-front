import enum

from sqlalchemy import func, DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text, text, false, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class EstadoApartado(str, enum.Enum):
    APARTADO = "apartado"  # material reservado; incluye "pendiente de producción"
    ENVIADO_A_PRODUCCION = "enviado_a_produccion"
    EN_PRODUCCION = "en_produccion"
    PRODUCCION_TERMINADA = "produccion_terminada"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"


class ModalidadApartado(str, enum.Enum):
    """De qué se reserva un `ApartadoItem` — vive por ítem, nunca en el
    `Apartado`: un mismo apartado puede mezclar ítems de ambas modalidades
    (ver `app/services/apartados.py::marcar_produccion_terminada`)."""
    POR_ROLLO = "por_rollo"
    POR_STOCK = "por_stock"


class Apartado(Base):
    """
    Reserva de material de una cotización de cliente (módulo "Apartados").
    Cliente y número de cotización son texto libre, igual que `responsable`
    o `proveedor` en el resto del sistema — no existe una tabla de clientes.
    El material se reserva por FAMILIA (ver `ApartadoItem`), nunca por rollo
    específico; la disponibilidad real se calcula agregando `Rollo` con los
    apartados activos (`app/services/apartados.py::disponibilidad_por_codigo`).
    """

    __tablename__ = "apartados"
    __table_args__ = (
        # Una cotización activa por bodega. La anulada, la terminada y la
        # entregada no cuentan: su número se puede volver a usar (ej. Ricaurte
        # ya terminó su parte y le pasan otra línea de la misma cotización).
        Index("uq_apartados_bodega_cotizacion_activa", "bodega_id", "numero_cotizacion", unique=True,
              postgresql_where=text("estado IN ('APARTADO', 'ENVIADO_A_PRODUCCION', 'EN_PRODUCCION')"), sqlite_where=text("estado IN ('APARTADO', 'ENVIADO_A_PRODUCCION', 'EN_PRODUCCION')")),
        Index("ix_apartados_bodega_estado", "bodega_id", "estado"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bodega_id: Mapped[int] = mapped_column(ForeignKey("bodegas.id"), nullable=False, index=True)

    numero_cotizacion: Mapped[str] = mapped_column(String(32), nullable=False)
    cliente: Mapped[str] = mapped_column(String(150), default="")
    # Empresa de la que sale el material: "AR" (Arquitejas) o "ABG" (Asia
    # Business), mismas siglas que Rollo.empresa. Informativo: le dice a la
    # bodega y a Planta de qué empresa tomar los rollos.
    empresa: Mapped[str] = mapped_column(String(10), default="")
    # "Pendiente por dar salida": el material ya salió (en el Excel,
    # REFERENCIA = "SI") pero no se sabe de qué rollo. Sigue apartado (así
    # nadie lo vende) hasta que se registre la salida con la hoja de vida;
    # no va a Planta. Al completar la salida queda Entregado.
    salida_pendiente: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Orden de producción interna de Admin Inventario (sin cliente): lo que
    # Planta produce para ella entra al stock y la orden se cierra sola (no
    # hay "Salida"). Número "OI-0001".
    orden_interna: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Traslado a una bodega que no lleva inventario en el sistema (San Gil):
    # sin cliente, precios ni Siigo; al darle "Salida" el material se
    # descuenta y no entra a ninguna bodega. Número "TR-0001". "" = cotización normal.
    traslado_a: Mapped[str] = mapped_column(String(60), default="", server_default="")
    # Fabricación con material del cliente (maquila): el cliente trae el rollo
    # y solo se le cobra la fabricación. Su material no es stock nuestro: sus
    # líneas usan el código "MAQ<id>-<código>" (ver services/maquila.py), así
    # nada más aparta ni usa esos rollos, y lo que sobre se le devuelve.
    maquila: Mapped[bool] = mapped_column(default=False, server_default=false())

    creado_por: Mapped[str] = mapped_column(String(150), default="")
    fecha_creacion: Mapped[DateTime] = mapped_column(DateTime(timezone=True))
    estado: Mapped[EstadoApartado] = mapped_column(Enum(EstadoApartado), default=EstadoApartado.APARTADO, index=True)

    # Ventas y maquilas no se envían a producción hasta que alguien con el
    # permiso "aprobar" la apruebe (services/apartados.py::aprobar_cotizacion).
    # Se aprueba la cotización entera: todas sus partes. "" = sin aprobar.
    aprobada_por: Mapped[str] = mapped_column(String(150), default="", server_default="")
    aprobada_en: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Lo mismo para la Salida: no se despacha hasta que lo autoricen.
    despacho_autorizado_por: Mapped[str] = mapped_column(String(150), default="", server_default="")
    despacho_autorizado_en: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    enviado_a_produccion_por: Mapped[str] = mapped_column(String(150), default="")
    fecha_enviado_a_produccion: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    cancelado_por: Mapped[str] = mapped_column(String(150), default="")
    fecha_cancelado: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    fecha_entregado: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    observaciones: Mapped[str] = mapped_column(Text, default="")

    # Confirmacion de que el stock (items POR_STOCK) de esta cotizacion ya se
    # separo fisicamente -- requisito para registrar produccion de sus items
    # POR_ROLLO (ver services/produccion.py::_apartado_item_para_produccion).
    # A nivel de Apartado, no por item: se crean todos juntos y es una sola
    # confirmacion por cotizacion.
    stock_separado_confirmado: Mapped[bool] = mapped_column(default=False)
    stock_separado_por: Mapped[str] = mapped_column(String(150), default="")
    stock_separado_en: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Siigo Nube (ver services/siigo_cotizacion.py): cédula/NIT del cliente y,
    # si la cotización se subió a Siigo, cómo quedó allá. Todas las partes de
    # una cotización repartida en varias bodegas apuntan a la MISMA de Siigo.
    cliente_identificacion: Mapped[str] = mapped_column(String(20), default="", server_default="")
    siigo_id: Mapped[str] = mapped_column(String(60), default="", server_default="")
    siigo_numero: Mapped[str] = mapped_column(String(30), default="", server_default="")  # ej. "C-1-3966"
    siigo_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    siigo_iva: Mapped[bool] = mapped_column(default=True, server_default=true())
    # "cliente_final", "mayorista" o "exento": contra qué precio de la lista
    # se revisa cada línea (services/precios.py). "" = cotización vieja, sin revisar.
    tipo_cliente: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    siigo_retefuente: Mapped[bool] = mapped_column(default=False, server_default=false())
    siigo_vendedor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Centro de costo de Siigo (el de Arquitejas lo exige; lo escoge el vendedor).
    siigo_centro_costo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fecha_siigo: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # La cotización es de las que van a Siigo pero el último envío falló (Siigo
    # no respondió, el cliente no existe allá...): se guardó igual y queda
    # pendiente de subir (sin siigo_id) o de actualizar (con siigo_id).
    siigo_pendiente: Mapped[bool] = mapped_column(default=False, server_default=false())
    siigo_error: Mapped[str] = mapped_column(Text, default="", server_default="")

    # Lo producido en una bodega que se entrega en otra (ej. se fabrica en
    # Santander y sale de Ricaurte): la bodega donde se produjo lo envía
    # ("en_camino") y la otra lo recibe ("recibido"); al recibirlo la parte
    # pasa a esa bodega (bodega_id), que es la que le da la Salida.
    envio_estado: Mapped[str] = mapped_column(String(20), default="", server_default="")
    envio_destino_bodega_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)
    envio_origen_bodega_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)
    envio_transporta: Mapped[str] = mapped_column(String(150), default="", server_default="")
    envio_enviado_por: Mapped[str] = mapped_column(String(150), default="", server_default="")
    envio_fecha_envio: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    envio_recibido_por: Mapped[str] = mapped_column(String(150), default="", server_default="")
    envio_fecha_recibido: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Siempre en el orden del formulario (Postgres no garantiza ningún orden
    # sin ORDER BY). `orden` es la posición; las líneas que no la tienen
    # (viejas o creadas fuera del formulario) van por su id.
    items = relationship("ApartadoItem", back_populates="apartado", cascade="all, delete-orphan",
                         order_by=lambda: [func.coalesce(ApartadoItem.orden, ApartadoItem.id), ApartadoItem.id])
    bodega = relationship("Bodega", foreign_keys=[bodega_id])
    envio_destino_bodega = relationship("Bodega", foreign_keys=[envio_destino_bodega_id])
    envio_origen_bodega = relationship("Bodega", foreign_keys=[envio_origen_bodega_id])

    @property
    def bodega_nombre(self) -> str:
        return self.bodega.nombre if self.bodega else ""

    @property
    def envio_destino_nombre(self) -> str:
        return self.envio_destino_bodega.nombre if self.envio_destino_bodega else ""

    @property
    def envio_origen_nombre(self) -> str:
        return self.envio_origen_bodega.nombre if self.envio_origen_bodega else ""


class ApartadoItem(Base):
    """Línea de producto solicitado dentro de un apartado (ej. "10 tejas de 6 metros"
    o "100 AM-A"). `modalidad` decide qué campos aplican:

    POR_ROLLO (comportamiento original, sin cambios): se reserva por
    `codigo_interno` — el mismo código de clasificación (color + calibre) por
    el que ya se agrupan los rollos en "Rollos almacenados" y por el que
    `registrar_produccion` exige que todos los rollos consumidos coincidan.
    Usa `medida`/`metros_requeridos`/`metros_consumidos`. No se usa
    `Rollo.familia`: ese campo no se diferencia hoy en ningún flujo de carga
    (siempre queda "Rollos de acero").

    POR_STOCK (nuevo): se reserva un `Producto` concreto por `producto_id` —
    su identidad es `Producto.id`, nunca un código agregado (mismo criterio
    que ya usa `app/services/movimientos.py`). `codigo_interno`/`medida`/
    `metros_requeridos` quedan `NULL` (no tienen sentido para stock).
    `stock_descontado` es la guarda de idempotencia: se marca `true` la única
    vez que `marcar_produccion_terminada` descuenta `Producto.stock` para
    este ítem, para que una segunda llamada no vuelva a descontar.
    """

    __tablename__ = "apartado_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    apartado_id: Mapped[int] = mapped_column(ForeignKey("apartados.id"), nullable=False, index=True)
    # Posición de la línea en el formulario (se puede insertar una en la mitad).
    orden: Mapped[int | None] = mapped_column(Integer, nullable=True)

    modalidad: Mapped[ModalidadApartado] = mapped_column(String(20), default=ModalidadApartado.POR_ROLLO)

    codigo_interno: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    descripcion: Mapped[str] = mapped_column(String(255), default="")
    cantidad: Mapped[float] = mapped_column(Float, nullable=False)
    # POR_ROLLO: metros por unidad. POR_STOCK (opcional): cortar cada unidad a
    # esta medida en metros (ej. teja UPVC de 11,80 cortada a 7); lo hace Planta.
    medida: Mapped[float | None] = mapped_column(Float, nullable=True)
    metros_requeridos: Mapped[float | None] = mapped_column(Float, nullable=True)  # ver seccionados.metros_de_linea (solo POR_ROLLO)
    # Solo POR_ROLLO: "" = teja / lámina por metro; "caballete" o "flanche" se
    # cortan a lo ancho del rollo (3 o 5 por corte), así que la lámina que se
    # aparta es cortes × medida y no cantidad × medida.
    tipo_producto: Mapped[str] = mapped_column(String(20), default="", server_default="")
    metros_consumidos: Mapped[float] = mapped_column(Float, default=0)

    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id"), nullable=True, index=True)  # solo POR_STOCK
    stock_descontado: Mapped[bool] = mapped_column(default=False)  # solo POR_STOCK
    # Solo POR_STOCK: se venden unidades de segunda (sale de Producto.stock_segunda).
    de_segunda: Mapped[bool] = mapped_column(default=False, server_default=false())

    # Empresa de la que sale el material de ESTA línea cuando no es la de la
    # cotización ("" = la de la cotización): una cotización de Asia puede
    # llevar lámina o caballetes de Arquitejas. Sigue siendo una sola
    # cotización; lo que sale de la otra empresa queda como préstamo (ver
    # services/prestamos.py). Usar `empresa_de_linea`, no este campo solo.
    empresa_material: Mapped[str] = mapped_column(String(10), default="", server_default="")
    # Solo POR_STOCK: el sistema no tenía ese producto (en 0 o en negativo)
    # pero Admin Inventario confirmó que sí está en la bodega. La línea no
    # aparta stock (no cuenta como reservado ni como faltante) y al salir
    # entra y sale la misma cantidad: el número del sistema no cambia y queda
    # en "Sacado sin existencia" (ver apartados.sacar_sin_existencia).
    hay_fisico: Mapped[bool] = mapped_column(default=False, server_default=false())

    # "Rollo completo": la línea vende un rollo entero y ESE rollo queda
    # apartado solo para esta cotización (nadie más lo puede consumir,
    # producir ni trasladar). Sigue siendo POR_ROLLO: código, metros
    # requeridos y consumidos funcionan igual que siempre. No va a Planta:
    # se le da salida al rollo entero desde Apartados.
    rollo_id: Mapped[int | None] = mapped_column(ForeignKey("rollos.id"), nullable=True, index=True)

    # Orden interna, línea de lámina lisa: en qué se convierte ("caballete" o
    # "flanche"), qué bodega la convierte (NULL = la misma de la orden) y
    # cuántas láminas se han convertido (ver produccion.convertir_lamina_lisa).
    convertir_en: Mapped[str] = mapped_column(String(20), default="", server_default="")
    bodega_conversion_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)
    laminas_convertidas: Mapped[float] = mapped_column(Float, default=0, server_default="0")

    # Siigo Nube: precio por unidad de Siigo (kilo, centímetro o unidad), la
    # cantidad en esa unidad (el programa la sugiere desde los metros) y el
    # producto de Siigo de esta línea.
    precio: Mapped[float | None] = mapped_column(Float, nullable=True)
    siigo_cantidad: Mapped[float | None] = mapped_column(Float, nullable=True)
    siigo_producto: Mapped[str] = mapped_column(String(60), default="", server_default="")
    # La línea va incluida en otra línea de Siigo (ej. el capuchón en
    # "TORNILLO 2\" CON CAPUCHON AZUL"): descuenta su inventario pero no sube.
    siigo_incluido: Mapped[bool] = mapped_column(default=False, server_default=false())

    # Línea producida en OTRA bodega y pasada a esta parte de la cotización
    # (ej. la fibra la hace Maxitejas y la entrega Ricaurte): ya está lista,
    # no aparta nada aquí. `en_camino` mientras la bodega no confirme que llegó
    # (hasta entonces no se le puede dar la Salida a la cotización).
    producida_en_id: Mapped[int | None] = mapped_column(ForeignKey("bodegas.id"), nullable=True)
    en_camino: Mapped[bool] = mapped_column(default=False, server_default=false())

    @property
    def producida_en_nombre(self) -> str:
        return self.producida_en.nombre if self.producida_en is not None else ""

    @property
    def bodega_conversion(self) -> int | None:
        """Bodega donde se convierten las láminas (la de la orden si no se dijo otra)."""
        if not self.convertir_en:
            return None
        return self.bodega_conversion_id or (self.apartado.bodega_id if self.apartado is not None else None)

    @property
    def laminas_por_convertir(self) -> float:
        if not self.convertir_en:
            return 0.0
        return max(round((self.cantidad or 0) - (self.laminas_convertidas or 0), 2), 0.0)

    @property
    def empresa_de_linea(self) -> str:
        """De qué empresa sale el material de esta línea."""
        return self.empresa_material or (self.apartado.empresa if self.apartado is not None else "") or ""

    @property
    def rollo_referencia(self) -> str | None:
        return self.rollo.identificador_rollo if self.rollo is not None else None

    # Producto de stock que se apartó: la descripción escrita puede ser igual en
    # dos líneas (ej. tornillo y capuchón), el código dice cuál es cuál.
    @property
    def producto_codigo(self) -> str | None:
        return self.producto.codigo if self.producto is not None else None

    @property
    def producto_descripcion(self) -> str | None:
        return self.producto.descripcion if self.producto is not None else None

    @property
    def producto_metros_por_unidad(self) -> float | None:
        """Largo de cada pieza del producto de stock (teja, caballete, flanche): para mostrar los metros."""
        if self.producto is None or not self.producto.metros_por_unidad:
            return None
        return float(self.producto.metros_por_unidad)

    @property
    def producto_calibre(self) -> str:
        """Calibre del producto de stock (UPVC: "1,8mm"): para revisar la lista de precios."""
        return (self.producto.calibre or "") if self.producto is not None else ""

    @property
    def producto_tipo(self) -> str:
        return (self.producto.tipo_producto or "") if self.producto is not None else ""

    @property
    def producto_familia(self) -> str:
        """Familia del producto de stock: la hoja impresa pone su unidad (metros, unidades...)."""
        return (self.producto.familia or "") if self.producto is not None else ""

    @property
    def producto_segunda(self) -> float:
        """Unidades de segunda que tiene hoy el producto de stock."""
        return float(self.producto.stock_segunda or 0) if self.producto is not None else 0.0

    @property
    def metros_pendientes(self) -> float | None:
        """Solo tiene sentido para POR_ROLLO -- None para POR_STOCK."""
        if self.metros_requeridos is None:
            return None
        return round(self.metros_requeridos - self.metros_consumidos, 2)

    @property
    def tiene_produccion_registrada(self) -> bool:
        return bool(self.producciones)

    apartado = relationship("Apartado", back_populates="items")
    producciones = relationship("Produccion", back_populates="apartado_item")
    producto = relationship("Producto")
    rollo = relationship("Rollo")
    producida_en = relationship("Bodega", foreign_keys=[producida_en_id])
