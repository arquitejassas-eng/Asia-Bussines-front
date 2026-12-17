"""Reglas transaccionales para registrar producción y consumo de rollos."""

import math
import re
from datetime import datetime, timedelta, timezone
from secrets import token_hex
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models.apartado import Apartado, ApartadoItem, EstadoApartado, ModalidadApartado
from app.models.movimiento import Movimiento, TipoMovimiento
from app.models.produccion import Produccion, RolloUtilizadoProduccion
from app.models.producto import Producto
from app.models.rollo import Rollo
from app.models.usuario import Usuario
from app.schemas.produccion import ConvertirLaminaLisa, ProduccionCrear, StockAdicionalItemCrear
from app.services.piezas_en_metros import en_metros, familia_en_metros, metros_de_piezas
from app.services.apartados import (
    bloquear_rollos_codigo, cerrar_orden_interna_si_terminó, disponibles_productos_bodega,
    exigir_rollo_de_la_empresa_de_linea, exigir_rollo_libre, validar_reserva_rollos,
)
from app.services.modelos_teja import modelo_en_descripcion, normalizar_modelo_teja
from app.services.prestamos import LAMINA, registrar_prestamo
from app.services.productos import calidad_efectiva, nuevo_producto_en_bodega
from app.services.seccionados import (
    DESARROLLO_40, FACTOR_COLONIAL, LAMINA_LISA, PIEZAS_POR_CONVERSION, SECCIONES_POR_TIPO_PRODUCTO, es_caballete_60, secciones_de,
)

# Regla física de los productos "seccionados": el ancho del rollo se divide
# siempre en N partes iguales según el tipo (3 para caballetes, 5 para
# flanches), así que cada corte a lo largo del rollo produce SIEMPRE esas N
# unidades — sin importar cuántas se necesiten. Por eso una necesidad que no
# es múltiplo de N igual exige el corte completo, y el resto (nunca se
# pierde) se declara como stock adicional. Un solo lugar define cuántas
# secciones tiene cada tipo — agregar un producto nuevo de esta misma
# familia física es sumar una entrada aquí, no repetir los `if` de abajo.
# Familia fija por tipo para que el stock se agrupe junto en Inventario, sin
# mezclarse entre sí ni con tejas — el rollo de origen se conserva aparte en
# `Producto.codigo_rollo_origen`.
FAMILIA_POR_TIPO_PRODUCTO = {"caballete": "CABALLETES", "flanche": "FLANCHES"}
NOMBRE_POR_TIPO_PRODUCTO = {"caballete": "caballete", "flanche": "flanche", "lamina_lisa": "lámina lisa"}
# Lámina lisa cortada para stock (después se convierte en caballetes/flanches).
FAMILIA_LAMINA_LISA = "LAMINA LISA"
# Lámina lisa cortada en 3 tiras de desarrollo 40 (sin doblar).
FAMILIA_DESARROLLO_40 = "LAMINA LISA DESARROLLO 40"


def _apartado_item_para_produccion(db: Session, apartado_item_id: int, usuario: Usuario) -> ApartadoItem:
    item = (
        db.query(ApartadoItem)
        .join(ApartadoItem.apartado)
        .filter(ApartadoItem.id == apartado_item_id)
        .with_for_update()
        .first()
    )
    if item is None or item.apartado.bodega_id != usuario.bodega_id:
        raise HTTPException(status_code=404, detail="Solicitud de producción no encontrada.")
    if item.apartado.estado not in (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION):
        raise HTTPException(status_code=400, detail="Ese apartado no está disponible para registrar producción.")
    # Le falta material y solo hay de una importación controlada: decide Admin Inventario.
    from app.services.importaciones_controladas import exigir_sin_alerta_pendiente
    exigir_sin_alerta_pendiente(db, item.apartado)
    # Si esta cotización también tiene ítems de stock, no se deja avanzar la
    # producción del rollo hasta que alguien confirme (PATCH
    # /apartados/{id}/confirmar-separacion-stock) que ya se separó -- esta es
    # la validación real (el frontend solo pregunta antes para evitar el
    # rechazo, pero el servidor la exige sin importar qué haga el cliente).
    if not item.apartado.stock_separado_confirmado and any(
        i.modalidad == ModalidadApartado.POR_STOCK for i in item.apartado.items
    ):
        raise HTTPException(
            status_code=400,
            detail="Debe confirmarse que el stock de esta cotización ya fue separado "
            "antes de registrar la producción (PATCH /apartados/{}/confirmar-separacion-stock).".format(item.apartado_id),
        )
    return item


def _calibre_identidad(calibre: str | None) -> str:
    """Mismo criterio que `calibreIdentidad()` en el frontend
    (src/Utils/teja.ts): el calibre real es el valor entre paréntesis, si lo
    tiene (formato "NN - (0,NN)" de una parte del catálogo importado por
    Excel — NN es un número de gauge, no el calibre real). Si no trae
    paréntesis, se usa el texto tal cual. Nunca escribe nada en la BD — solo
    se usa para COMPARAR identidad al buscar un producto existente."""
    texto = (calibre or "").strip()
    coincidencia = re.search(r"\(([^)]+)\)", texto)
    return coincidencia.group(1).strip() if coincidencia else texto


def _longitud_desde_codigo(codigo: str) -> float | None:
    """Mismo criterio que `longitudDesdeCodigo()` en el frontend
    (src/Utils/teja.ts): el texto después del ÚLTIMO "-" del código, si es
    un número válido (admite coma o punto decimal). Devuelve None si el
    código no trae un sufijo de longitud reconocible."""
    texto = (codigo or "").strip()
    indice = texto.rfind("-")
    if indice == -1:
        return None
    sufijo = texto[indice + 1:].strip()
    if not re.fullmatch(r"\d+([.,]\d+)?", sufijo):
        return None
    return float(sufijo.replace(",", "."))


def _longitud_efectiva(metros_por_unidad: float | None, codigo: str) -> float | None:
    """Mismo criterio que ya usa el frontend para Longitud/agrupación de
    TEJA: si el producto no trae `metros_por_unidad` explícito — el catálogo
    cargado por Excel nunca lo trae — se deriva del código (ver
    `_longitud_desde_codigo`). El stock que genera Producción siempre trae
    `metros_por_unidad` explícito (el schema lo exige cuando hay stock
    adicional), así que este respaldo solo entra en juego al comparar contra
    productos del catálogo."""
    if metros_por_unidad is not None:
        return metros_por_unidad
    return _longitud_desde_codigo(codigo)


def _misma_longitud(a, b) -> bool:
    """La longitud guardada llega como Decimal (columna Numeric) y la del
    formulario como float: Decimal('2.35') == 2.35 da False en Python, así
    que cada producción de 2,35 m creaba una fila de TEJA nueva en vez de
    sumar a la existente. Se comparan como números con tolerancia."""
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 0.005


