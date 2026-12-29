from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from app.services.seccionados import CONVERSIONES_DE_LAMINA, LAMINA_LISA, SECCIONES_POR_TIPO_PRODUCTO, TIPOS_LINEA_ROLLO
from app.models.apartado import EstadoApartado, ModalidadApartado
from app.services.empresas import AMBAS_EMPRESAS, EMPRESAS_CONOCIDAS
from app.schemas.fechas import ModeloConFechasUtc


class ApartadoItemCrear(BaseModel):
    # La modalidad decide qué campos de abajo son obligatorios (ver
    # `_exigir_campos_segun_modalidad`) -- por defecto POR_ROLLO para no
    # romper a ningún llamador existente que todavía no la envíe.
    modalidad: ModalidadApartado = ModalidadApartado.POR_ROLLO
    descripcion: str = ""
    # Posición de la línea en el formulario.
    orden: int | None = None
    cantidad: float = Field(gt=0)

    # Solo para POR_ROLLO.
    codigo_interno: str | None = None
    medida: float | None = Field(default=None, gt=0)
    # Solo POR_ROLLO: "" / "teja", "caballete" o "flanche" (ver seccionados).
    # "lamina_lisa" solo en una orden de producción interna.
    tipo_producto: str = ""
    # Orden interna, lámina lisa: en qué se convierte y qué bodega la convierte
    # (None = la misma de la línea).
    convertir_en: str = ""
    bodega_conversion_id: int | None = None

    # Solo para POR_STOCK.
    producto_id: int | None = None

    # Solo al crear: bodega de donde sale ESTA línea, si es distinta a la de la
    # cotización. Una cotización con material de varias bodegas se guarda como
    # una cotización por bodega, con el mismo número (ver crear_apartado).
    bodega_id: int | None = None
    # Empresa de la que sale el material de ESTA línea ("" = la de la
    # cotización). Una cotización de Asia puede llevar material de
    # Arquitejas: sigue siendo una sola cotización y lo que salga de esa
    # línea queda como préstamo (ver services/prestamos.py).
    empresa: str = ""

    # "Rollo completo" (POR_ROLLO): el rollo entero que se vende. El código,
    # la cantidad (1) y la medida (sus metros) los pone el backend.
    rollo_id: int | None = None

    # Solo POR_STOCK: el sistema no tiene ese producto (0 o negativo) pero
    # sí está en la bodega; se aparta igual (ver ApartadoItem.hay_fisico).
    hay_fisico: bool = False
    # Solo POR_STOCK: se venden unidades de segunda del producto.
    de_segunda: bool = False

    # Siigo Nube (opcionales hasta que la cotización se sube a Siigo): precio
    # por unidad de Siigo, cantidad en esa unidad (kilos, centímetros o
    # unidades) y código del producto en Siigo.
    precio: float | None = Field(default=None, ge=0)
    siigo_cantidad: float | None = Field(default=None, ge=0)
    siigo_producto: str = Field(default="", max_length=60)
    # Va incluida en otra línea de Siigo (capuchón con su tornillo): no sube.
    siigo_incluido: bool = False

    @model_validator(mode="after")
    def _exigir_campos_segun_modalidad(self) -> "ApartadoItemCrear":
        self.empresa = (self.empresa or "").strip().upper()
        if self.modalidad != ModalidadApartado.POR_STOCK:
            self.hay_fisico = False
            self.de_segunda = False
        if self.empresa == AMBAS_EMPRESAS:
            # "Material de las dos empresas": solo lámina por producir (un
            # producto o un rollo completo es de una sola empresa).
            if self.modalidad != ModalidadApartado.POR_ROLLO or self.rollo_id:
                raise ValueError("\"Material de las dos empresas\" solo se puede en una línea de lámina por producir.")
        elif self.empresa and self.empresa not in EMPRESAS_CONOCIDAS:
            raise ValueError("La empresa del material de cada línea debe ser Arquitejas o Asia Business.")
        # Los códigos de clasificación van en mayúsculas ("la50170,38" -> "LA50170,38").
        if self.codigo_interno:
            self.codigo_interno = self.codigo_interno.strip().upper()
        self.tipo_producto = (self.tipo_producto or "").strip().lower()
        if self.tipo_producto == "teja" or self.modalidad != ModalidadApartado.POR_ROLLO:
            self.tipo_producto = ""
        if self.tipo_producto not in (*TIPOS_LINEA_ROLLO, LAMINA_LISA):
            raise ValueError("El tipo de la línea debe ser teja, caballete, flanche o lámina lisa.")
        self.convertir_en = (self.convertir_en or "").strip().lower()
        if self.tipo_producto == LAMINA_LISA:
            # "" = queda lisa; desarrollo40 = 3 tiras sin doblar (ver seccionados).
            if self.convertir_en not in ("", *CONVERSIONES_DE_LAMINA):
                raise ValueError("Di en qué se convierte la lámina lisa: caballetes, flanches, desarrollo 40 o que queda lisa.")
        elif self.modalidad == ModalidadApartado.POR_STOCK and self.convertir_en == "caballete":
            # Tiras de desarrollo 40 del stock que se convierten en caballetes
            # (solo en una orden interna, ver ApartadoCrear).
            self.bodega_conversion_id = None
        else:
            self.convertir_en, self.bodega_conversion_id = "", None
        if self.modalidad == ModalidadApartado.POR_ROLLO and self.rollo_id:
            return self
        if self.modalidad == ModalidadApartado.POR_ROLLO:
            if not self.codigo_interno or not self.codigo_interno.strip():
                raise ValueError("Indica el código de clasificación (codigo_interno) para un ítem POR_ROLLO.")
            if not self.medida:
                raise ValueError("Indica la medida (metros por unidad) para un ítem POR_ROLLO.")
        else:
            if not self.producto_id:
                raise ValueError("Indica el producto (producto_id) para un ítem POR_STOCK.")
        return self


