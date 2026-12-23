from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app.api.deps import coincide_bodega, get_db, requiere_rol, usuario_actual
from app.core.config import settings
from app.models.apartado import Apartado, ApartadoItem
from app.models.bodega import Bodega
from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.produccion import Produccion, RolloUtilizadoProduccion
from app.models.producto import Producto
from app.models.solicitud import ESTADOS_TRASLADO_EN_CURSO, EstadoSolicitud, Solicitud
from app.models.unidad_familia import TablaUnidadFamilia
from app.models.usuario import RolUsuario, Usuario
from app.schemas.inventario import (
    ConfirmarCargaProductosRequest, MovimientoCrear, MovimientoResponse, PaginaMovimientos,
    PaginaProductos, PrevisualizacionCargaProductosResponse, ProductoActualizar, ProductoCrear,
    ProductoResponse, ResultadoCargaProductosResponse, ResumenMovimientos,
    SeleccionarHojaCargaProductosRequest,
)
from app.schemas.unidad_familia import UnidadFamiliaInput, UnidadFamiliaResponse
from app.services.produccion import anotar_origen_del_stock, nota_stock_de_produccion
from app.services.saldos_movimientos import saldos_despues
from app.services.modelos_teja import descripcion_no_corresponde, modelo_en_descripcion, normalizar_modelo_teja
from app.services import carga_productos as srv_carga
from app.services import archivos_carga_productos
from app.services import clasificacion as srv_excel
from app.services import productos as srv_productos
from app.services.movimientos import aplicar_stock_editado, registrar_movimiento as aplicar_movimiento
from app.services.unidades_familia import validar_cantidad_entera_si_aplica

router = APIRouter(prefix="/inventario", tags=["Inventario"])


