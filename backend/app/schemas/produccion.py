from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.fechas import ModeloConFechasUtc


class ConsumoRolloProduccion(BaseModel):
    rollo_id: int
    metros: float = Field(gt=0)


class StockAdicionalItemCrear(BaseModel):
    """Una línea de unidades adicionales que quedaron disponibles más allá
    de lo que el apartado necesitaba (o, en producción libre, simplemente
    unidades que se quieren dejar en inventario). `calidad` clasifica cada
    línea por separado para poder tener, por ejemplo, 2 de Primera y 1 de
    Segunda con su propio motivo en la misma producción."""
    calidad: Literal["primera", "segunda"]
    cantidad: int = Field(gt=0)
    motivo_segunda: str = ""
    # Tejas: cada línea puede tener su propia medida (ej. 2 de 6 m y 3 de 3 m).
    # Sin ella se usa `metros_por_unidad` de la producción. Caballetes y
    # flanches usan siempre la de la producción (define el corte).
    metros_por_unidad: float | None = Field(default=None, gt=0)
    # De cuál de los rollos de esta producción salió (si se usaron varios).
    # Solo para el historial del rollo: no descuenta nada aparte.
    rollo_id: int | None = None
    # Tejas: modelo de las tejas de esta línea (ARQUITECTONICA, SUPERMIL...).
    # Vacío = el modelo de la producción.
    modelo: str = ""
    # Una teja de Segunda que en realidad es lámina lisa (sin el perfil de la
    # teja) se usa para caballetes o flanches: Planta dice para qué, cuántos
    # pedazos salen, cuánto mide cada uno y de qué calidad quedan, y entran
    # como esos caballetes/flanches. `cantidad` y `metros_por_unidad` siguen
    # siendo los de la lámina (lo que salió del rollo).
    lamina_lisa_para: Literal["", "caballete", "flanche"] = ""
    piezas: int | None = Field(default=None, gt=0)
    metros_pieza: float | None = Field(default=None, gt=0)
    calidad_piezas: Literal["primera", "segunda"] = "segunda"
    # Producción de caballetes/flanches: láminas lisas que también salieron
    # del rollo (cantidad × metros_por_unidad) y quedan en stock como lámina lisa.
    lamina_lisa: bool = False

    @model_validator(mode="after")
    def _exigir_motivo_si_segunda(self) -> "StockAdicionalItemCrear":
        if self.calidad == "segunda" and not self.motivo_segunda.strip():
            raise ValueError("Indica el motivo/descripción del defecto para una unidad de Segunda.")
        if self.lamina_lisa and not self.metros_por_unidad:
            raise ValueError("Indica cuánto mide cada lámina lisa.")
        if self.lamina_lisa_para:
            if self.calidad != "segunda":
                raise ValueError("Solo una línea de Segunda puede marcarse como lámina lisa.")
            if not self.piezas or not self.metros_pieza:
                raise ValueError("Para la lámina lisa indica cuántos pedazos salen y cuánto mide cada uno.")
        return self


class ProduccionCrear(BaseModel):
    # "teja" (default, todo el comportamiento existente) o un producto
    # "seccionado" (caballete/flanche): se corta distinto — cada corte de N
    # metros de largo del rollo produce SIEMPRE la misma cantidad de
    # unidades (el ancho del rollo se divide siempre en ese número de
    # secciones — 3 para caballete, 5 para flanche), así que
    # `cantidad_productos` + `metros_por_unidad` (la longitud) determinan
    # cuántos cortes hacen falta y cuánto sobra — ver
    # app/services/produccion.py::SECCIONES_POR_TIPO_PRODUCTO y
    # registrar_produccion.
    # "lamina_lisa": láminas lisas para stock, solo para una línea de lámina
    # lisa de una orden interna (ej. Ricaurte las corta y Santander saca de
    # ahí los caballetes con ConvertirLaminaLisa).
    tipo_producto: Literal["teja", "caballete", "flanche", "lamina_lisa"] = "teja"
    producto_fabricado: str = ""
    modelo: str
    medida_producto: str
    cantidad_productos: int = Field(gt=0)
    responsable: str
    observaciones: str = ""
    rollos: list[ConsumoRolloProduccion]
    # Si viene de una solicitud de producción (apartado enviado a producción);
    # cuando se informa, la cotización se toma del apartado y no se puede editar.
    apartado_item_id: int | None = None
    # Otras líneas de la MISMA cotización y el MISMO código (color + espesor)
    # que salen en esta misma producción (ej. 11 tejas de 5,10 m y 11 de
    # 4,90 m del mismo rojo calibre 0,25). Solo tejas.
    apartado_items_extra: list[int] = []
    # Con varias líneas: los metros que salieron de cada una (cantidad x
    # medida de esa línea), {apartado_item_id: metros}. Cada línea se
    # descuenta con lo suyo, nunca más de lo que le faltaba.
    metros_por_linea: dict[int, float] = {}

    # Datos del lote, para las unidades de `stock_adicional` (si las hay) —
    # ninguno es obligatorio si no se registra stock adicional. Para
    # caballetes, `metros_por_unidad` (la longitud) es SIEMPRE obligatorio:
    # sin ella no se puede calcular cuántos cortes hacen falta.
    color: str = ""
    ral: str = ""
    calibre: str = ""
    metros_por_unidad: float | None = None
    stock_adicional: list[StockAdicionalItemCrear] = []

    @model_validator(mode="after")
    def _exigir_metros_por_unidad_si_hace_falta(self) -> "ProduccionCrear":
        if self.tipo_producto == "teja" and not self.calibre.strip():
            raise ValueError("Indica el calibre — es obligatorio para identificar y consolidar correctamente el stock de TEJA.")
        if self.tipo_producto in ("caballete", "flanche") and not self.metros_por_unidad:
            raise ValueError(f"Indica la longitud del {self.tipo_producto} (metros por unidad) para calcular los cortes.")
        if any(not (item.metros_por_unidad or self.metros_por_unidad) for item in self.stock_adicional):
            raise ValueError("Indica los metros por unidad de cada línea de stock adicional.")
        return self