def _numero(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


MOTIVO_CORRECCION_PRODUCCION = "correccion_produccion"


def corregir_metros_produccion(db: Session, produccion_id: int, rollos: dict[int, float], observaciones: str,
                               usuario: Usuario) -> Produccion:
    """Se digitaron más metros de los que salieron (ej. 140 m en vez de 40):
    la diferencia vuelve a cada rollo como "Corrección de producción" (no es
    sobrante ni merma: no cuenta en Merma) y la producción queda con los
    metros reales. Solo se pueden quitar metros que no quedaron cargados a
    la cotización ni al stock adicional (los de más, el "excedente"): la
    cotización nunca se carga más de lo que pide, así que un número de más
    siempre cae ahí. Caballetes/flanches y lámina lisa no aplican (su corte
    exige metros exactos), ni las órdenes internas (todo va al stock)."""
    from app.services.merma_rollo import _bloquear

    produccion = db.query(Produccion).filter(Produccion.id == produccion_id).with_for_update().populate_existing().first()
    if produccion is None:
        raise HTTPException(status_code=404, detail="Producción no encontrada.")
    if produccion.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO or produccion.tipo_producto == LAMINA_LISA:
        raise HTTPException(status_code=400, detail="Los caballetes, flanches y lámina lisa se registran con metros exactos: esta producción no se corrige así.")
    if produccion.apartado_item is not None and produccion.apartado_item.apartado.orden_interna:
        raise HTTPException(status_code=400, detail="Las producciones de una orden interna no se corrigen así: todo lo producido entró al stock.")
    usados = {ru.rollo_id: ru for ru in produccion.rollos_utilizados}
    cambios: list[tuple[RolloUtilizadoProduccion, float]] = []
    for rollo_id, metros in rollos.items():
        usado = usados.get(rollo_id)
        if usado is None:
            raise HTTPException(status_code=400, detail="Ese rollo no se usó en esta producción.")
        metros = round(metros, 2)
        if metros > usado.metros_consumidos + 0.005:
            raise HTTPException(status_code=400, detail=f"Del rollo {usado.identificador_rollo} se registraron {usado.metros_consumidos:g} m: solo se puede bajar.")
        diferencia = round(usado.metros_consumidos - metros, 2)
        if diferencia > 0.005:
            cambios.append((usado, diferencia))
    if not cambios:
        raise HTTPException(status_code=400, detail="Escribe los metros reales: deben ser menos de los registrados.")

    # Lo que quedó como stock adicional de esta producción también salió del rollo.
    stock_metros = 0.0
    for mov in db.query(Movimiento).filter(Movimiento.motivo == "produccion_excedente",
                                          Movimiento.observaciones == nota_stock_de_produccion(produccion.codigo_unico)):
        producto = (db.query(Producto).filter(Producto.codigo == mov.producto_codigo, Producto.bodega_id == mov.bodega_destino_id)
                    .first())
        # Caballetes/flanches: su stock ya está en metros.
        stock_metros += (float(mov.cantidad) * (1.0 if en_metros(producto) else float(producto.metros_por_unidad or 0))
                         if producto else 0.0)
    libres = round(max(0.0, (produccion.metros_excedente or 0) - stock_metros), 2)
    quitar = round(sum(diferencia for _, diferencia in cambios), 2)
    if quitar > libres + 0.01:
        raise HTTPException(
            status_code=400,
            detail=f"Solo se pueden quitar {libres:g} m de esta producción: el resto quedó cargado a la cotización "
            f"{produccion.cotizacion} o al stock adicional que se declaró.",
        )

    ahora = datetime.now(timezone.utc)
    extra = f" {observaciones.strip()}" if observaciones.strip() else ""
    for usado, diferencia in cambios:
        rollo = _bloquear(db, usado.rollo_id, usuario)
        antes = usado.metros_consumidos
        rollo.metros_disponibles = round(rollo.metros_disponibles + diferencia, 2)
        rollo.metros_consumidos = round(max(0.0, (rollo.metros_consumidos or 0) - diferencia), 2)
        rollo.recalcular_estado()
        usado.metros_consumidos = round(antes - diferencia, 2)
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo=MOTIVO_CORRECCION_PRODUCCION, producto_codigo=rollo.codigo_interno,
            producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})",
            rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, bodega_origen_id=None,
            bodega_destino_id=rollo.bodega_id, cantidad=diferencia, usuario=usuario.correo, cotizacion=produccion.cotizacion,
            observaciones=(f"Corrección de la producción {produccion.codigo_unico}: se registraron {antes:g} m de este rollo, "
                           f"eran {usado.metros_consumidos:g} m.{extra}")[:500],
        ))
    produccion.total_metros_consumidos = round(produccion.total_metros_consumidos - quitar, 2)
    produccion.metros_excedente = round((produccion.metros_excedente or 0) - quitar, 2)
    nota = f"Corregida el {ahora:%d/%m/%Y} por {usuario.correo}: {quitar:g} m de menos.{extra}"
    produccion.observaciones = f"{produccion.observaciones}\n{nota}".strip() if produccion.observaciones else nota
    db.flush()
    return produccion


def nota_stock_de_produccion(codigo_unico: str) -> str:
    """Observación del movimiento de entrada del stock que sobra de una
    producción: con ella el historial de cada rollo usado encuentra ese stock
    (ver stock_de_producciones_del_rollo)."""
    return f"Stock adicional generado por la producción {codigo_unico}."


# Producción libre (sin cotización): el número lo inventa registrar_produccion.
_COTIZACION_INVENTADA = re.compile(r"P[0-9A-F]{8}")


def anotar_origen_del_stock(db: Session, movimientos: list[Movimiento]) -> None:
    """Para mostrar en los historiales (no se guarda): a cada entrada de stock
    de una producción le pone `cotizacion_produccion` (qué cotización se estaba
    fabricando) y, si no guardó su rollo, `rollos_produccion` (los que gastó)."""
    entradas = [m for m in movimientos if m.motivo == "produccion_excedente"]
    prefijo, sufijo = nota_stock_de_produccion("|").split("|")
    codigos = {m.observaciones[len(prefijo):-len(sufijo)] for m in entradas
               if (m.observaciones or "").startswith(prefijo) and m.observaciones.endswith(sufijo)}
    cotizaciones: dict[str, str] = {}
    rollos: dict[str, list[str]] = {}
    if codigos:
        for codigo, cotizacion, rollo in (
            db.query(Produccion.codigo_unico, Produccion.cotizacion, RolloUtilizadoProduccion.identificador_rollo)
            .outerjoin(RolloUtilizadoProduccion, RolloUtilizadoProduccion.produccion_id == Produccion.id)
            .filter(Produccion.codigo_unico.in_(codigos)).order_by(RolloUtilizadoProduccion.id)
        ):
            nota = nota_stock_de_produccion(codigo)
            cotizaciones[nota] = "" if _COTIZACION_INVENTADA.fullmatch(cotizacion or "") else cotizacion or ""
            lista = rollos.setdefault(nota, [])
            if rollo and rollo not in lista:
                lista.append(rollo)
    for m in entradas:
        m.cotizacion_produccion = cotizaciones.get(m.observaciones, "")
        m.rollos_produccion = "" if m.identificador_rollo else ", ".join(rollos.get(m.observaciones, []))


def stock_de_producciones_del_rollo(db: Session, rollo_id: int) -> list[Movimiento]:
    """Las entradas de stock que dejaron las producciones donde se usó este
    rollo. Solo lectura: no guarda nada nuevo, sirve también para las
    producciones viejas."""
    codigos = [
        codigo for (codigo,) in db.query(Produccion.codigo_unico)
        .join(RolloUtilizadoProduccion, RolloUtilizadoProduccion.produccion_id == Produccion.id)
        .filter(RolloUtilizadoProduccion.rollo_id == rollo_id)
        .distinct()
    ]
    if not codigos:
        return []
    return (
        db.query(Movimiento)
        .filter(Movimiento.motivo == "produccion_excedente", Movimiento.rollo_id.is_(None),
                Movimiento.observaciones.in_([nota_stock_de_produccion(c) for c in codigos]))
        .all()
    )


def metros_de_linea_stock(datos: ProduccionCrear, item: StockAdicionalItemCrear) -> float | None:
    """Medida de una línea de stock adicional: la suya (tejas) o la de la producción."""
    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
        return datos.metros_por_unidad
    return item.metros_por_unidad or datos.metros_por_unidad


COLOR_POR_LETRA_ROLLO = {"A": "AZUL", "R": "ROJO", "B": "BLANCO", "V": "VERDE", "T": "TERRACOTA"}


def _ral_y_color_del_rollo(codigo_rollo: str) -> tuple[str, str]:
    """RAL y color que trae el código del rollo (ej. LR30020,27 → 3002, ROJO)."""
    m = re.search(r"([A-Z])(\d{4})0[,.]\d{2}", (codigo_rollo or "").upper())
    if not m:
        return "", ""
    return m.group(2), COLOR_POR_LETRA_ROLLO.get(m.group(1), "")


def _descripcion_stock(datos: ProduccionCrear, codigo_rollo_origen: str, metros: float | None = None) -> str:
    """Nombre provisional del stock que deja una producción, armado con sus
    datos (ej. "TEJA ARQUI 4,65 m CAL 0,33 BLANCO (RAL 9002)"). Sin el código
    del rollo: el RAL y el color salen de él si la producción no los dijo.
    Admin Inventario le pone después el código y la descripción reales."""
    ral_rollo, color_rollo = _ral_y_color_del_rollo(codigo_rollo_origen)
    partes = [NOMBRE_POR_TIPO_PRODUCTO.get(datos.tipo_producto, "teja").upper()]
    if datos.tipo_producto == "teja" and datos.modelo.strip():
        partes.append(datos.modelo.strip().upper())
    metros = metros if metros is not None else datos.metros_por_unidad
    if metros:
        partes.append(f"{_numero(metros)} m")
    if datos.calibre.strip():
        partes.append(f"CAL {datos.calibre.strip()}")
    color = datos.color.strip().upper() or color_rollo
    if color:
        partes.append(color)
    ral = datos.ral.strip() or ral_rollo
    if ral:
        partes.append(f"(RAL {ral})")
    return " ".join(partes)


def _de_mas_para_el_cliente(datos: ProduccionCrear) -> str:
    """"2 tejas COLONIAL de 3,4 m; 1 lámina lisa de 3 m (segunda: rayada)"."""
    partes = []
    for item in datos.stock_adicional:
        cantidad, medida, calidad = item.cantidad, metros_de_linea_stock(datos, item), item.calidad
        tipo = LAMINA_LISA if item.lamina_lisa else item.lamina_lisa_para or datos.tipo_producto
        if item.lamina_lisa:
            medida = item.metros_por_unidad
        elif item.lamina_lisa_para:
            cantidad, medida, calidad = item.piezas, item.metros_pieza, item.calidad_piezas
        uno = cantidad == 1
        nombre = {LAMINA_LISA: "lámina lisa" if uno else "láminas lisas"}.get(tipo, tipo if uno else f"{tipo}s")
        modelo = (item.modelo or datos.modelo).strip() if tipo == "teja" else ""
        texto = " ".join(x for x in (f"{cantidad:g}", nombre, modelo) if x) + (f" de {_numero(medida)} m" if medida else "")
        if calidad == "segunda":
            texto += f" (segunda{f': {item.motivo_segunda.strip()}' if item.motivo_segunda.strip() else ''})"
        partes.append(texto)
    return "; ".join(partes)