class ApartadoCrear(BaseModel):
    # Bodega de donde sale el material. La elige Admin Inventario (quien crea
    # los apartados); para cualquier otro rol se ignora y se usa la suya.
    bodega_id: int | None = None
    # Permite apartar más de lo que hay: material ya comprado que todavía no
    # llega. El apartado queda "esperando material" y no se puede enviar a
    # producción hasta que se le dé ingreso (ver faltantes_apartado).
    material_en_camino: bool = False
    numero_cotizacion: str = Field(min_length=1, max_length=32)
    # De qué empresa sale el material (obligatorio): "AR" o "ABG".
    empresa: str
    cliente: str = ""
    observaciones: str = ""
    # Orden de producción interna (Admin Inventario): solo líneas de lámina
    # por producir; lo producido entra al stock.
    orden_interna: bool = False
    # Traslado a una bodega sin inventario en el sistema (ej. "San Gil"); "" = cotización.
    traslado_a: str = Field(default="", max_length=60)
    # Traslado: la cotización que se hizo directo en Siigo para ese material (ej. "C-1-4140").
    siigo_numero_traslado: str = Field(default="", max_length=30)
    # Cotización que ya hicieron a mano en Siigo (ej. "4330"): no se crea otra
    # allá, se enlaza con esa (ahora o cuando Siigo responda).
    siigo_hecha_a_mano: str = Field(default="", max_length=30)
    items: list[ApartadoItemCrear]
    # Siigo Nube: cédula/NIT del cliente, impuestos que lleva y vendedor de Siigo.
    cliente_identificacion: str = Field(default="", max_length=20)
    siigo_iva: bool = True
    siigo_retefuente: bool = False
    siigo_vendedor: int | None = None
    siigo_centro_costo: int | None = None
    # Contra qué precio de la lista se revisa: "cliente_final", "mayorista", "exento" ("" = sin revisar).
    tipo_cliente: str = Field(default="", max_length=20)
    # Fabricación con material del cliente (maquila): solo líneas de teja,
    # caballete o flanche por producir; el cliente trae el material.
    maquila: bool = False

    @model_validator(mode="after")
    def _empresa_valida(self) -> "ApartadoCrear":
        self.empresa = (self.empresa or "").strip().upper()
        if self.empresa not in EMPRESAS_CONOCIDAS:
            raise ValueError("Elige de qué empresa sale el material: Arquitejas o Asia Business.")
        if self.maquila:
            if self.orden_interna or self.traslado_a.strip():
                raise ValueError("La fabricación con material del cliente es una cotización: no puede ser orden interna ni traslado.")
            if any(i.modalidad != ModalidadApartado.POR_ROLLO or i.rollo_id for i in self.items):
                raise ValueError("Con material del cliente solo van líneas de teja, caballete, flanche o lámina lisa por fabricar "
                                 "(los productos de stock van en otra cotización).")
            for i in self.items:
                # El material es del cliente: ni de Arquitejas ni de Asia.
                i.empresa = ""
        self.traslado_a = " ".join(self.traslado_a.split())
        lisas = [i for i in self.items if i.tipo_producto == LAMINA_LISA]
        if not self.orden_interna:
            for i in self.items:
                if i.modalidad == ModalidadApartado.POR_STOCK:
                    i.convertir_en = ""
        if self.orden_interna:
            if any((i.modalidad != ModalidadApartado.POR_ROLLO or i.rollo_id)
                   and not (i.modalidad == ModalidadApartado.POR_STOCK and i.convertir_en == "caballete") for i in self.items):
                raise ValueError("Una orden de producción interna solo lleva lámina por producir o tiras de desarrollo 40 para convertir en caballetes.")
            # "" = no se convierte: queda como lámina lisa en el inventario.
            for i in lisas:
                if i.convertir_en not in ("", *CONVERSIONES_DE_LAMINA):
                    raise ValueError("Di en qué se convierte la lámina lisa: caballetes, flanches o que queda lisa.")
                if not i.convertir_en:
                    i.bodega_conversion_id = None
        elif self.traslado_a or self.maquila:
            # Traslado (San Gil) o maquila: la lámina lisa va tal cual, no se convierte aquí.
            for i in lisas:
                i.convertir_en, i.bodega_conversion_id = "", None
        elif lisas:
            raise ValueError("La lámina lisa solo se pide en una orden de producción interna o en un traslado.")
        if self.traslado_a and self.orden_interna:
            raise ValueError("Un traslado no es una orden de producción interna.")
        return self