class ConvertirLaminaLisa(BaseModel):
    """Planta convierte láminas lisas de su stock en caballetes o flanches,
    según la línea de una orden interna: cada lámina da 3 caballetes o 5
    flanches del mismo largo."""
    apartado_item_id: int
    producto_id: int
    laminas: int = Field(gt=0)
    responsable: str = Field(min_length=1)
    observaciones: str = ""
    # De los caballetes/flanches que salieron, cuántos quedaron de segunda (y por qué).
    piezas_segunda: int = Field(default=0, ge=0)
    motivo_segunda: str = ""


class LaminaParaConvertir(BaseModel):
    id: int
    codigo: str
    descripcion: str
    empresa: str
    calidad: str
    disponibles: float


class ConversionPendienteResponse(BaseModel):
    item_id: int
    numero_orden: str
    bodega_orden: str
    descripcion: str
    codigo_interno: str | None
    medida: float | None
    convertir_en: str
    laminas_pedidas: float
    laminas_convertidas: float
    laminas_por_convertir: float
    laminas: list[LaminaParaConvertir]
    # "laminas" (lámina lisa) o "tiras" (tiras de desarrollo 40 -> caballetes)
    # y cuántas piezas salen de cada una (3 caballetes, 5 flanches, 3 tiras o 1).
    origen: str = "laminas"
    piezas_por_unidad: int = 3


class ConversionLaminaResponse(BaseModel):
    lamina_codigo: str
    laminas: int
    producto_codigo: str
    producto_descripcion: str
    piezas: int
    piezas_segunda: int = 0
    producto_segunda: str = ""


class RolloCorregido(BaseModel):
    """Los metros que de verdad salieron de un rollo de la producción."""
    rollo_id: int
    metros: float = Field(ge=0)


class CorregirMetrosProduccion(BaseModel):
    """Admin Inventario corrige los metros mal digitados de una producción."""
    rollos: list[RolloCorregido] = Field(min_length=1)
    observaciones: str = Field(default="", max_length=300)


class RolloUtilizadoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    rollo_id: int
    identificador_rollo: str
    metros_consumidos: float
    kilos_rollo: float | None = None


class StockAdicionalGeneradoResponse(BaseModel):
    """Una unidad de stock (Producto) que quedó disponible por esta
    producción — para que la confirmación en pantalla muestre exactamente
    qué código/cantidad/calidad se generó."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    codigo: str
    descripcion: str
    stock: float
    calidad: str | None = None
    motivo_segunda: str = ""
    color: str = ""
    ral: str = ""
    calibre: str = ""
    metros_por_unidad: float | None = None
    codigo_rollo_origen: str = ""
    ancho_rollo: float | None = None
    tipo_producto: str = ""
    # Tejas: su modelo.
    referencia: str | None = ""


class ProduccionResponse(ModeloConFechasUtc):
    model_config = ConfigDict(from_attributes=True)
    id: int
    codigo_unico: str
    cotizacion: str
    fecha: datetime
    usuario: str
    responsable: str
    bodega_id: int
    tipo_producto: str = "teja"
    producto_fabricado: str
    modelo: str
    medida_producto: str
    cantidad_productos: int
    codigo_clasificacion: str
    total_metros_consumidos: float
    saldo_codigo: float
    metros_excedente: float = 0
    observaciones: str
    apartado_item_id: int | None = None
    cliente_apartado: str = ""
    rollos_utilizados: list[RolloUtilizadoResponse] = []
    productos_stock: list[StockAdicionalGeneradoResponse] = []