# Más tejas de stock que estas, de un mismo rollo en una cotización: Planta
# tiene que escribir por qué (src/Utils/produccion.ts tiene el mismo número).
MAX_TEJAS_STOCK_SIN_OBSERVACION = 10


def _exigir_observacion_por_stock(db: Session, datos: ProduccionCrear, apartado: Apartado, rollos: dict[int, Rollo | None]) -> None:
    """Cuenta las tejas de stock (no las láminas lisas) que salen de cada rollo
    para esta cotización, con las de sus producciones anteriores. No aplica a
    órdenes internas (son para stock) ni a maquila (lo de más es del cliente)."""
    if datos.tipo_producto != "teja" or datos.observaciones.strip() or apartado.orden_interna or apartado.maquila:
        return
    por_rollo: dict[int | None, float] = {}
    for indice, item in enumerate(datos.stock_adicional):
        if not item.lamina_lisa and not item.lamina_lisa_para:
            rollo = rollos.get(indice)
            clave = rollo.id if rollo else None
            por_rollo[clave] = por_rollo.get(clave, 0) + item.cantidad
    if not por_rollo:
        return
    codigos = [c for (c,) in db.query(Produccion.codigo_unico).join(ApartadoItem, ApartadoItem.id == Produccion.apartado_item_id)
               .filter(ApartadoItem.apartado_id == apartado.id, Produccion.tipo_producto == "teja")]
    ids = [r for r in por_rollo if r is not None]
    if codigos and ids:
        for rollo_id, antes in (
            db.query(Movimiento.rollo_id, func.sum(Movimiento.cantidad))
            .filter(Movimiento.motivo == "produccion_excedente", Movimiento.rollo_id.in_(ids),
                    Movimiento.observaciones.in_([nota_stock_de_produccion(c) for c in codigos]),
                    Movimiento.producto_descripcion.ilike("%TEJA%"))
            .group_by(Movimiento.rollo_id)
        ):
            por_rollo[rollo_id] += float(antes or 0)
    nombres = {r.id: r.identificador_rollo for r in rollos.values() if r}
    for rollo_id, tejas in por_rollo.items():
        if tejas > MAX_TEJAS_STOCK_SIN_OBSERVACION:
            del_rollo = f"del rollo {nombres[rollo_id]} " if rollo_id in nombres else ""
            raise HTTPException(
                status_code=400,
                detail=f"En la cotización {apartado.numero_cotizacion} {del_rollo}salen {tejas:g} tejas de stock (más de "
                f"{MAX_TEJAS_STOCK_SIN_OBSERVACION}): escribe en Observaciones por qué.",
            )


def _buscar_producto_existente(
    db: Session,
    usuario: Usuario,
    datos: ProduccionCrear,
    item_stock: StockAdicionalItemCrear,
    familia_stock: str,
    codigo_rollo_origen_stock: str,
    ancho_rollo_stock: float | None,
    metros: float | None = None,
    empresa: str = "",
    desarrollo_60: bool | None = None,
) -> Producto | None:
    """Busca un `Producto` que ya tenga exactamente la misma identidad que
    generaría esta línea de stock adicional, para sumarle el stock en vez de
    crear una fila nueva. La identidad es distinta por familia — nunca se
    usan los 7 campos de TEJA para Caballetes/Flanches ni viceversa:

      TEJA: Familia + Modelo + Color + Rollo origen + Calibre real + Longitud + Calidad.
      CABALLETES/FLANCHES: Familia + Rollo origen + Ancho rollo + Longitud + Calidad
      (Modelo/Color no aportan nada aparte para estos dos: el código de
      clasificación del rollo —Rollo origen— ya los codifica).

    Las comparaciones de texto usan `func.coalesce(columna, "")` para que
    NULL/""/espacios nunca produzcan un falso "no existe". El calibre
    almacenado NUNCA se modifica aquí — se compara su "calibre real" (lo que
    hay entre paréntesis, si lo tiene) sin tocar la fila.
    `with_for_update()` bloquea los candidatos para que dos producciones
    simultáneas con la misma identidad no puedan crear cada una su propio
    Producto."""
    if familia_stock == "TEJA":
        # `metros_por_unidad` NO se filtra en SQL: el catálogo importado por
        # Excel casi nunca lo trae (queda NULL, la longitud vive codificada
        # en el propio `codigo`), así que comparar la columna cruda dejaría
        # sin encontrar productos reales que sí tienen esa longitud, solo
        # que expresada de otra forma. Se compara la longitud EFECTIVA en
        # Python, igual que calibre y calidad.
        candidatos = (
            db.query(Producto)
            .filter(
                Producto.bodega_id == usuario.bodega_id,
                Producto.familia == "TEJA",
                func.coalesce(Producto.empresa, "") == empresa,
                func.coalesce(Producto.color, "") == datos.color.strip(),
                func.coalesce(Producto.codigo_rollo_origen, "") == codigo_rollo_origen_stock.strip(),
            )
            .with_for_update()
            .all()
        )
        calibre_nuevo = _calibre_identidad(datos.calibre)
        modelo_nuevo = normalizar_modelo_teja(datos.modelo)
        for candidato in candidatos:
            if (
                normalizar_modelo_teja(candidato.referencia) == modelo_nuevo
                and _calibre_identidad(candidato.calibre) == calibre_nuevo
                and calidad_efectiva(candidato.calidad, candidato.codigo) == item_stock.calidad
                and _misma_longitud(_longitud_efectiva(candidato.metros_por_unidad, candidato.codigo), metros)
            ):
                return candidato
        return None

    return (
        db.query(Producto)
        .filter(
            Producto.bodega_id == usuario.bodega_id,
            Producto.familia == familia_stock,
            func.coalesce(Producto.empresa, "") == empresa,
            func.coalesce(Producto.codigo_rollo_origen, "") == codigo_rollo_origen_stock.strip(),
            Producto.ancho_rollo == ancho_rollo_stock,
            Producto.metros_por_unidad == metros,
            Producto.calidad == item_stock.calidad,
            *([] if desarrollo_60 is None else [
                Producto.descripcion.ilike("%DESARROLLO 60%") if desarrollo_60
                else ~func.coalesce(Producto.descripcion, "").ilike("%DESARROLLO 60%")]),
        )
        .with_for_update()
        .first()
    )


