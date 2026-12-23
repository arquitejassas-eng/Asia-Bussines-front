from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.services.empresas import sigla_empresa_desde_nombre

from app.schemas.fechas import ModeloConFechasUtc

from app.models.movimiento import TipoMovimiento


class ProductoBase(BaseModel):
    codigo_importacion: str = ""
    codigo: str
    # "AR", "ABG" o "" (sin empresa).
    empresa: str = ""
    referencia: str = ""
    descripcion: str
    familia: str = ""
    calibre: str = ""
    entrada: float = 0
    stock: float = 0
    # Sin configurar (None) = no genera alerta de stock bajo para este producto.
    stock_minimo: float | None = None
    # Cuántas de las unidades del stock son de segunda (mismo código).
    stock_segunda: float = 0
    # Cuántas unidades "de medida" contiene una unidad de stock — para
    # Caballetes/Flanches es la longitud (m); para productos vendidos por
    # caja con área fija (ej. Porcelanato) son los m² por caja. Mismo campo
    # reutilizado en los dos casos, nunca obligatorio: sin configurar, el
    # producto se sigue vendiendo por la cantidad de stock tal cual (como
    # cualquier producto normal).
    metros_por_unidad: float | None = None


class ProductoCrear(ProductoBase):
    # Sin negativos al crear o editar. (No se pone en ProductoBase porque la
    # respuesta también hereda de ahí y hay stock histórico en negativo.)
    entrada: float = Field(default=0, ge=0)
    stock: float = Field(default=0, ge=0)
    stock_segunda: float = Field(default=0, ge=0)
    # Solo al crear (Admin Inventario): bodega donde queda el producto.
    bodega_id: int | None = None

    @field_validator("empresa")
    @classmethod
    def _empresa_conocida(cls, valor: str) -> str:
        sigla = sigla_empresa_desde_nombre(valor) if (valor or "").strip() else ""
        if (valor or "").strip() and not sigla:
            raise ValueError("Empresa no válida: usa Arquitejas (AR) o Asia Business (ABG).")
        return sigla


class ProductoActualizar(ProductoCrear):
    # Valores de stock/entrada que el formulario vio al abrirse: permiten no
    # pisar una venta o carga hecha mientras se editaba (ver
    # services/movimientos.py::aplicar_stock_editado).
    stock_anterior: float | None = None
    entrada_anterior: float | None = None
    # Un producto que ya está en negativo (vendido sin existencia) se tiene que
    # poder editar (nombre, código...) sin tocar su stock: el formulario manda
    # el mismo valor. Que no QUEDE en un negativo nuevo lo revisa aplicar_stock_editado.
    stock: float = 0
    entrada: float = 0


class ProductoResponse(ProductoBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    bodega_id: int | None
    rollo_id: int | None = None
    identificador_rollo: str = ""
    peso_neto: float | None = None
    # Solo para filas de rollo (inventario de otra bodega): "cerrado" /
    # "abierto" y los kilos que le quedan según sus metros.
    estado_rollo: str = ""
    peso_actual_kg: float | None = None
    # Solo al buscar productos para una cotización: cuánto se puede prometer
    # de ese producto en toda la empresa (ver apartados.disponible_empresa_producto).
    disponible_empresa: float | None = None
    # Solo poblados para el stock adicional que genera Producción (ver
    # Producto.color/ral/calidad/... en app/models/producto.py) — vacíos/None
    # para cualquier producto que no venga de ese flujo.
    color: str = ""
    ral: str = ""
    calidad: str | None = None
    motivo_segunda: str = ""
    produccion_id: int | None = None
    fecha_produccion: datetime | None = None
    codigo_rollo_origen: str = ""
    ancho_rollo: float | None = None
    tipo_producto: str = ""


class MovimientoResponse(ModeloConFechasUtc):
    model_config = ConfigDict(from_attributes=True)
    id: int
    fecha: datetime
    tipo: TipoMovimiento
    motivo: str
    producto_codigo: str
    producto_descripcion: str
    rollo_id: int | None = None
    identificador_rollo: str = ""
    bodega_origen_id: int | None
    bodega_destino_id: int | None
    cantidad: float
    usuario: str
    observaciones: str
    cotizacion: str = ""
    empresa_externa: str = ""
    # Kardex: lo que quedó del código en cada bodega del movimiento justo
    # después de él (ver services/saldos_movimientos.py).
    saldo: dict[int, float] = {}
    # Stock que dejó una producción: los rollos que usó (si no guardó el suyo)
    # y la cotización que se estaba fabricando.
    rollos_produccion: str = ""
    cotizacion_produccion: str = ""
    de_segunda: bool = False


class PaginaProductos(BaseModel):
    items: list[ProductoResponse]
    total: int
    pagina: int
    tamano: int
    total_paginas: int


class ResumenMovimientos(BaseModel):
    """Totales de TODOS los movimientos que cumplen el filtro, no solo de la
    página visible (antes Reportes sumaba los 30 de la página)."""
    entradas: int = 0
    salidas: int = 0
    traslados: int = 0
    transferencias: int = 0
    cantidad_entrada: float = 0
    cantidad_salida: float = 0


class PaginaMovimientos(BaseModel):
    items: list[MovimientoResponse]
    total: int
    pagina: int
    tamano: int
    total_paginas: int
    resumen: ResumenMovimientos = ResumenMovimientos()


class FiltrosHistorial(BaseModel):
    codigo_producto: str | None = None
    fecha_desde: datetime | None = None
    fecha_hasta: datetime | None = None

class PrevisualizacionCargaProductosResponse(BaseModel):
    nombre_archivo: str
    hoja_actual: str
    hojas_disponibles: list[str]
    encabezados: list[str]
    mapeo_sugerido: dict[str, str]
    filas_totales: int


class SeleccionarHojaCargaProductosRequest(BaseModel):
    hoja: str


class ConfirmarCargaProductosRequest(BaseModel):
    mapeo: dict[str, str]


class FilaCargaOmitida(BaseModel):
    fila: int
    codigo: str
    motivo: str


class ResultadoCargaProductosResponse(BaseModel):
    filas_totales: int
    creados: int
    actualizados: int
    omitidas: int
    detalle_omitidas: list[FilaCargaOmitida]


class MovimientoCrear(BaseModel):
    tipo: TipoMovimiento
    motivo: str = ""
    # En una entrada manual se puede crear el producto sin registrarlo antes.
    producto_id: int | None = None
    codigo_importacion: str = ""
    codigo: str = ""
    descripcion: str = ""
    familia: str = ""
    calibre: str = ""
    bodega_destino_id: int | None = None
    cantidad: float
    observaciones: str = ""
    # Solo para una entrada que crea el producto: de qué empresa es.
    empresa: str = ""
    # Entrada o salida de unidades de segunda del producto.
    de_segunda: bool = False