def _producto_de_mi_bodega(db: Session, producto_id: int, usuario: Usuario) -> Producto:
    """La bodega solo toca sus productos; Admin Inventario, los de todas."""
    producto = db.get(Producto, producto_id)
    if producto is None or (usuario.rol != RolUsuario.ADMIN_INVENTARIO and producto.bodega_id != usuario.bodega_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Producto no encontrado.")
    return producto


@router.get("/familias", response_model=list[str])
def listar_familias(db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> list[str]:
    """Las familias que ya existen (de todos los productos y las que tienen
    unidad configurada), una sola vez cada una aunque esté escrita con otras
    mayúsculas: la pantalla solo deja escoger de aquí (o crear una nueva
    confirmándolo)."""
    return srv_productos.familias_existentes(db)


@router.get("/productos", response_model=list[ProductoResponse] | PaginaProductos)
def listar_productos(
    busqueda: str = "", pagina: int = Query(1, ge=1), tamano: int = Query(30, ge=1, le=100),
    paginado: bool = False, bodega_id: int | None = None, todas_las_bodegas: bool = False,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Producto] | PaginaProductos:
    # Los rollos (materia prima) ya no aparecen aquí como filas individuales:
    # su detalle vive en /rollos ("Rollos almacenados"). Este listado es solo
    # el catálogo de `Producto`. Admin Inventario puede pedir los de una
    # bodega (para eliminar uno).
    bodega = bodega_id if usuario.rol == RolUsuario.ADMIN_INVENTARIO and bodega_id is not None else usuario.bodega_id
    # Admin Inventario: todas las bodegas (para darle entrada en una bodega a
    # un código que solo existe en otra; ver PanelEntradaProducto).
    todas = todas_las_bodegas and usuario.rol == RolUsuario.ADMIN_INVENTARIO
    consulta = db.query(Producto).filter(
        *(() if todas else (coincide_bodega(Producto.bodega_id, bodega),)), Producto.familia != "Rollos de acero")
    if busqueda:
        termino = f"%{busqueda.lower()}%"
        consulta = consulta.filter(Producto.codigo.ilike(termino) | Producto.codigo_importacion.ilike(termino) | Producto.descripcion.ilike(termino))
    consulta = consulta.order_by(Producto.id.desc())
    if not paginado:
        return consulta.all()
    total = consulta.order_by(None).count()
    productos = consulta.offset((pagina - 1) * tamano).limit(tamano).all()
    return PaginaProductos(items=productos, total=total, pagina=pagina, tamano=tamano,
                           total_paginas=max(1, (total + tamano - 1) // tamano))


@router.get("/productos/alertas", response_model=list[ProductoResponse])
def listar_productos_bajo_minimo(
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Producto]:
    """Productos de mi bodega con `stock_minimo` configurado y `stock` por
    debajo de ese umbral — para la campana de alertas de Inventario.
    Superadmin y Admin Inventario: los de todas las bodegas (Reportes)."""
    if usuario.rol in (RolUsuario.SUPERADMIN, RolUsuario.ADMIN_INVENTARIO):
        return srv_productos.productos_bajo_minimo(db, None, todas_las_bodegas=True)
    return srv_productos.productos_bajo_minimo(db, usuario.bodega_id)


@router.post("/productos", response_model=ProductoResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def crear_producto(datos: ProductoCrear, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Producto:
    """Solo Admin Inventario crea productos (códigos nuevos), en la bodega que
    elige: así nadie inventa códigos. `stock` es lo que entró al crearlo y
    queda como una ENTRADA en el historial de esa bodega; lo que llegue
    después lo registra la bodega en Movimientos."""
    bodega = db.get(Bodega, datos.bodega_id) if datos.bodega_id else None
    if bodega is None:
        raise HTTPException(status_code=400, detail="Elige la bodega donde queda el producto.")
    if not datos.empresa:
        raise HTTPException(status_code=400, detail="Elige la empresa del producto: Arquitejas o Asia Business.")
    codigo = datos.codigo.strip()
    if not codigo or not datos.descripcion.strip():
        raise HTTPException(status_code=400, detail="Código y descripción son obligatorios.")
    # El mismo código y empresa (sin importar mayúsculas) en cualquier bodega.
    mismos = (
        db.query(Producto)
        .filter(func.upper(Producto.codigo) == codigo.upper(), Producto.empresa == datos.empresa,
                Producto.familia != "Rollos de acero")
        .with_for_update()
        .all()
    )
    if any(p.bodega_id == bodega.id for p in mismos):
        raise HTTPException(status_code=409, detail=f"El producto '{codigo}' de esa empresa ya existe en {bodega.nombre}: búscalo y úsalo.")
    datos.familia = srv_productos.familia_existente(db, datos.familia)
    datos.referencia = _modelo_si_es_teja(datos.familia, datos.referencia, datos.descripcion, obligatorio=not mismos)
    if not mismos:
        _revisar_descripcion_teja(datos.familia, codigo, datos.descripcion)
    cantidad = float(datos.stock or 0)
    validar_cantidad_entera_si_aplica(db, datos.familia, cantidad)
    if mismos:
        # Ya existe en otra bodega: es el MISMO producto que ahora llega aquí,
        # así que lleva sus mismos datos (no una descripción distinta).
        producto = srv_productos.nuevo_producto_en_bodega(mismos[0], bodega_id=bodega.id, cantidad=cantidad)
        if datos.stock_minimo is not None:
            producto.stock_minimo = datos.stock_minimo
    else:
        campos = datos.model_dump(exclude={"bodega_id"})
        producto = Producto(bodega_id=bodega.id, **{**campos, "codigo": codigo, "stock": cantidad, "entrada": cantidad})
    if cantidad > 0:
        db.add(Movimiento(
            fecha=datetime.now(timezone.utc), tipo=TipoMovimiento.ENTRADA, motivo="compra_proveedor",
            producto_codigo=producto.codigo, producto_descripcion=producto.descripcion,
            bodega_origen_id=None, bodega_destino_id=bodega.id, cantidad=cantidad,
            usuario=usuario.correo, observaciones="Ingreso al crear el producto (Admin Inventario).",
        ))
    # Producto.tipo_producto es la fuente estructural de qué tipo de stock es
    # esta fila (ver Producción: "caballete"/"flanche") — un producto creado
    # aquí (a mano) NUNCA viene de Producción, así que si además configuraron
    # metros_por_unidad (m² por caja) es, por definición, un producto "por
    # conversión" (ej. Porcelanato). Derivarlo aquí, y no en el frontend a
    # partir de produccion_id + metros_por_unidad, evita que cualquier otro
    # producto (ej. Tornillos) con metros_por_unidad puesto por error quede
    # ambiguo: el campo que dice "qué es esto" queda escrito una sola vez,
    # en la fuente, no inferido cada vez que se agrupa o se muestra.
    if not mismos:  # el copiado ya trae su tipo (ej. caballete)
        producto.tipo_producto = "conversion" if (producto.metros_por_unidad or 0) > 0 else ""
    db.add(producto); db.commit(); db.refresh(producto)
    return producto


def _revisar_descripcion_teja(familia: str | None, codigo: str | None, descripcion: str | None) -> None:
    """Una TEJA no se guarda con una descripción que diga otra cosa que su código."""
    if " ".join((familia or "").upper().split()) != "TEJA":
        return
    motivo = descripcion_no_corresponde(codigo, descripcion)
    if motivo:
        raise HTTPException(status_code=400, detail=f"{motivo} Revisa la descripción.")


def _modelo_si_es_teja(familia: str | None, referencia: str | None, descripcion: str | None, *, obligatorio: bool) -> str:
    """En una TEJA la referencia es su modelo (de ahí sale su tarjeta en
    Inventario): "arqui" -> ARQUITECTONICA. Sin escribirlo, se toma de la
    descripción si lo nombra; un producto nuevo sin modelo no se crea."""
    referencia = (referencia or "").strip()
    if " ".join((familia or "").upper().split()) != "TEJA":
        return referencia
    modelo = normalizar_modelo_teja(referencia) or modelo_en_descripcion(descripcion)
    if not modelo and obligatorio:
        raise HTTPException(status_code=400, detail="Escribe el modelo de la teja (ej. ARQUITECTONICA, SUPERMIL o MASTERMIL).")
    return modelo


@router.put("/productos/{producto_id}", response_model=ProductoResponse,
            dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def actualizar_producto(producto_id: int, datos: ProductoActualizar, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Producto:
    _producto_de_mi_bodega(db, producto_id, usuario)
    # Bloqueado: el stock se decide con el valor actual (ver aplicar_stock_editado).
    producto = db.query(Producto).filter(Producto.id == producto_id).with_for_update().populate_existing().one()
    # El código y la empresa los decide Admin Inventario (quien crea los productos).
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO and (
        datos.codigo.strip() != producto.codigo
        or ("empresa" in datos.model_fields_set and datos.empresa != (producto.empresa or ""))
    ):
        raise HTTPException(status_code=403, detail="El código y la empresa de un producto solo los cambia Admin Inventario.")
    datos.familia = srv_productos.familia_existente(db, datos.familia)
    datos.referencia = _modelo_si_es_teja(datos.familia, datos.referencia, datos.descripcion, obligatorio=False)
    if datos.codigo.strip() != producto.codigo or " ".join(datos.descripcion.split()) != " ".join((producto.descripcion or "").split()):
        _revisar_descripcion_teja(datos.familia, datos.codigo, datos.descripcion)
    validar_cantidad_entera_si_aplica(db, datos.familia, datos.entrada)
    validar_cantidad_entera_si_aplica(db, datos.familia, datos.stock)
    campos_de_stock = {"stock", "entrada", "stock_anterior", "entrada_anterior", "bodega_id", "stock_segunda"}
    # La empresa solo cambia si el formulario la manda (una pantalla vieja
    # que no la conoce no la borra).
    if "empresa" not in datos.model_fields_set:
        campos_de_stock = campos_de_stock | {"empresa"}
    # El stock solo lo cambia Admin Inventario: el jefe de bodega edita los
    # datos del producto, pero no le sube ni le baja unidades (2026-11-27).
    if usuario.rol != RolUsuario.ADMIN_INVENTARIO:
        base_stock = datos.stock_anterior if datos.stock_anterior is not None else float(producto.stock or 0)
        base_entrada = datos.entrada_anterior if datos.entrada_anterior is not None else float(producto.entrada or 0)
        if abs(float(datos.stock) - float(base_stock)) > 0.005 or abs(float(datos.entrada) - float(base_entrada)) > 0.005:
            raise HTTPException(status_code=403, detail="El stock de un producto solo lo cambia Admin Inventario.")
    for campo, valor in datos.model_dump(exclude=campos_de_stock).items(): setattr(producto, campo, valor)
    if usuario.rol == RolUsuario.ADMIN_INVENTARIO:
        aplicar_stock_editado(
            db, producto, stock=datos.stock, stock_anterior=datos.stock_anterior,
            entrada=datos.entrada, entrada_anterior=datos.entrada_anterior, usuario=usuario,
        )
        # Las de segunda son parte del stock (solo Admin Inventario las cambia).
        if "stock_segunda" in datos.model_fields_set:
            if datos.stock_segunda > float(producto.stock or 0) + 0.005:
                raise HTTPException(status_code=400, detail=f"Las de segunda ({datos.stock_segunda:g}) no pueden ser más que el stock ({float(producto.stock or 0):g}).")
            validar_cantidad_entera_si_aplica(db, datos.familia, datos.stock_segunda)
            producto.stock_segunda = datos.stock_segunda
    # Mismo criterio que en crear_producto: si esta edición quita el m² por
    # caja, el producto deja de ser "por conversión"; si lo agrega, lo pasa
    # a ser. No toca tipo_producto si el producto viene de Producción
    # (nunca se edita por esta ruta con metros_por_unidad relevante para
    # caballetes/flanches, que ya traen su propio tipo_producto correcto).
    if producto.produccion_id is None and (producto.tipo_producto or "") in ("", "conversion"):
        producto.tipo_producto = "conversion" if (producto.metros_por_unidad or 0) > 0 else ""
    db.commit(); db.refresh(producto)
    return producto


@router.delete("/productos/{producto_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def eliminar_producto(producto_id: int, db: Session = Depends(get_db)) -> None:
    """Solo Admin Inventario elimina productos (de cualquier bodega), y solo
    si está en 0 y ninguna cotización lo usa: no se pierde stock ni se rompe
    una cotización."""
    producto = db.query(Producto).filter(Producto.id == producto_id).with_for_update().first()
    if producto is None or producto.familia == "Rollos de acero":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Producto no encontrado.")
    if abs(float(producto.stock or 0)) > 0.0001:
        raise HTTPException(status_code=400, detail=f"{producto.codigo} tiene {float(producto.stock):g} en stock: para eliminarlo primero debe quedar en 0.")
    usado = (
        db.query(Apartado.numero_cotizacion)
        .join(ApartadoItem, ApartadoItem.apartado_id == Apartado.id)
        .filter(ApartadoItem.producto_id == producto.id)
        .first()
    )
    if usado:
        raise HTTPException(status_code=400, detail=f"{producto.codigo} está en la cotización {usado[0]}: no se puede eliminar.")
    # Un traslado de este producto (pedido, aceptado o en camino) necesita la
    # fila de origen para recibirlo: borrarla lo dejaba atascado para siempre.
    traslado = (
        db.query(Solicitud.id)
        .filter(Solicitud.rollo_id.is_(None), Solicitud.producto_codigo == producto.codigo,
                Solicitud.empresa == (producto.empresa or ""),
                Solicitud.estado.in_((EstadoSolicitud.PENDIENTE, *ESTADOS_TRASLADO_EN_CURSO)),
                (Solicitud.bodega_propietaria_id == producto.bodega_id) | (Solicitud.bodega_solicitante_id == producto.bodega_id))
        .first()
    )
    if traslado:
        raise HTTPException(status_code=400, detail=f"{producto.codigo} tiene el traslado #{traslado[0]} sin terminar: no se puede eliminar hasta que lo reciban o lo rechacen.")
    db.delete(producto); db.commit()


@router.post("/productos/carga/previsualizar", response_model=PrevisualizacionCargaProductosResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
async def previsualizar_carga_productos(
    archivo: UploadFile, usuario: Usuario = Depends(usuario_actual),
) -> PrevisualizacionCargaProductosResponse:
    """Paso 1: lee el Excel de productos, detecta encabezados y sugiere un mapeo."""
    nombre_archivo = archivo.filename or ""
    if not nombre_archivo.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=415, detail="Solo se aceptan archivos Excel (.xlsx o .xls).")

    contenido = await archivo.read(settings.MAX_ARCHIVO_RECEPCION_BYTES + 1)
    if len(contenido) > settings.MAX_ARCHIVO_RECEPCION_BYTES:
        limite_mb = settings.MAX_ARCHIVO_RECEPCION_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"El archivo supera el límite de {limite_mb} MB.")
    if not contenido:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")
    try:
        hojas = srv_excel.leer_hojas_excel(contenido)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="No se pudo leer el archivo Excel.") from exc

    hoja_principal = srv_excel.elegir_hoja_principal(hojas)
    try:
        df = hojas[hoja_principal]
        encabezados = [str(c) for c in df.columns]
        mapeo_sugerido = srv_carga.auto_detectar_mapeo(encabezados)

        archivos_carga_productos.guardar(usuario.id, {
            "nombre_archivo": archivo.filename,
            "hoja_principal": hoja_principal,
            "hojas": hojas,
        })

        return PrevisualizacionCargaProductosResponse(
            nombre_archivo=archivo.filename or "archivo.xlsx",
            hoja_actual=hoja_principal,
            hojas_disponibles=list(hojas.keys()),
            encabezados=encabezados,
            mapeo_sugerido=mapeo_sugerido,
            filas_totales=len(df),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail=f"No se pudo generar la vista previa de la hoja '{hoja_principal}'. "
            "Puede que esa hoja no tenga una fila de encabezados válida -- elige otra hoja del selector e intenta de nuevo.",
        ) from exc


@router.post("/productos/carga/hoja", response_model=PrevisualizacionCargaProductosResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def cambiar_hoja_carga_productos(
    datos: SeleccionarHojaCargaProductosRequest, usuario: Usuario = Depends(usuario_actual),
) -> PrevisualizacionCargaProductosResponse:
    """Cambia qué hoja del Excel ya subido se usa, sin tener que volver a subirlo."""
    en_proceso = archivos_carga_productos.obtener(usuario.id)
    if not en_proceso:
        raise HTTPException(status_code=400, detail="Primero sube un archivo con /inventario/productos/carga/previsualizar.")
    if datos.hoja not in en_proceso["hojas"]:
        raise HTTPException(status_code=400, detail=f"La hoja '{datos.hoja}' no existe en el archivo.")

    en_proceso["hoja_principal"] = datos.hoja
    archivos_carga_productos.guardar(usuario.id, en_proceso)

    try:
        df = en_proceso["hojas"][datos.hoja]
        encabezados = [str(c) for c in df.columns]
        return PrevisualizacionCargaProductosResponse(
            nombre_archivo=en_proceso["nombre_archivo"] or "archivo.xlsx",
            hoja_actual=datos.hoja,
            hojas_disponibles=list(en_proceso["hojas"].keys()),
            encabezados=encabezados,
            mapeo_sugerido=srv_carga.auto_detectar_mapeo(encabezados),
            filas_totales=len(df),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail=f"No se pudo generar la vista previa de la hoja '{datos.hoja}'. "
            "Puede que esa hoja no tenga una fila de encabezados válida -- elige otra hoja del selector e intenta de nuevo.",
        ) from exc


@router.post("/productos/carga/confirmar", response_model=ResultadoCargaProductosResponse,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMIN_INVENTARIO))])
def confirmar_carga_productos(
    datos: ConfirmarCargaProductosRequest, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> ResultadoCargaProductosResponse:
    """Paso 2: aplica el mapeo confirmado y hace upsert por (bodega_id, código)."""
    en_proceso = archivos_carga_productos.obtener(usuario.id)
    if not en_proceso:
        raise HTTPException(status_code=400, detail="Primero sube un archivo con /inventario/productos/carga/previsualizar.")

    faltantes = srv_carga.campos_requeridos_faltantes(datos.mapeo)
    if faltantes:
        raise HTTPException(status_code=400, detail=f"Faltan columnas obligatorias: {', '.join(faltantes)}")

    df = en_proceso["hojas"][en_proceso["hoja_principal"]]
    # Una bodega solo actualiza sus productos: los códigos nuevos los crea Admin Inventario.
    resultado = srv_carga.procesar_filas(df, datos.mapeo, db, usuario.bodega_id,
                                         puede_crear=usuario.rol == RolUsuario.ADMIN_INVENTARIO)
    db.commit()
    archivos_carga_productos.eliminar(usuario.id)

    return ResultadoCargaProductosResponse(
        filas_totales=resultado.filas_totales, creados=resultado.creados, actualizados=resultado.actualizados,
        omitidas=len(resultado.omitidas),
        detalle_omitidas=[{"fila": o.fila, "codigo": o.codigo, "motivo": o.motivo} for o in resultado.omitidas],
    )


@router.post("/movimientos", response_model=MovimientoResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def registrar_movimiento(datos: MovimientoCrear, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual)) -> Movimiento:
    movimiento = aplicar_movimiento(db, datos, usuario)
    db.commit(); db.refresh(movimiento)
    return movimiento


@router.get("/historial", response_model=list[MovimientoResponse] | PaginaMovimientos)
def historial(
    codigo_producto: str = "", codigo_rollo: str = "", cotizacion: str = "", empresa_externa: str = "", tipo: TipoMovimiento | None = None, fecha_desde: datetime | None = None,
    fecha_hasta: datetime | None = None, pagina: int = Query(1, ge=1), tamano: int = Query(30, ge=1, le=100),
    paginado: bool = False,
    # Varias cotizaciones EXACTAS a la vez (?cotizaciones=a&cotizaciones=b):
    # el historial agrupa por cotización y antes pedía una por una.
    cotizaciones: list[str] = Query(default=[]),
    # El historial va en dos partes: "traslados" (entre bodegas y envíos de
    # Admin Inventario) y "movimientos" (todo lo demás: producción, entradas,
    # salidas...). Vacío = todo junto.
    grupo: str = "",
    # Solo Superadmin y Admin Inventario (ven todas las bodegas): los de una sola bodega.
    bodega_id: int | None = None,
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[Movimiento] | PaginaMovimientos:
    # Una bodega solo ve los movimientos en que fue origen o destino.
    # Superadmin y Admin Inventario reciben los reportes de TODAS las bodegas
    # (o de una, con bodega_id); el vendedor no tiene historial.
    if usuario.rol in (RolUsuario.SUPERADMIN, RolUsuario.ADMIN_INVENTARIO):
        consulta = db.query(Movimiento)
        if bodega_id is not None:
            consulta = consulta.filter((Movimiento.bodega_origen_id == bodega_id) | (Movimiento.bodega_destino_id == bodega_id))
    elif usuario.bodega_id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu usuario no tiene acceso al historial de movimientos.")
    else:
        consulta = db.query(Movimiento).filter(
            (Movimiento.bodega_origen_id == usuario.bodega_id) | (Movimiento.bodega_destino_id == usuario.bodega_id)
        )
    # Ponerle código a un producto no es una entrada: las unidades ya entraron
    # con la producción (queda guardado, pero no se muestra aquí).
    consulta = consulta.filter(Movimiento.motivo != "codigo_asignado")
    if codigo_producto: consulta = consulta.filter(Movimiento.producto_codigo.ilike(f"%{codigo_producto}%"))
    # Las entradas de stock de una producción también se encuentran por el rollo
    # que gastó y por la cotización que se estaba fabricando.
    prefijo, sufijo = nota_stock_de_produccion("|").split("|")
    es_stock_de = lambda producciones: (Movimiento.motivo == "produccion_excedente") & Movimiento.observaciones.in_(producciones)
    nota_de_produccion = select(literal(prefijo) + Produccion.codigo_unico + literal(sufijo))
    if codigo_rollo:
        consulta = consulta.filter(
            Movimiento.identificador_rollo.ilike(f"%{codigo_rollo}%")
            | ((Movimiento.identificador_rollo == "") & es_stock_de(
                nota_de_produccion.join(RolloUtilizadoProduccion, RolloUtilizadoProduccion.produccion_id == Produccion.id)
                .where(RolloUtilizadoProduccion.identificador_rollo.ilike(f"%{codigo_rollo}%")))))
    if cotizacion:
        consulta = consulta.filter(
            Movimiento.cotizacion.ilike(f"%{cotizacion}%")
            | es_stock_de(nota_de_produccion.where(Produccion.cotizacion.ilike(f"%{cotizacion}%"))))
    if cotizaciones: consulta = consulta.filter(Movimiento.cotizacion.in_(cotizaciones))
    if empresa_externa: consulta = consulta.filter(Movimiento.empresa_externa.ilike(f"%{empresa_externa}%"))
    if tipo: consulta = consulta.filter(Movimiento.tipo == tipo)
    de_traslado = (TipoMovimiento.TRANSFERENCIA, TipoMovimiento.TRASLADO)
    if grupo == "traslados": consulta = consulta.filter(Movimiento.tipo.in_(de_traslado))
    elif grupo == "movimientos": consulta = consulta.filter(Movimiento.tipo.notin_(de_traslado))
    if fecha_desde: consulta = consulta.filter(Movimiento.fecha >= fecha_desde)
    if fecha_hasta: consulta = consulta.filter(Movimiento.fecha <= fecha_hasta)
    consulta = consulta.order_by(Movimiento.fecha.desc())
    bodega_vista = bodega_id if usuario.rol in (RolUsuario.SUPERADMIN, RolUsuario.ADMIN_INVENTARIO) else usuario.bodega_id

    def con_saldo(movimientos: list[Movimiento]) -> list[Movimiento]:
        saldos = saldos_despues(db, movimientos, bodega_vista)
        anotar_origen_del_stock(db, movimientos)
        for m in movimientos:
            m.saldo = saldos.get(m.id, {})
        return movimientos

    if not paginado: return con_saldo(consulta.all())
    total = consulta.count()
    # Totales sobre todo el filtro (una sola consulta agrupada por tipo).
    por_tipo = {
        tipo: (cuantos, float(suma or 0))
        for tipo, cuantos, suma in consulta.order_by(None)
        .with_entities(Movimiento.tipo, func.count(Movimiento.id), func.sum(Movimiento.cantidad))
        .group_by(Movimiento.tipo).all()
    }
    resumen = ResumenMovimientos(
        entradas=por_tipo.get(TipoMovimiento.ENTRADA, (0, 0))[0],
        salidas=por_tipo.get(TipoMovimiento.SALIDA, (0, 0))[0],
        traslados=por_tipo.get(TipoMovimiento.TRASLADO, (0, 0))[0],
        transferencias=por_tipo.get(TipoMovimiento.TRANSFERENCIA, (0, 0))[0],
        cantidad_entrada=round(por_tipo.get(TipoMovimiento.ENTRADA, (0, 0))[1], 2),
        cantidad_salida=round(por_tipo.get(TipoMovimiento.SALIDA, (0, 0))[1], 2),
    )
    return PaginaMovimientos(items=con_saldo(consulta.offset((pagina - 1) * tamano).limit(tamano).all()), total=total,
                             pagina=pagina, tamano=tamano, total_paginas=max(1, (total + tamano - 1) // tamano),
                             resumen=resumen)


@router.get("/unidades-familia", response_model=list[UnidadFamiliaResponse])
def listar_unidades_familia(
    db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> list[TablaUnidadFamilia]:
    """Unidad de medida configurada por familia de producto (global, no por
    bodega) — para mostrar "unidades", "metros", "kg", etc. junto al stock."""
    return db.query(TablaUnidadFamilia).order_by(TablaUnidadFamilia.familia).all()


@router.post("/unidades-familia", response_model=UnidadFamiliaResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(requiere_rol(RolUsuario.ADMINISTRATIVO, RolUsuario.ADMIN_INVENTARIO))])
def guardar_unidad_familia(
    datos: UnidadFamiliaInput, db: Session = Depends(get_db), usuario: Usuario = Depends(usuario_actual),
) -> TablaUnidadFamilia:
    fila = db.query(TablaUnidadFamilia).filter(TablaUnidadFamilia.familia == datos.familia).first()
    if fila:
        fila.unidad = datos.unidad
        fila.permite_decimales = datos.permite_decimales
    else:
        fila = TablaUnidadFamilia(familia=datos.familia, unidad=datos.unidad, permite_decimales=datos.permite_decimales)
        db.add(fila)
    db.commit()
    db.refresh(fila)
    return fila