def registrar_produccion(db: Session, datos: ProduccionCrear, usuario: Usuario) -> Produccion:
    if not datos.rollos: raise HTTPException(status_code=400, detail="Selecciona al menos un rollo y sus metros a consumir.")
    # Planta no produce para stock por su cuenta: siempre es para una
    # cotización o para una orden de producción interna de Admin Inventario.
    if not datos.apartado_item_id:
        raise HTTPException(status_code=400, detail="Para producir para stock necesitas una orden de producción interna de Admin Inventario.")
    # Caballete de desarrollo 60: salen 2 por corte (lo dice la descripción de la línea).
    linea_cotizacion = db.get(ApartadoItem, datos.apartado_item_id)
    descripcion_linea = linea_cotizacion.descripcion if linea_cotizacion is not None else ""
    caballete_60 = es_caballete_60(datos.tipo_producto, descripcion_linea)
    # Láminas lisas que salieron junto con tejas o caballetes/flanches (no en una producción de lámina lisa).
    if datos.tipo_producto == LAMINA_LISA:
        datos.stock_adicional = [i.model_copy(update={"lamina_lisa": False}) if i.lamina_lisa else i for i in datos.stock_adicional]
    metros_lisas = round(sum(i.cantidad * (i.metros_por_unidad or 0) for i in datos.stock_adicional if i.lamina_lisa), 2)
    if datos.tipo_producto == LAMINA_LISA:
        datos.stock_adicional = [item.model_copy(update={"lamina_lisa_para": ""}) for item in datos.stock_adicional]
    if datos.tipo_producto == "teja":
        # "arqui" -> ARQUITECTONICA, "super" -> SUPERMIL... (ver modelos_teja).
        datos.modelo = normalizar_modelo_teja(datos.modelo)
    ahora = datetime.now(timezone.utc)
    ids = [item.rollo_id for item in datos.rollos]
    if len(set(ids)) != len(ids): raise HTTPException(status_code=400, detail="No puedes usar el mismo rollo más de una vez.")
    # Primero se leen sin bloquear solo para saber el código; después se
    # bloquea el código COMPLETO en orden por id (ver
    # apartados.bloquear_rollos_codigo): bloquear en el orden del formulario
    # permitía que dos producciones con [A, B] y [B, A] se trabaran.
    previos = {r.id: r for r in db.query(Rollo).filter(Rollo.id.in_(ids), Rollo.bodega_id == usuario.bodega_id).all()}
    for rollo_id in ids:
        if rollo_id not in previos: raise HTTPException(status_code=404, detail=f"Rollo {rollo_id} no encontrado.")
    codigo = previos[ids[0]].codigo_interno
    if any(r.codigo_interno != codigo for r in previos.values()): raise HTTPException(status_code=400, detail="Todos los rollos deben pertenecer al mismo código de clasificación.")
    rollos_codigo = bloquear_rollos_codigo(db, bodega_id=usuario.bodega_id, codigo_interno=codigo)
    por_id = {r.id: r for r in rollos_codigo}
    if any(rollo_id not in por_id for rollo_id in ids):
        raise HTTPException(status_code=409, detail="Uno de los rollos acaba de cambiar. Recarga e intenta de nuevo.")
    bloqueados: list[Rollo] = [por_id[rollo_id] for rollo_id in ids]
    for item, rollo in zip(datos.rollos, bloqueados, strict=True):
        if rollo.estado == "agotado" or item.metros > rollo.metros_disponibles:
            raise HTTPException(status_code=400, detail=f"El rollo {rollo.identificador_rollo} no tiene metros suficientes.")
        # Material de un cliente: solo para su cotización (abajo se exige que
        # la línea sea del mismo código "MAQ<id>-", o sea de esa cotización).
        exigir_rollo_libre(db, rollo, maquila_de=rollo.maquila_apartado_id)
    # Importación con costo diferente: sus rollos solo se venden completos.
    from app.services.importaciones_controladas import claves_activas, exigir_rollo_no_controlado
    claves = claves_activas(db)
    for rollo in bloqueados:
        exigir_rollo_no_controlado(db, rollo, claves)

    # Stock adicional: de qué rollo salió cada línea. Con un solo rollo es
    # ese; con varios lo escoge Planta. Solo se revisa que de ese rollo sí se
    # hayan sacado los metros de ese stock (los rollos bajan solo lo que se
    # escribió para cada uno).
    metros_de_rollo = {item.rollo_id: item.metros for item in datos.rollos}
    rollo_de_linea: dict[int, Rollo | None] = {}
    stock_por_rollo: dict[int, float] = {}
    for indice, item_stock in enumerate(datos.stock_adicional):
        rollo_id = item_stock.rollo_id or (ids[0] if len(ids) == 1 else None)
        if rollo_id is not None and rollo_id not in metros_de_rollo:
            raise HTTPException(status_code=400, detail="El rollo de donde salió el stock tiene que ser uno de los que usaste en esta producción.")
        rollo_de_linea[indice] = por_id.get(rollo_id) if rollo_id is not None else None
        if rollo_id is not None:
            # Caballete/flanche: cada corte de esa longitud da N unidades.
            metros_unidad = (item_stock.metros_por_unidad or 0) if item_stock.lamina_lisa else (
                (metros_de_linea_stock(datos, item_stock) or 0) / (secciones_de(datos.tipo_producto, descripcion_linea) or 1))
            stock_por_rollo[rollo_id] = stock_por_rollo.get(rollo_id, 0) + item_stock.cantidad * metros_unidad
    for rollo_id, metros_stock in stock_por_rollo.items():
        if round(metros_stock, 2) > round(metros_de_rollo[rollo_id], 2) + 0.01:
            raise HTTPException(
                status_code=400,
                detail=f"Dijiste que del rollo {por_id[rollo_id].identificador_rollo} salieron {round(metros_stock, 2):g} m de stock, "
                f"pero de ese rollo solo sacaste {metros_de_rollo[rollo_id]:g} m. Revisa de qué rollo salió cada línea.",
            )

    apartado_item = _apartado_item_para_produccion(db, datos.apartado_item_id, usuario) if datos.apartado_item_id else None
    if apartado_item is not None:
        # Hallazgo #12 de la auditoría: la producción de un apartado debe
        # salir de rollos DEL CÓDIGO que ese apartado reservó. Antes se
        # aceptaba cualquier código: se descontaba un rollo de otro color y
        # se daba por atendida la reserva del apartado, que quedaba liberada
        # para otros. Un ítem de stock no tiene metros (esa reserva se
        # descuenta al marcar la producción terminada) y terminaba en 500.
        if apartado_item.rollo_id:
            raise HTTPException(status_code=400, detail="Esa línea es un rollo completo: no se produce, se le da salida desde Apartados.")
        if apartado_item.modalidad != ModalidadApartado.POR_ROLLO:
            raise HTTPException(
                status_code=400,
                detail="Ese ítem del apartado es de producto de stock, no de rollo: no se registra con rollos "
                "(su stock se descuenta al marcar la producción como terminada).",
            )
        if apartado_item.codigo_interno != codigo:
            raise HTTPException(
                status_code=400,
                detail=f"Este apartado es de {apartado_item.codigo_interno} y elegiste rollos de {codigo}. "
                f"Selecciona rollos del código {apartado_item.codigo_interno}.",
            )
        # Una línea de caballete/flanche se produce como lo que es. Al revés
        # sí se deja: las líneas viejas de teja a veces eran caballetes.
        tipo_linea = apartado_item.tipo_producto or ""
        if (tipo_linea == LAMINA_LISA) != (datos.tipo_producto == LAMINA_LISA):
            raise HTTPException(
                status_code=400,
                detail="Esa línea es de lámina lisa: regístrala como lámina lisa." if tipo_linea == LAMINA_LISA
                else "La lámina lisa solo se registra para una línea de lámina lisa de una orden interna.",
            )
        if tipo_linea in SECCIONES_POR_TIPO_PRODUCTO and datos.tipo_producto != tipo_linea:
            raise HTTPException(
                status_code=400,
                detail=f"Esa línea de la cotización es de {NOMBRE_POR_TIPO_PRODUCTO[tipo_linea]} y la estás registrando "
                f"como {NOMBRE_POR_TIPO_PRODUCTO.get(datos.tipo_producto, 'teja')}. Vuelve a elegir la línea en "
                "\"Iniciar producción\" para que el formulario quede con el tipo correcto.",
            )

    if apartado_item is not None:
        _exigir_observacion_por_stock(db, datos, apartado_item.apartado, rollo_de_linea)

    # Varias líneas de la misma cotización y el mismo código (color +
    # espesor) en una sola producción: solo cambia la medida de las tejas.
    items_produccion: list[ApartadoItem] = [apartado_item] if apartado_item is not None else []
    orden_interna = apartado_item is not None and apartado_item.apartado.orden_interna
    if orden_interna:
        # Todo lo de la línea entra al stock: una línea a la vez.
        datos.apartado_items_extra, datos.metros_por_linea = [], {}
    if datos.apartado_items_extra:
        if apartado_item is None:
            raise HTTPException(status_code=400, detail="Elige primero la línea principal de la cotización.")
        if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
            raise HTTPException(status_code=400, detail="Solo se pueden producir varias líneas juntas en tejas.")
        for extra_id in dict.fromkeys(datos.apartado_items_extra):
            if extra_id == apartado_item.id:
                continue
            extra = _apartado_item_para_produccion(db, extra_id, usuario)
            if extra.apartado_id != apartado_item.apartado_id:
                raise HTTPException(status_code=400, detail="Solo se producen juntas líneas de la misma cotización.")
            if extra.modalidad != ModalidadApartado.POR_ROLLO or extra.rollo_id:
                raise HTTPException(status_code=400, detail=f"La línea \"{extra.descripcion}\" no se produce en Planta.")
            if extra.codigo_interno != codigo:
                raise HTTPException(
                    status_code=400,
                    detail=f"La línea \"{extra.descripcion}\" es de {extra.codigo_interno} (otro color o espesor): "
                    f"no se puede producir junto con {codigo}.",
                )
            if modelo_en_descripcion(extra.descripcion) != modelo_en_descripcion(apartado_item.descripcion):
                raise HTTPException(
                    status_code=400,
                    detail=f"La línea \"{extra.descripcion}\" es de otro modelo: solo se producen juntas tejas del mismo modelo.",
                )
            items_produccion.append(extra)
    for it in items_produccion:
        for rollo in bloqueados:
            exigir_rollo_de_la_empresa_de_linea(it, rollo)

    # Cuánto se consume del rollo: para tejas es libre (lo que el usuario
    # seleccionó); para productos seccionados (caballete/flanche) es un
    # número EXACTO, no una elección — cada corte produce siempre las
    # mismas N unidades sin importar cuántas se necesiten, así que una
    # necesidad que no es múltiplo de N igual exige el corte completo (ver
    # SECCIONES_POR_TIPO_PRODUCTO arriba).
    sobrante_seccionado = 0
    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO and any(i.lamina_lisa_para for i in datos.stock_adicional):
        raise HTTPException(status_code=400, detail="La lámina lisa solo se declara en una producción de tejas.")
    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
        secciones = secciones_de(datos.tipo_producto, descripcion_linea)
        nombre = NOMBRE_POR_TIPO_PRODUCTO[datos.tipo_producto]
        longitud = datos.metros_por_unidad  # ya validado como obligatorio en el schema
        cortes = math.ceil(datos.cantidad_productos / secciones)
        producido_fisico = cortes * secciones
        metros_necesarios = round(cortes * longitud, 2)
        total = round(sum(item.metros for item in datos.rollos), 2)
        if abs(total - (metros_necesarios + metros_lisas)) > 0.01:
            lisas = f" + {metros_lisas:g} m de láminas lisas = {metros_necesarios + metros_lisas:g} m" if metros_lisas else ""
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Para fabricar {datos.cantidad_productos} {nombre}(s) de {longitud} m se necesitan "
                    f"exactamente {cortes} corte(s) de rollo = {metros_necesarios} m{lisas} (cada corte de {longitud} m "
                    f"de largo produce {secciones} {nombre}s). Ajusta los metros seleccionados de los "
                    f"rollos para que sumen exactamente {round(metros_necesarios + metros_lisas, 2):g} m."
                ),
            )
        sobrante_seccionado = producido_fisico - datos.cantidad_productos
    else:
        total = round(sum(item.metros for item in datos.rollos), 2)

    # El apartado nunca se carga más allá de lo que le faltaba: si se
    # consumió más de lo pendiente, el resto queda como "excedente" (no se
    # rechaza la producción ni se bloquea nada por esto). Esto es lo único
    # que garantiza que el reservado (metros_requeridos - metros_consumidos,
    # ver apartados.py::metros_reservados_codigo) nunca quede negativo.
    #
    # Para tejas la reserva se mide en metros y coincide con lo físicamente
    # consumido (cantidad × medida = metros): "aplicado" es sencillamente
    # min(consumido, pendiente).
    #
    # Para productos seccionados NO puede ser así: por la regla de N
    # unidades por corte, lo que se consume físicamente (cortes × longitud)
    # casi siempre es MENOS que lo que el apartado reservó (cantidad ×
    # longitud, la misma fórmula genérica de apartados.py). Si se aplicara
    # el metraje físico, el apartado quedaría con pendiente aunque ya se le
    # hayan entregado todas las unidades que pedía. Por eso aquí "aplicado"
    # se calcula en UNIDADES (cuántas de las fabricadas cubren lo que el
    # apartado seguía necesitando) y se convierte a metros con la MISMA
    # longitud, para que el pendiente del apartado baje exactamente lo que
    # corresponde a esas unidades — sin importar cuánto rollo se usó de
    # verdad para cortarlas.
    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
        unidades_excedentes_apartado = 0
        if apartado_item is not None:
            # Metros que vale cada unidad en la línea: si la línea ya es de
            # caballete/flanche, apartó cortes × medida (5 de 3 m = 6 m, o
            # sea 1,2 m por unidad); una línea vieja de teja apartó cantidad ×
            # medida (la longitud). Así, entregar las 5 unidades cierra la
            # línea en los dos casos.
            if apartado_item.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO and apartado_item.cantidad:
                por_unidad = apartado_item.metros_requeridos / apartado_item.cantidad
            else:
                por_unidad = datos.metros_por_unidad
            pendiente_metros = max(0.0, round(apartado_item.metros_requeridos - apartado_item.metros_consumidos, 2))
            pendiente_unidades = round(pendiente_metros / por_unidad) if por_unidad else 0
            unidades_hacia_apartado = min(datos.cantidad_productos, max(0, pendiente_unidades))
            aplicado_al_apartado = min(round(unidades_hacia_apartado * por_unidad, 2), pendiente_metros)
            unidades_excedentes_apartado = datos.cantidad_productos - unidades_hacia_apartado
            unidades_para_la_orden = unidades_hacia_apartado
        else:
            aplicado_al_apartado = 0.0
        # No hay "excedente de metros" para productos seccionados — lo
        # físico (total) casi siempre es menor que lo acreditado al
        # apartado (aplicado), porque un corte rinde N unidades por el
        # precio de 1. El concepto de sobrante aquí es en UNIDADES
        # (sobrante_seccionado), no metros.
        metros_excedente = max(0.0, round(total - aplicado_al_apartado, 2))
    else:
        # Misma regla para tejas — la reserva del apartado siempre se mide
        # en metros, y ahí sí coincide 1:1 con el consumo físico.
        if apartado_item is not None:
            # Cuánto le toca a cada línea: lo que le faltaba o, si la pantalla
            # dice lo que se produjo para ella (cantidad x medida), solo eso
            # (sin pasarse de lo que le faltaba). El resto de los metros queda
            # para el stock adicional (ej. el stock salió de otro rollo).
            topes_por_linea = []
            for it in items_produccion:
                falta = max(0.0, round(it.metros_requeridos - it.metros_consumidos, 2))
                if it.id in datos.metros_por_linea:
                    falta = min(falta, max(0.0, round(float(datos.metros_por_linea.get(it.id, 0)), 2)))
                topes_por_linea.append((it, falta))
            pendiente = round(sum(tope for _, tope in topes_por_linea), 2)
            aplicado_al_apartado = min(total, pendiente)
            metros_excedente = round(total - aplicado_al_apartado, 2)
        else:
            aplicado_al_apartado = 0.0
            metros_excedente = total

    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
        # El sobrante de un producto seccionado tiene dos orígenes posibles,
        # y ninguno es una elección del usuario ni algo que se pierda: (a) el
        # redondeo del corte (cada corte produce N unidades exactas, así que
        # una necesidad que no es múltiplo de N deja sobrante), y (b) si se
        # fabricaron más unidades de las que el apartado todavía necesitaba
        # (sección 11: eso NO se bloquea, simplemente el resto también entra
        # como stock). Todo lo que no va a la necesidad tiene que quedar
        # declarado, ni más ni menos — a diferencia de tejas, aquí no basta
        # con que "alcance el material": tiene que coincidir EXACTO.
        sobrante_seccionado += unidades_excedentes_apartado
        stock_declarado = sum(item.cantidad for item in datos.stock_adicional if not item.lamina_lisa)
        if stock_declarado != sobrante_seccionado:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Este corte produce físicamente {cortes * secciones} {nombre}s "
                    f"({cortes} corte(s) × {secciones}); {cortes * secciones - sobrante_seccionado} "
                    f"van para la cotización y {sobrante_seccionado} deben quedar declarados como stock adicional "
                    f"(ahora declaraste {stock_declarado}). Ningún {nombre} cortado se pierde: ajusta las líneas "
                    "de stock adicional para que sumen exactamente ese sobrante."
                ),
            )
    elif datos.stock_adicional:
        # El stock adicional de tejas SÍ tiene que estar respaldado por
        # material real: si se declaran unidades adicionales, los metros que
        # sobraron del apartado (o, en producción libre, todo lo consumido)
        # deben alcanzar para cubrirlas — si no, esas unidades habrían
        # salido de la nada sin descontar el rollo. Esto no es la misma
        # regla que bloquea la producción por superar el apartado (esa no
        # aplica); es una validación distinta, sobre que el material sí se
        # haya descontado de verdad. A diferencia de caballetes, aquí "al
        # menos" alcanza — la cantidad de stock sigue siendo elección libre.
        metros_necesarios = round(sum(
            item.cantidad * metros_de_linea_stock(datos, item)
            # Teja COLONIAL: gasta 6 % más de lámina que su medida.
            * (FACTOR_COLONIAL if not item.lamina_lisa_para and not item.lamina_lisa
               and normalizar_modelo_teja(item.modelo or datos.modelo) == "COLONIAL" else 1)
            for item in datos.stock_adicional), 2)
        if metros_excedente + 0.01 < metros_necesarios:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"El stock adicional que declaraste necesita {metros_necesarios} m, pero el material "
                    f"que seleccionaste de los rollos solo deja {metros_excedente} m disponibles después "
                    "de cubrir el apartado. Aumenta los metros que seleccionas del rollo o reduce las "
                    "unidades adicionales — el material de esas unidades también debe salir del rollo."
                ),
            )

    # Lo que se aplica al apartado sale de SU PROPIA reserva; solo el resto
    # (producción libre, o lo que exceda al apartado) tiene que caber en el
    # material libre del código -- nunca en lo que otros apartados reservaron.
    empresas_rollos = {r.empresa or "" for r in bloqueados}
    validar_reserva_rollos(
        db, bodega_id=usuario.bodega_id, codigo_interno=codigo, metros_salen=total,
        metros_reserva_propia=aplicado_al_apartado, rollos_codigo=rollos_codigo,
        apartado_item_id=apartado_item.id if apartado_item else None,
        otros_item_ids=[it.id for it in items_produccion[1:]],
        # La empresa de los rollos que salen (si son de una sola): la cuenta
        # de libre es de esa empresa (ver validar_reserva_rollos).
        empresa=next(iter(empresas_rollos)) if len(empresas_rollos) == 1 else "",
    )

    sello = ahora.strftime("%Y%m%d%H%M%S"); codigo_unico = f"PROD-{sello}-{token_hex(3).upper()}"
    cotizacion = apartado_item.apartado.numero_cotizacion if apartado_item else f"P{token_hex(4).upper()}"

    # Los textos se recortan al largo de su columna (producto 150, modelo y
    # medida 80): Postgres rechaza un texto más largo y la producción no se
    # guardaba (ej. varias líneas juntas con sus descripciones completas).
    produccion = Produccion(codigo_unico=codigo_unico, cotizacion=cotizacion, fecha=ahora, usuario=usuario.correo, responsable=datos.responsable[:150], bodega_id=usuario.bodega_id, tipo_producto=datos.tipo_producto, apartado_item_id=apartado_item.id if apartado_item else None, producto_fabricado=datos.producto_fabricado[:150], modelo=datos.modelo[:80], medida_producto=datos.medida_producto[:80], cantidad_productos=datos.cantidad_productos, codigo_clasificacion=codigo, total_metros_consumidos=total, saldo_codigo=0, metros_excedente=metros_excedente, observaciones=datos.observaciones)
    db.add(produccion); db.flush(); saldo = 0.0
    for item, rollo in zip(datos.rollos, bloqueados, strict=True):
        rollo.metros_disponibles = round(rollo.metros_disponibles - item.metros, 2); rollo.metros_consumidos = round(rollo.metros_consumidos + item.metros, 2); rollo.recalcular_estado(); saldo += rollo.metros_disponibles
        db.add(RolloUtilizadoProduccion(produccion_id=produccion.id, rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, metros_consumidos=item.metros))
        db.add(Movimiento(fecha=ahora, tipo=TipoMovimiento.SALIDA, motivo="produccion", producto_codigo=rollo.codigo_interno, producto_descripcion=f"{rollo.descripcion} (rollo {rollo.identificador_rollo})", rollo_id=rollo.id, identificador_rollo=rollo.identificador_rollo, bodega_origen_id=usuario.bodega_id, bodega_destino_id=None, cantidad=item.metros, usuario=usuario.correo, observaciones=f"Producción {codigo_unico}.", cotizacion=cotizacion))
    produccion.saldo_codigo = round(saldo, 2)

    if apartado_item is not None:
        # Lo que va para la cotización sale de los rollos en el orden en que
        # Planta los escogió; lo de un rollo de la otra empresa es un préstamo.
        # (Una orden interna no tiene cliente: lo producido es stock de la
        # empresa de cada rollo, nadie le presta a nadie.)
        por_prestar = 0.0 if orden_interna else aplicado_al_apartado
        for item, rollo in zip(datos.rollos, bloqueados, strict=True):
            parte = round(min(item.metros, por_prestar), 2)
            por_prestar = round(por_prestar - parte, 2)
            registrar_prestamo(db, apartado=apartado_item.apartado, empresa_material=rollo.empresa, tipo=LAMINA,
                               codigo=rollo.codigo_interno, descripcion=rollo.descripcion or apartado_item.descripcion,
                               cantidad=parte, usuario=usuario, origen="produccion",
                               referencia_rollo=rollo.identificador_rollo, fecha=ahora)

        # Lo aplicado se reparte entre las líneas, cada una hasta su tope
        # (ver topes_por_linea); caballete/flanche es siempre una sola línea.
        if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
            topes_por_linea = [(apartado_item, aplicado_al_apartado)]
        por_repartir = aplicado_al_apartado
        for it, tope in topes_por_linea:
            parte = min(por_repartir, tope)
            it.metros_consumidos = round(it.metros_consumidos + parte, 2)
            por_repartir = round(por_repartir - parte, 2)
        if apartado_item.apartado.estado == EstadoApartado.ENVIADO_A_PRODUCCION:
            apartado_item.apartado.estado = EstadoApartado.EN_PRODUCCION

    # Stock adicional: unidades que quedaron disponibles más allá del
    # apartado (o, en producción libre, unidades que se quieren dejar en
    # inventario ya clasificadas). Antes de crear una fila nueva, se busca
    # si ya existe un `Producto` con exactamente la misma identidad (ver
    # `_buscar_producto_existente`) — si existe, se le suma el stock; si no,
    # se crea uno nuevo, igual que antes. Cada fila nueva reutiliza el mismo
    # modelo de inventario por unidades que ya usan Movimientos/
    # Transferencias/Envíos, así queda vendible/transferible de inmediato
    # con las reglas existentes, sin nada paralelo.
    #
    # Tejas: familia FIJA "TEJA" (antes era el código de clasificación del
    # rollo de origen — ese código ahora se conserva aparte, en
    # `codigo_rollo_origen`, como trazabilidad, no como identidad).
    # Productos seccionados: familia FIJA por tipo ("CABALLETES"/"FLANCHES",
    # nunca mezclados entre sí ni con tejas), con el rollo de origen
    # guardado igual en `codigo_rollo_origen`. `tipo_producto` queda también
    # en el `Producto` (no solo en la `Produccion`) porque es la fuente
    # estructural confiable para saber qué divisor de ancho aplica — no
    # depender de comparar el texto de `familia`.
    if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
        familia_stock = FAMILIA_POR_TIPO_PRODUCTO[datos.tipo_producto]
        codigo_rollo_origen_stock = codigo
        tipo_producto_stock = datos.tipo_producto
        # Puramente informativo (ver Rollo.ancho_material) — el ancho del
        # rollo de origen (normalmente 122 m, distinto solo si alguien lo
        # corrigió en Rollos), para que el stock quede clasificado con esa
        # trazabilidad. No participa en el cálculo de metros ni de cortes.
        ancho_rollo_stock = bloqueados[0].ancho_material
    elif datos.tipo_producto == LAMINA_LISA:
        familia_stock = FAMILIA_LAMINA_LISA
        codigo_rollo_origen_stock = codigo
        tipo_producto_stock = LAMINA_LISA
        ancho_rollo_stock = bloqueados[0].ancho_material
    else:
        familia_stock = "TEJA"
        codigo_rollo_origen_stock = codigo
        tipo_producto_stock = ""
        ancho_rollo_stock = None

    if orden_interna:
        # Lo producido para la orden también entra al stock (además del
        # sobrante que Planta haya declarado).
        if datos.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO:
            unidades, medida = unidades_para_la_orden, None
        else:
            unidades, medida = datos.cantidad_productos, apartado_item.medida
        if unidades > 0:
            rollo_de_linea[len(datos.stock_adicional)] = bloqueados[0] if len(bloqueados) == 1 else None
            datos.stock_adicional = [*datos.stock_adicional, StockAdicionalItemCrear(
                calidad="primera", cantidad=unidades, metros_por_unidad=medida,
                rollo_id=bloqueados[0].id if len(bloqueados) == 1 else None,
            )]

    if apartado_item is not None and apartado_item.apartado.maquila and datos.stock_adicional:
        # Material del cliente (maquila): lo que salió de más es de él. Se le
        # entrega con lo suyo y queda anotado; nunca entra a nuestro inventario.
        nota = f"De más para el cliente (no entra al inventario): {_de_mas_para_el_cliente(datos)}."
        produccion.observaciones = f"{produccion.observaciones}\n{nota}".strip()
        apartado = apartado_item.apartado
        apartado.observaciones = f"{apartado.observaciones or ''}\n{nota[:-1]}, {codigo_unico} el {ahora - timedelta(hours=5):%Y-%m-%d}.".strip()
        datos.stock_adicional = []

    for indice, item_stock in enumerate(datos.stock_adicional, start=1):
        # El stock es de la empresa del rollo de donde salió ("Salió del rollo",
        # o el primero si no se dijo).
        empresa_linea = ((rollo_de_linea.get(indice - 1) or bloqueados[0]).empresa or "")
        datos_linea, familia_linea, tipo_linea, ancho_linea = datos, familia_stock, tipo_producto_stock, ancho_rollo_stock
        if item_stock.lamina_lisa:
            # Láminas lisas que salieron con los caballetes/flanches: quedan como lámina lisa.
            tipo_linea, familia_linea = LAMINA_LISA, FAMILIA_LAMINA_LISA
            ancho_linea = bloqueados[0].ancho_material
            metros_linea = item_stock.metros_por_unidad
            datos_linea = datos.model_copy(update={"tipo_producto": LAMINA_LISA, "metros_por_unidad": metros_linea})
        elif item_stock.lamina_lisa_para:
            # Lámina lisa: entra como los caballetes/flanches que salen de ella,
            # con la medida y la calidad que dijo Planta.
            tipo_linea = item_stock.lamina_lisa_para
            familia_linea = FAMILIA_POR_TIPO_PRODUCTO[tipo_linea]
            ancho_linea = bloqueados[0].ancho_material
            datos_linea = datos.model_copy(update={"tipo_producto": tipo_linea, "metros_por_unidad": item_stock.metros_pieza})
            item_stock = item_stock.model_copy(update={
                "calidad": item_stock.calidad_piezas, "cantidad": item_stock.piezas,
                "motivo_segunda": item_stock.motivo_segunda if item_stock.calidad_piezas == "segunda" else "",
            })
            metros_linea = item_stock.metros_pieza
        else:
            metros_linea = metros_de_linea_stock(datos, item_stock)
            # Tejas: cada línea dice su modelo (sin él, el de la producción).
            if datos.tipo_producto == "teja" and item_stock.modelo.strip():
                datos_linea = datos.model_copy(update={"modelo": normalizar_modelo_teja(item_stock.modelo)})
        descripcion = _descripcion_stock(datos_linea, codigo_rollo_origen_stock, metros_linea) + (
            " (de lámina lisa)" if tipo_linea != tipo_producto_stock and not item_stock.lamina_lisa else "") + (
            " (Segunda)" if item_stock.calidad == "segunda" else "")
        # Caballete de desarrollo 60: es otro producto (no se junta con los normales).
        de_60 = caballete_60 and tipo_linea == "caballete" and tipo_linea == tipo_producto_stock
        if de_60:
            descripcion = descripcion.replace("CABALLETE", "CABALLETE DESARROLLO 60", 1)

        producto_existente = _buscar_producto_existente(
            db, usuario, datos_linea, item_stock, familia_linea, codigo_rollo_origen_stock, ancho_linea, metros_linea,
            empresa_linea, desarrollo_60=de_60 if familia_linea == "CABALLETES" else None,
        )

        # Caballetes y flanches: el stock va en metros (piezas × largo).
        if familia_en_metros(familia_linea):
            item_stock = item_stock.model_copy(update={"cantidad": metros_de_piezas(item_stock.cantidad, metros_linea)})
        if producto_existente is not None:
            producto_existente.stock = round(producto_existente.stock + item_stock.cantidad, 2)
            producto_existente.entrada = round(producto_existente.entrada + item_stock.cantidad, 2)
            producto_existente.produccion_id = produccion.id
            producto_existente.fecha_produccion = ahora
            codigo_producto_movimiento = producto_existente.codigo
            descripcion = producto_existente.descripcion or descripcion
        else:
            producto_stock = Producto(
                bodega_id=usuario.bodega_id,
                empresa=empresa_linea,
                codigo=f"{codigo_unico}-{indice}",
                descripcion=descripcion[:255],
                familia=familia_linea,
                codigo_rollo_origen=codigo_rollo_origen_stock,
                ancho_rollo=ancho_linea,
                tipo_producto=tipo_linea,
                # Recortados al largo de su columna (Postgres rechaza más largo).
                calibre=datos.calibre[:30],
                color=datos.color[:60],
                ral=datos.ral[:20],
                referencia=datos_linea.modelo.strip()[:50] if familia_linea == "TEJA" else "",
                calidad=item_stock.calidad,
                motivo_segunda=item_stock.motivo_segunda[:255] if item_stock.calidad == "segunda" else "",
                metros_por_unidad=metros_linea,
                produccion_id=produccion.id,
                fecha_produccion=ahora,
                entrada=item_stock.cantidad, stock=item_stock.cantidad,
            )
            db.add(producto_stock)
            db.flush()
            codigo_producto_movimiento = producto_stock.codigo

        rollo_origen = rollo_de_linea.get(indice - 1)
        db.add(Movimiento(
            fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo="produccion_excedente",
            producto_codigo=codigo_producto_movimiento, producto_descripcion=descripcion[:255],
            # Para el historial de ESE rollo (no cambia sus metros).
            rollo_id=rollo_origen.id if rollo_origen else None,
            identificador_rollo=rollo_origen.identificador_rollo if rollo_origen else "",
            bodega_origen_id=None, bodega_destino_id=usuario.bodega_id,
            cantidad=item_stock.cantidad, usuario=usuario.correo,
            observaciones=nota_stock_de_produccion(codigo_unico),
            # Nunca la cotización real del apartado: esta unidad no salió con
            # el cliente de esa cotización, se quedó como inventario. Si aquí
            # quedara la cotización real, el Kardex daría a entender que esa
            # unidad también se le entregó a ese cliente.
            cotizacion="Stock",
        ))

    return produccion