class RolloUsadoEnSalida(BaseModel):
    """Un rollo de la hoja de vida física: de qué línea, cuál rollo y cuánto."""
    item_id: int
    referencia: str = Field(min_length=1)
    metros: float = Field(gt=0)


class RegistrarSalidaRequest(BaseModel):
    rollos: list[RolloUsadoEnSalida] = []
    # Líneas de producto de stock a descontar (caballetes, tornillos...).
    items_stock: list[int] = []


class LineaSeparar(BaseModel):
    """Una línea que pasa a la cotización nueva: completa o solo una parte."""
    item_id: int
    cantidad: float = Field(gt=0)


class CompletarConStockRequest(BaseModel):
    """Planta no produjo todas las unidades de una línea de rollo porque una
    (o varias) salieron de una que ya estaba en stock."""
    producto_id: int
    cantidad: int = Field(gt=0)
    # El sistema dice que no hay (0 o negativo) pero en la bodega sí están:
    # Planta las saca igual (ver apartados.completar_con_stock).
    hay_fisico: bool = False


class ProductoParaCompletar(BaseModel):
    id: int
    codigo: str
    descripcion: str
    disponible: float


class StockParaCompletarResponse(BaseModel):
    # Cuántas unidades de la línea se pueden completar con stock (las que
    # todavía no se han producido).
    max_unidades: int
    productos: list[ProductoParaCompletar]
    # Empresa del material de la línea: solo salen productos de esa empresa.
    empresa: str = ""


class SepararApartadoRequest(BaseModel):
    """Lo que pasa a una cotización nueva y el número de esa cotización."""
    lineas: list[LineaSeparar] = Field(min_length=1)
    numero_cotizacion: str = Field(min_length=1, max_length=32)
    cliente: str | None = Field(default=None, max_length=150)


class UnirApartadoRequest(BaseModel):
    """La otra cotización (misma bodega) que se une a esta y deja de existir."""
    numero_cotizacion: str = Field(min_length=1, max_length=32)


class ApartadoItemEditar(ApartadoItemCrear):
    # Línea que ya existe (se modifica); sin id es una línea nueva.
    id: int | None = None


class ApartadoEditar(ApartadoCrear):
    items: list[ApartadoItemEditar]
    # Edición de la cotización COMPLETA (Admin Inventario): las otras partes
    # (otras bodegas, mismo número) que se editan junto con esta. Cada línea
    # trae su bodega_id y al guardar se reparte entre las partes.
    otras_partes_ids: list[int] = []


class ApartadoItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    orden: int | None = None
    modalidad: ModalidadApartado
    codigo_interno: str | None = None
    descripcion: str
    cantidad: float
    medida: float | None = None
    metros_requeridos: float | None = None
    metros_consumidos: float
    producto_id: int | None = None
    stock_descontado: bool
    metros_pendientes: float | None = None
    tiene_produccion_registrada: bool = False
    rollo_id: int | None = None
    rollo_referencia: str | None = None
    producto_codigo: str | None = None
    producto_descripcion: str | None = None
    # Producto de stock de lámina: largo de cada pieza y si es teja, caballete o flanche.
    producto_metros_por_unidad: float | None = None
    producto_calibre: str = ""
    producto_tipo: str = ""
    producto_familia: str = ""
    producto_segunda: float = 0
    tipo_producto: str = ""
    # "" = material de la empresa de la cotización.
    empresa_material: str = ""
    hay_fisico: bool = False
    de_segunda: bool = False
    convertir_en: str = ""
    bodega_conversion_id: int | None = None
    laminas_convertidas: float = 0
    precio: float | None = None
    siigo_cantidad: float | None = None
    siigo_producto: str = ""
    siigo_incluido: bool = False
    # Producida en otra bodega (y si todavía viene en camino).
    producida_en_id: int | None = None
    producida_en_nombre: str = ""
    en_camino: bool = False