def _laminas_de_la_linea(db: Session, item: ApartadoItem, bodega_id: int) -> list[Producto]:
    """Láminas lisas de la bodega que sirven para esa línea: mismo rollo de
    origen (código) y misma medida."""
    return [
        p for p in db.query(Producto).filter(
            Producto.bodega_id == bodega_id, Producto.tipo_producto == LAMINA_LISA,
            Producto.codigo_rollo_origen == item.codigo_interno, Producto.stock > 0,
        ).order_by(Producto.id)
        if _misma_longitud(float(p.metros_por_unidad or 0), item.medida)
    ]


def conversiones_pendientes(db: Session, usuario: Usuario) -> list[dict]:
    """Líneas de lámina lisa de órdenes internas que le toca convertir a la
    bodega de Planta, con las láminas de su stock que sirven para cada una."""
    lineas = (
        db.query(ApartadoItem).join(ApartadoItem.apartado)
        .filter(Apartado.orden_interna.is_(True), ApartadoItem.convertir_en != "",
                Apartado.estado.in_((EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION, EstadoApartado.PRODUCCION_TERMINADA)),
                func.coalesce(ApartadoItem.bodega_conversion_id, Apartado.bodega_id) == usuario.bodega_id)
        .order_by(Apartado.fecha_creacion, ApartadoItem.id).all()
    )
    resultado = []
    for item in lineas:
        if item.laminas_por_convertir <= 0.005:
            continue
        tiras = item.modalidad == ModalidadApartado.POR_STOCK
        if tiras:
            # Las tiras ya están apartadas para esta orden: sirven las que hay en stock.
            laminas = [item.producto] if item.producto is not None and item.producto.bodega_id == usuario.bodega_id else []
            libres = {p.id: min(float(p.stock or 0), item.laminas_por_convertir) for p in laminas}
        else:
            laminas = _laminas_de_la_linea(db, item, usuario.bodega_id)
            libres = disponibles_productos_bodega(db, laminas, bodega_id=usuario.bodega_id)
        medida = item.medida or (float(item.producto.metros_por_unidad) if tiras and item.producto is not None
                                 and item.producto.metros_por_unidad else None)
        resultado.append({
            "item_id": item.id, "numero_orden": item.apartado.numero_cotizacion,
            "bodega_orden": item.apartado.bodega_nombre, "descripcion": item.descripcion,
            "codigo_interno": item.producto.codigo if tiras and item.producto is not None else item.codigo_interno,
            "medida": medida, "convertir_en": item.convertir_en,
            # Qué se gasta y cuántas piezas salen de cada una.
            "origen": "tiras" if tiras else "laminas",
            "piezas_por_unidad": 1 if tiras else PIEZAS_POR_CONVERSION[item.convertir_en],
            "laminas_pedidas": item.cantidad, "laminas_convertidas": item.laminas_convertidas or 0,
            "laminas_por_convertir": item.laminas_por_convertir,
            "laminas": [{"id": p.id, "codigo": p.codigo, "descripcion": p.descripcion, "empresa": p.empresa or "",
                         "calidad": p.calidad or "primera", "disponibles": max(float(libres.get(p.id, 0)), 0)}
                        for p in laminas],
        })
    return resultado


def convertir_lamina_lisa(db: Session, datos: ConvertirLaminaLisa, usuario: Usuario) -> dict:
    """Láminas lisas del stock de la bodega -> caballetes (3 por lámina) o
    flanches (5), del mismo largo, rollo de origen, empresa y calidad, según
    la línea de la orden interna. Se suman al producto que ya tenga esa
    misma identidad (igual que el stock de una producción) o se crea uno
    nuevo. Con todo convertido (y la producción terminada) la orden se cierra."""
    item = (
        db.query(ApartadoItem).join(ApartadoItem.apartado)
        .filter(ApartadoItem.id == datos.apartado_item_id).with_for_update().one_or_none()
    )
    if item is None or not item.apartado.orden_interna or not item.convertir_en or item.bodega_conversion != usuario.bodega_id:
        raise HTTPException(status_code=404, detail="Esa orden no tiene lámina lisa para convertir en tu bodega.")
    if item.apartado.estado not in (EstadoApartado.ENVIADO_A_PRODUCCION, EstadoApartado.EN_PRODUCCION, EstadoApartado.PRODUCCION_TERMINADA):
        raise HTTPException(status_code=400, detail="Esa orden no está en producción.")
    if datos.laminas > item.laminas_por_convertir + 0.005:
        raise HTTPException(status_code=400, detail=f"La orden {item.apartado.numero_cotizacion} solo tiene {item.laminas_por_convertir:g} láminas por convertir.")
    lamina = (
        db.query(Producto)
        .filter(Producto.id == datos.producto_id, Producto.bodega_id == usuario.bodega_id)
        .with_for_update().one_or_none()
    )
    tiras = item.modalidad == ModalidadApartado.POR_STOCK
    if tiras:
        # Tiras de desarrollo 40 -> caballetes (1 por tira): las de la línea, ya apartadas.
        if lamina is None or lamina.id != item.producto_id:
            raise HTTPException(status_code=400, detail="Esas no son las tiras de esta orden o no están en tu bodega.")
        libre = float(lamina.stock or 0)
        if datos.laminas > libre + 0.005:
            raise HTTPException(status_code=400, detail=f"Solo hay {max(libre, 0):g} tiras de {lamina.descripcion} en tu bodega.")
    else:
        if lamina is None or lamina not in _laminas_de_la_linea(db, item, usuario.bodega_id):
            raise HTTPException(status_code=400, detail="Esa lámina lisa no es la de esta orden (otro código o medida) o no está en tu bodega.")
        libre = disponibles_productos_bodega(db, [lamina], bodega_id=usuario.bodega_id).get(lamina.id, 0)
        if datos.laminas > libre + 0.005:
            raise HTTPException(status_code=400, detail=f"Solo hay {max(libre, 0):g} láminas libres de {lamina.descripcion}.")

    ahora = datetime.now(timezone.utc)
    tipo = item.convertir_en
    piezas = datos.laminas * (1 if tiras else PIEZAS_POR_CONVERSION[tipo])
    calidad = lamina.calidad or "primera"
    # Lo que salió de segunda entra aparte (código con "2" adelante, como las tejas de segunda).
    piezas_segunda = datos.piezas_segunda
    if piezas_segunda > piezas:
        raise HTTPException(status_code=400, detail=f"De {datos.laminas} lámina(s) salen {piezas} {tipo}s: no pueden ser {piezas_segunda} de segunda.")
    motivo = datos.motivo_segunda.strip()
    if piezas_segunda and not motivo:
        raise HTTPException(status_code=400, detail="Escribe por qué salieron de segunda.")
    orden = item.apartado.numero_cotizacion
    que = "tira(s) desarrollo 40" if tiras else "lámina(s) lisa(s)"
    en = "tira(s) desarrollo 40" if tipo == DESARROLLO_40 else f"{tipo}(s)"
    nota = (f"Orden {orden}: {datos.laminas} {que} {lamina.codigo} convertidas en {piezas} {en}. "
            f"Responsable: {datos.responsable}." + (f" {datos.observaciones}" if datos.observaciones else ""))

    lamina.stock = round(lamina.stock - datos.laminas, 2)
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.SALIDA, motivo="conversion_lamina_lisa",
        producto_codigo=lamina.codigo, producto_descripcion=lamina.descripcion[:255],
        bodega_origen_id=usuario.bodega_id, bodega_destino_id=None,
        cantidad=datos.laminas, usuario=usuario.correo, observaciones=nota, cotizacion=orden,
    ))

    primeros = None
    if piezas - piezas_segunda > 0:
        primeros = _sumar_conversion(db, tipo, lamina, piezas - piezas_segunda, calidad, lamina.motivo_segunda or "", usuario, ahora, nota, orden)
    segundos = None
    if piezas_segunda:
        segundos = _sumar_conversion(db, tipo, lamina, piezas_segunda, "segunda", motivo, usuario, ahora,
                                     f"{nota} {piezas_segunda} de segunda: {motivo}.", orden)
    destino = primeros or segundos
    item.laminas_convertidas = round((item.laminas_convertidas or 0) + datos.laminas, 2)
    if tiras and item.laminas_por_convertir <= 0.005:
        item.stock_descontado = True  # ya salieron todas (las descontó la conversión)
    cerrar_orden_interna_si_terminó(item.apartado)
    return {"lamina_codigo": lamina.codigo, "laminas": datos.laminas, "producto_codigo": destino.codigo,
            "producto_descripcion": destino.descripcion, "piezas": piezas, "piezas_segunda": piezas_segunda,
            "producto_segunda": segundos.codigo if segundos is not None else ""}