class RolloParaApartarResponse(BaseModel):
    """Un rollo que se puede vender completo en una cotización."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    identificador_rollo: str
    codigo_interno: str
    descripcion: str = ""
    color_material: str = ""
    calibre: float = 0
    empresa: str = ""
    peso_neto: float | None = None
    metros_disponibles: float
    # Lo que pesa hoy (ver apartados.kilos_actuales_rollo).
    peso_actual_kg: int | None = None
    # Va en un envío de Admin Inventario hacia esta bodega (todavía no confirmado).
    en_camino: bool = False


class OtraBodegaConMaterial(BaseModel):
    """Bodega (que traslada) donde hay libre de lo que se está apartando."""
    bodega_id: int
    bodega: str
    cantidad: float


class OtraEmpresaConMaterial(BaseModel):
    """En la MISMA bodega hay libre de la otra empresa (ej. Asia no tiene,
    Arquitejas sí): la pantalla ofrece cambiar el material de la línea."""
    empresa: str
    cantidad: float
    # Lo que esa empresa tiene sin prometer en todas las bodegas.
    total: float = 0


class SiguienteNumeroResponse(BaseModel):
    numero: str


class DisponibilidadCodigoResponse(BaseModel):
    """Material que hay de un código de clasificación (color + calibre), para
    que la encargada de inventario vea cuánto puede apartar antes de crearlo."""
    codigo_interno: str
    familia: str
    color_material: str
    calibre: float
    cantidad_rollos: int
    metros_disponibles: float
    metros_reservados: float
    metros_consumidos: float
    metros_en_camino: float = 0
    metros_por_repartir: float = 0
    metros_esperando: float = 0
    metros_para_apartar: float = 0
    # Sin prometer de la empresa elegida en todas las bodegas (con lo en camino).
    disponible_empresa: float | None = None
    # Dónde más hay libre de este código (de la misma empresa), de más a menos.
    otras_bodegas: list[OtraBodegaConMaterial] = []
    otras_empresas: list[OtraEmpresaConMaterial] = []


class ReservaCodigoResponse(BaseModel):
    """Metros reservados (apartados activos) de un código, agregados para toda
    la bodega — usado en "Rollos almacenados" para mostrar el stock físico ya
    descontado por reservas, sin tener que consultarlo código por código."""
    codigo_interno: str
    metros_reservados: float


class DisponibilidadProductoResponse(BaseModel):
    """Análogo a `DisponibilidadCodigoResponse`, pero para un `Producto` de
    stock: cuánto hay, cuánto ya está reservado por apartados activos, y
    cuánto queda disponible antes de crear un apartado POR_STOCK."""
    producto_id: int
    codigo: str
    descripcion: str
    stock: float
    cantidad_reservada: float
    cantidad_disponible: float
    # Lo que se puede prometer en toda la empresa y dónde hay fuera de esta bodega.
    disponible_empresa: float | None = None
    en_otras_bodegas: str = ""
    otras_bodegas: list[OtraBodegaConMaterial] = []
    otras_empresas: list[OtraEmpresaConMaterial] = []


class RolloDelClienteResponse(BaseModel):
    """Un rollo (o pedazo) que trajo el cliente para su fabricación."""
    id: int
    referencia: str
    codigo: str  # el de clasificación, sin el "MAQ<id>-"
    metros_recibidos: float
    kilos_recibidos: float | None = None
    metros_usados: float = 0
    metros_devueltos: float = 0
    metros_quedan: float = 0
    estado: str = ""


class MaterialClienteResponse(BaseModel):
    """Lo que trajo el cliente y qué pasó con eso (metros y kilos):
    recibido = usado en lo fabricado + devuelto + lo que queda + merma."""
    rollos: list[RolloDelClienteResponse] = []
    metros_recibidos: float = 0
    metros_usados: float = 0
    metros_devueltos: float = 0
    metros_quedan: float = 0
    metros_merma: float = 0
    kilos_recibidos: float | None = None
    kilos_usados: float | None = None
    kilos_devueltos: float | None = None
    kilos_quedan: float | None = None
    kilos_merma: float | None = None
    # Lo que piden las líneas y todavía no hay del cliente (por código).
    faltan: list[str] = []


class RecibirMaterialClienteRequest(BaseModel):
    """El cliente trajo un rollo (o un pedazo) para su fabricación."""
    codigo_interno: str = Field(min_length=1, max_length=40)
    referencia: str = Field(min_length=1, max_length=50)
    metros: float = Field(gt=0)
    kilos: float | None = Field(default=None, gt=0)
    color: str = Field(default="", max_length=60)
    observaciones: str = Field(default="", max_length=300)


class DevolverMaterialClienteRequest(BaseModel):
    observaciones: str = Field(default="", max_length=300)


class EnviarABodegaRequest(BaseModel):
    """Lo producido aquí se entrega en otra bodega."""
    bodega_destino_id: int
    transporta: str = Field(default="", max_length=150)
    observaciones: str = Field(default="", max_length=300)


class ApartadoResponse(ModeloConFechasUtc):
    model_config = ConfigDict(from_attributes=True)
    id: int
    salida_pendiente: bool = False
    orden_interna: bool = False
    traslado_a: str = ""
    # Fabricación con material del cliente: sus rollos y el cuadre de kilos.
    maquila: bool = False
    material_cliente: "MaterialClienteResponse | None" = None
    bodega_id: int
    bodega_nombre: str = ""
    # Envío de lo producido a otra bodega ("" / "en_camino" / "recibido").
    envio_estado: str = ""
    envio_destino_bodega_id: int | None = None
    envio_destino_nombre: str = ""
    envio_origen_bodega_id: int | None = None
    envio_origen_nombre: str = ""
    envio_transporta: str = ""
    envio_enviado_por: str = ""
    envio_fecha_envio: datetime | None = None
    envio_recibido_por: str = ""
    envio_fecha_recibido: datetime | None = None
    numero_cotizacion: str
    empresa: str = ""
    cliente: str
    creado_por: str
    fecha_creacion: datetime
    estado: EstadoApartado
    enviado_a_produccion_por: str
    fecha_enviado_a_produccion: datetime | None
    aprobada_por: str = ""
    aprobada_en: datetime | None = None
    despacho_autorizado_por: str = ""
    despacho_autorizado_en: datetime | None = None
    cancelado_por: str
    fecha_cancelado: datetime | None
    fecha_entregado: datetime | None
    observaciones: str
    stock_separado_confirmado: bool
    stock_separado_por: str
    stock_separado_en: datetime | None
    items: list[ApartadoItemResponse] = []
    # Lo que todavía no ha llegado a la bodega (ej. "faltan 200 m de LA50170,50").
    faltantes: list[str] = []
    # Todo lo que falta ya viene en camino hacia la bodega (traslado
    # despachado, importación o por repartir): se puede enviar a producción.
    faltantes_en_camino: bool = False
    # Otras partes activas de la misma cotización: "SANTANDER", "3811-AR (RICAURTE)".
    otras_partes: list[str] = []
    cliente_identificacion: str = ""
    siigo_id: str = ""
    siigo_numero: str = ""
    siigo_total: float | None = None
    siigo_iva: bool = True
    siigo_retefuente: bool = False
    siigo_vendedor: int | None = None
    siigo_centro_costo: int | None = None
    tipo_cliente: str = ""
    fecha_siigo: datetime | None = None
    siigo_pendiente: bool = False
    siigo_error: str = ""

    @field_serializer("fecha_creacion", "fecha_enviado_a_produccion", "fecha_cancelado", "fecha_entregado", "stock_separado_en", "fecha_siigo",
                      "envio_fecha_envio", "envio_fecha_recibido", when_used="json")
    def _serializar_fechas_opcionales(self, valor: datetime | None) -> str | None:
        if valor is None:
            return None
        if valor.tzinfo is None:
            valor = valor.replace(tzinfo=timezone.utc)
        return valor.isoformat().replace("+00:00", "Z")