def _sumar_conversion(db: Session, tipo: str, lamina: Producto, cantidad: float, calidad: str, motivo: str,
                      usuario: Usuario, ahora: datetime, nota: str, orden: str) -> Producto:
    """Entran `cantidad` caballetes/flanches (o tiras de desarrollo 40) de esa calidad que salieron de la lámina."""
    familia = FAMILIA_DESARROLLO_40 if tipo == DESARROLLO_40 else FAMILIA_POR_TIPO_PRODUCTO[tipo]
    # Caballetes y flanches van en metros: cada pieza mide lo que la lámina lisa.
    if familia_en_metros(familia):
        cantidad = metros_de_piezas(cantidad, float(lamina.metros_por_unidad or 0) or None)
    # Los caballetes/flanches entran con el código de siempre (el del rollo con
    # "C" o "FC24" en vez de "L": LA50170,25 -> CA50170,25) y se suman al
    # producto que ya existe con ese código: misma tarjeta que los demás.
    codigo_destino = codigo_de_conversion(db, tipo, lamina, calidad)
    destino = (
        db.query(Producto)
        .filter(Producto.bodega_id == usuario.bodega_id, func.upper(Producto.codigo) == codigo_destino,
                func.coalesce(Producto.empresa, "") == (lamina.empresa or ""), Producto.familia != "Rollos de acero")
        .order_by(Producto.id).with_for_update().first()
    )
    if destino is not None:
        destino.stock = round(destino.stock + cantidad, 2)
        destino.entrada = round(destino.entrada + cantidad, 2)
    else:
        # En otra bodega ya existe: es el mismo producto (mismos datos).
        plantilla = (
            db.query(Producto)
            .filter(func.upper(Producto.codigo) == codigo_destino, func.coalesce(Producto.empresa, "") == (lamina.empresa or ""),
                    Producto.familia != "Rollos de acero")
            .order_by(Producto.id).first()
        )
        if plantilla is not None:
            destino = nuevo_producto_en_bodega(plantilla, bodega_id=usuario.bodega_id, cantidad=cantidad)
        else:
            destino = Producto(
                bodega_id=usuario.bodega_id, empresa=lamina.empresa or "", codigo=codigo_destino,
                descripcion=descripcion_de_conversion(db, tipo, lamina, calidad)[:255], familia=familia,
                calibre=lamina.calibre or "", color=lamina.color or "", ral=lamina.ral or "",
                calidad=calidad, motivo_segunda=motivo[:255] if calidad == "segunda" else "",
                codigo_rollo_origen=lamina.codigo_rollo_origen, ancho_rollo=lamina.ancho_rollo,
                fecha_produccion=ahora, entrada=cantidad, stock=cantidad,
                # Las tiras se reconocen por su tipo (para convertirlas después en caballetes).
                **({"tipo_producto": DESARROLLO_40, "metros_por_unidad": lamina.metros_por_unidad}
                   if tipo == DESARROLLO_40 else {}),
            )
        db.add(destino)
        db.flush()
    db.add(Movimiento(
        fecha=ahora, tipo=TipoMovimiento.ENTRADA, motivo="conversion_lamina_lisa",
        producto_codigo=destino.codigo, producto_descripcion=destino.descripcion[:255],
        bodega_origen_id=None, bodega_destino_id=usuario.bodega_id,
        cantidad=cantidad, usuario=usuario.correo, observaciones=nota, cotizacion=orden,
    ))
    return destino


_CODIGO_LAMINA = re.compile(r"^L([A-Z]+)(\d{4})(\d,\d+)$")


def _desarrollo_flanche(ancho) -> int:
    """Ancho de cada flanche en cm (el rollo se parte en 5): 122 cm -> 24."""
    ancho = float(ancho or 122)
    return int((ancho if ancho > 10 else ancho * 100) // SECCIONES_POR_TIPO_PRODUCTO["flanche"])


def codigo_de_conversion(db: Session, tipo: str, lamina: Producto, calidad: str | None = None) -> str:
    """Código de los caballetes/flanches que salen de una lámina lisa, como
    los del inventario: el del rollo con "C" (caballete) o "FC" + desarrollo
    (flanche) en vez de la "L": LA50170,25 -> CA50170,25 / FC24A50170,25.
    De segunda llevan un "2" adelante (como las tejas de segunda)."""
    origen = (lamina.codigo_rollo_origen or "").strip().upper()
    resto = origen[1:] if origen.startswith("L") else origen
    prefijo = "C" if tipo == "caballete" else "LD40" if tipo == DESARROLLO_40 else f"FC{_desarrollo_flanche(lamina.ancho_rollo)}"
    return ("2" if (calidad or lamina.calidad or "") == "segunda" else "") + prefijo + resto


def descripcion_de_conversion(db: Session, tipo: str, lamina: Producto, calidad: str | None = None) -> str:
    """Como los del inventario: "CABALLETE AZUL 5017 0,25" /
    "FLANCHE DESARROLLO 24 AZUL 5017 0,25"."""
    origen = (lamina.codigo_rollo_origen or "").strip().upper()
    color = (lamina.color or "").upper() or (db.query(Rollo.color_material).filter(Rollo.codigo_interno == origen)
                                             .filter(Rollo.color_material != "").limit(1).scalar() or "").upper()
    partes = ["CABALLETE" if tipo == "caballete" else "LAMINA LISA DESARROLLO 40" if tipo == DESARROLLO_40
              else f"FLANCHE DESARROLLO {_desarrollo_flanche(lamina.ancho_rollo)}"]
    coincide = _CODIGO_LAMINA.match(origen)
    if color:
        partes.append(color)
    partes += [coincide.group(2), coincide.group(3)] if coincide else ([lamina.calibre] if lamina.calibre else [])
    return " ".join(partes) + (" (Segunda)" if (calidad or lamina.calidad or "") == "segunda" else "")
