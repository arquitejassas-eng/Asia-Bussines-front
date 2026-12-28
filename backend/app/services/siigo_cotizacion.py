"""Subir una cotización del programa a Siigo Nube.

Cada empresa cobra la lámina en una unidad distinta en su Siigo:
- Asia Business, en KILOS: metros × peso por metro del espesor (tabla de
  equivalencias de espesor, con 3 decimales como en la hoja del negocio:
  0,38 -> 3,628 kg/m).
- Arquitejas, en CENTÍMETROS: metros × 100.
Los productos de stock que no son lámina (tornillos, siliconas...) van por
unidad. El programa SUGIERE esa cantidad; el vendedor la puede cambiar.

El detalle de cada línea (ej. "20 TEJAS COLONIAL ... (142 MTS - 515,2 KG)")
va en la descripción de la línea en Siigo, con la bodega de donde sale; la
primera línea lleva también el vendedor: la cotización de la API no tiene
observaciones y Siigo no imprime el vendedor. El IVA y la retención en la fuente los calcula Siigo con los
impuestos que se marquen; el ReteICA se pone en la factura, no aquí.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.apartado import Apartado, ApartadoItem, EstadoApartado, ModalidadApartado
from app.models.equivalencias import TablaEspesorEquivalencia
from app.models.producto import Producto
from app.models.siigo import SiigoPreferencia
from app.models.usuario import Usuario
from app.services import siigo
from app.services.empresas import EMPRESAS_CONOCIDAS
from app.services.seccionados import SECCIONES_POR_TIPO_PRODUCTO, metros_de_linea

logger = logging.getLogger("arquitejas.siigo")

# Para no crear la misma cotización dos veces en Siigo cuando está lento:
# - mientras una se está subiendo, otro intento de la misma espera su turno;
# - si Siigo no confirmó, por unos minutos no se vuelve a crear: solo se
#   busca si ya aparece (Siigo la termina de crear y tarda en mostrarla).
# (El servidor es un solo proceso: basta con guardarlo en memoria.)
_candado_subidas = threading.Lock()
_subiendo: set[int] = set()
_sin_confirmar: dict[int, float] = {}  # cotización -> time.monotonic() del intento que no se confirmó
MINUTOS_SIN_RECREAR = 10

UNIDAD_POR_EMPRESA = {"ABG": "kg", "AR": "cm"}


def es_porcelanato(producto: Producto | None) -> bool:
    """Se vende por cajas pero en Siigo se cobra por METRO CUADRADO."""
    if producto is None:
        return False
    return producto.tipo_producto == "conversion" or "PORCELANATO" in (producto.familia or "").upper()
ESPESOR_EN_CODIGO = re.compile(r",(\d{2})[A-Z]?$")
ESPESOR_EN_TEXTO = re.compile(r"\b0\s*[.,]\s*(\d{2})\b")

TIPO_PRODUCTO, TIPO_VENDEDOR, TIPO_CLIENTE, TIPO_CENTRO_COSTO = "producto", "vendedor", "cliente", "centro_costo"


def _espesor(codigo_interno: str | None, *textos: str | None) -> float | None:
    final = ESPESOR_EN_CODIGO.search((codigo_interno or "").strip().upper())
    if final:
        return int(final.group(1)) / 100
    for texto in textos:
        encontrado = ESPESOR_EN_TEXTO.search(texto or "")
        if encontrado:
            return int(encontrado.group(1)) / 100
    return None


# Largo y desarrollo escritos en la descripción: "2 FLANCHES DE 3 MTR DESARROLLO 24 BLANCO 9010 0,33".
LARGO_EN_TEXTO = re.compile(r"\bDE\s+(\d+(?:[.,]\d+)?)\s*(?:M|MT|MTS|MTR|MTRS|METROS)\b", re.IGNORECASE)
LARGO_SUELTO = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:M|MT|MTS|MTR|MTRS|METROS)\b", re.IGNORECASE)
# "DESARROLLO 24" o como lo escriben en las cotizaciones: "DES 40", "DES. 40".
DESARROLLO_EN_TEXTO = re.compile(r"\bDES(?:ARROLLO)?\.?\s*(\d+(?:[.,]\d+)?)", re.IGNORECASE)
ANCHO_LAMINA_CM = 122


def _numero_texto(valor: str) -> float:
    return float(valor.replace(",", "."))


def pieza_de_lamina(producto: Producto | None, descripcion: str = "") -> tuple[float, float] | None:
    """(largo de cada pieza en m, parte del ancho de la lámina que usa) de un
    producto de stock de lámina (teja, caballete, flanche); None si no es
    lámina o no se sabe su largo. El largo sale del producto o, si no lo
    tiene (los cargados del Excel), de la descripción ("DE 3 MTR"). La parte
    del ancho: el desarrollo escrito (flanche desarrollo 24 = 24 de 122 cm) o,
    si no, las secciones por corte (caballete 1/3, flanche 1/5, teja entera)."""
    if producto is None:
        return None
    textos = [descripcion or "", producto.descripcion or ""]
    todo = " ".join([*textos, producto.familia or ""]).upper()
    from app.services.piezas_en_metros import en_metros
    if "UPVC" in todo or "PORCELANATO" in todo:
        return None
    tipo = producto.tipo_producto if producto.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO else (
        "flanche" if "FLANCHE" in todo else "caballete" if "CABALLETE" in todo else "")
    # Caballetes/flanches en metros: cada "unidad" es 1 m (el largo no importa).
    largo = 1.0 if en_metros(producto) else float(producto.metros_por_unidad or 0)
    if not largo and (tipo or "TEJA" in todo or "LAMINA" in todo or "LÁMINA" in todo):
        # Solo si es lámina: que tenga espesor (0,27 / 0,33 ...), para no tomar "DE 6" de una fibra.
        if _espesor(None, producto.calibre, *textos) is not None:
            for texto in textos:
                encontrado = LARGO_EN_TEXTO.search(texto) or LARGO_SUELTO.search(texto)
                if encontrado:
                    largo = _numero_texto(encontrado.group(1))
                    break
            # El caballete de stock siempre es de 3 m aunque no lo diga.
            if not largo and tipo == "caballete":
                largo = 3.0
    if not largo:
        return None
    desarrollo = next((_numero_texto(d.group(1)) for d in map(DESARROLLO_EN_TEXTO.search, textos) if d), None)
    if tipo and desarrollo and 0 < desarrollo < ANCHO_LAMINA_CM:
        return largo, desarrollo / ANCHO_LAMINA_CM
    return largo, 1 / SECCIONES_POR_TIPO_PRODUCTO.get(tipo, 1)


def es_caballete(producto: Producto | None, descripcion: str = "") -> bool:
    if producto is None:
        return False
    if producto.tipo_producto:
        return producto.tipo_producto == "caballete"
    todo = " ".join([descripcion or "", producto.descripcion or "", producto.familia or ""]).upper()
    return "CABALLETE" in todo and "FLANCHE" not in todo


def peso_por_metro(db: Session, espesor: float | None) -> float | None:
    """Kilos por metro del espesor, con 3 decimales (como la tabla del negocio)."""
    if espesor is None:
        return None
    for fila in db.query(TablaEspesorEquivalencia).all():
        if abs(fila.espesor - espesor) < 0.0005:
            return round(fila.peso_por_metro, 3)
    return None


def cantidad_sugerida(db: Session, empresa: str, *, modalidad: str, codigo_interno: str | None, descripcion: str,
                      cantidad: float, medida: float | None, tipo_producto: str | None, producto_id: int | None,
                      rollo_id: int | None = None) -> dict:
    """{"cantidad", "unidad", "aviso", "kilos"}: lo que va en la cantidad de
    Siigo para una línea. `aviso` explica por qué no se pudo calcular (el
    vendedor la escribe). `kilos`: lo que pesa la lámina de la línea (también
    en Arquitejas, que cobra por centímetro), para el total de la cotización;
    None si no es lámina o no se sabe su espesor."""
    unidad_lamina = UNIDAD_POR_EMPRESA.get(empresa, "kg")
    metros: float | None = None
    # Caballete de stock: en Siigo (centímetros) va por los metros del
    # caballete (70 de 3 m = 210 m), no por la lámina que gasta; los kilos sí
    # son los reales (la lámina que gasta).
    metros_siigo: float | None = None
    espesor: float | None = None
    if modalidad == ModalidadApartado.POR_ROLLO.value:
        # La descripción solo para caballete/flanche (desarrollo 60 = 2 por corte); la colonial va por su medida.
        metros = metros_de_linea(cantidad, medida, tipo_producto, descripcion if tipo_producto in SECCIONES_POR_TIPO_PRODUCTO else None)
        espesor = _espesor(codigo_interno, descripcion)
    else:
        producto = db.get(Producto, producto_id) if producto_id else None
        if es_porcelanato(producto):
            if not producto.metros_por_unidad:
                return {"cantidad": None, "unidad": "m2", "aviso": "Este porcelanato no tiene m² por caja en Inventario: escribe los m².", "kilos": None}
            return {"cantidad": round(cantidad * float(producto.metros_por_unidad), 2), "unidad": "m2", "aviso": "", "kilos": None}
        pieza = pieza_de_lamina(producto, descripcion)
        if pieza is not None:
            # Teja, lámina, caballete o flanche de stock: es lámina, se cobra por
            # kilo / centímetro. Cada pieza pesa su largo por la parte del ancho
            # de la lámina que usa (ver pieza_de_lamina).
            largo, fraccion = pieza
            metros = round(cantidad * largo * fraccion, 2)
            # Caballetes y flanches (en metros): Siigo va por sus metros.
            from app.services.piezas_en_metros import en_metros
            if en_metros(producto):
                metros_siigo = round(cantidad, 2)
            espesor = _espesor(None, producto.calibre, producto.descripcion, descripcion)
        else:
            return {"cantidad": round(cantidad, 2), "unidad": "und", "aviso": "", "kilos": None}
    if not metros:
        return {"cantidad": None, "unidad": unidad_lamina, "aviso": "", "kilos": None}  # la línea todavía no tiene cantidad y medida
    peso = peso_por_metro(db, espesor)
    kilos = round(metros * peso, 2) if peso is not None else None
    if rollo_id:
        # Rollo completo: se vende lo que pesa el rollo (la etiqueta, o por
        # los metros que le quedan si ya se usó), no los metros por la tabla.
        from app.models.rollo import Rollo
        from app.services.apartados import kilos_actuales_rollo
        rollo = db.get(Rollo, rollo_id)
        kilos = float(kilos_actuales_rollo(db, rollo) or 0) or kilos if rollo is not None else kilos
    if unidad_lamina == "cm":
        return {"cantidad": round((metros_siigo or metros) * 100, 2), "unidad": "cm", "aviso": "", "kilos": kilos}
    if kilos is None:
        aviso = ("No se sabe el espesor de la línea" if espesor is None
                 else f"El espesor {espesor:.2f}".replace(".", ",") + " no está en la tabla de equivalencias")
        return {"cantidad": None, "unidad": "kg", "aviso": aviso + ": escribe los kilos.", "kilos": None}
    return {"cantidad": kilos, "unidad": "kg", "aviso": "", "kilos": kilos}


# --- Lo que se recuerda por empresa ---------------------------------------------------------

def recordado(db: Session, empresa: str, tipo: str, clave: str) -> SiigoPreferencia | None:
    clave = (clave or "").strip().upper() if tipo != TIPO_VENDEDOR else (clave or "").strip().lower()
    if not clave:
        return None
    return db.query(SiigoPreferencia).filter_by(empresa=empresa, tipo=tipo, clave=clave).first()


def recordar(db: Session, empresa: str, tipo: str, clave: str, valor: str, nombre: str, usuario: Usuario) -> None:
    clave = (clave or "").strip().upper() if tipo != TIPO_VENDEDOR else (clave or "").strip().lower()
    if not clave:
        return
    fila = db.query(SiigoPreferencia).filter_by(empresa=empresa, tipo=tipo, clave=clave).first()
    if fila is None:
        fila = SiigoPreferencia(empresa=empresa, tipo=tipo, clave=clave[:150])
        db.add(fila)
    fila.valor, fila.nombre = (valor or "")[:150], (nombre or "")[:255]
    fila.actualizado_por, fila.fecha = usuario.correo, datetime.now(timezone.utc)


def clave_de_linea(item) -> str:
    """Con qué se recuerda el producto de Siigo de una línea: el código de
    clasificación (lámina) o el código del producto de stock."""
    if item.codigo_interno:
        return item.codigo_interno
    producto = getattr(item, "producto", None)
    return producto.codigo if producto is not None else ""


# --- Subir ---------------------------------------------------------------------------------

def partes_de_la_cotizacion(db: Session, apartado: Apartado) -> list[Apartado]:
    """La cotización completa: todas sus partes (una por bodega, mismo número y empresa)."""
    from app.models.apartado import EstadoApartado
    return (db.query(Apartado)
            .filter(Apartado.numero_cotizacion == apartado.numero_cotizacion, Apartado.empresa == apartado.empresa,
                    Apartado.estado != EstadoApartado.CANCELADO)
            .order_by(Apartado.id).all())


def _faltantes(apartado: Apartado, items: list[ApartadoItem], config: dict) -> list[str]:
    faltan = []
    if not re.sub(r"[^0-9A-Za-z]", "", apartado.cliente_identificacion or ""):
        faltan.append("la cédula o NIT del cliente")
    if not apartado.siigo_vendedor:
        faltan.append("el vendedor de Siigo")
    if apartado.empresa in siigo.EMPRESAS_CON_CENTRO_COSTO and not apartado.siigo_centro_costo:
        faltan.append("el centro de costo")
    if not config["documento"]:
        faltan.append(f"el tipo de cotización de Siigo de {EMPRESAS_CONOCIDAS[apartado.empresa]} (configuración del servidor)")
    if apartado.siigo_iva and not config["iva"]:
        faltan.append("el IVA de Siigo (configuración del servidor)")
    if apartado.siigo_retefuente and not config["retefuente"]:
        faltan.append("la retención en la fuente de Siigo (configuración del servidor)")
    if items and all(item.siigo_incluido for item in items):
        faltan.append("al menos una línea que suba a Siigo (todas están marcadas «va incluido con otra línea»)")
    for numero, item in enumerate(items, start=1):
        if item.siigo_incluido:
            continue
        que = [n for n, falta in (("el producto de Siigo", not item.siigo_producto), ("el valor de la venta", item.precio is None),
                                  ("la cantidad para Siigo", not (item.siigo_cantidad or 0) > 0)) if falta]
        if que:
            faltan.append(f"línea {numero} ({(item.descripcion or '').strip()[:40]}): {', '.join(que)}")
    return faltan


def _numero(valor: float) -> str:
    """1193.5 -> "1.193,5" (como se escribe en las cotizaciones)."""
    texto = f"{valor:,.2f}".rstrip("0").rstrip(".")
    return texto.replace(",", "_").replace(".", ",").replace("_", ".")


NOMBRE_TIPO = {"caballete": "CABALLETES", "flanche": "FLANCHES", "lamina_lisa": "LAMINAS LISAS"}


def descripcion_para_siigo(item: ApartadoItem) -> str:
    """Lo que se pidió en la línea, para que se lea en Siigo. Si el vendedor
    no escribió descripción, se arma sola: "100 TEJAS DE 5 MTS - LR30020,25
    (500 MTS - 1.193,5 KG)"; una de stock: "20 TORNILLO 2\"... (T2-12)"."""
    escrita = (item.descripcion or "").strip()
    producto = getattr(item, "producto", None) if item.modalidad == ModalidadApartado.POR_STOCK else None
    # En una línea de stock el formulario llena la descripción sola con el
    # nombre del producto (antes, con su código): eso solo no dice cuántos ni
    # qué código, así que se arma la completa. Lo que el vendedor escribió
    # distinto se respeta tal cual.
    automaticas = {(producto.codigo or "").strip().upper(), (producto.descripcion or "").strip().upper()} if producto is not None else set()
    if escrita and escrita.upper() not in automaticas:
        return escrita[:500]
    cantidad = _numero(item.cantidad or 0)
    if item.modalidad == ModalidadApartado.POR_STOCK:
        nombre = (producto.descripcion if producto is not None else "") or (producto.codigo if producto is not None else "")
        codigo = f" ({producto.codigo})" if producto is not None and producto.codigo and producto.codigo != nombre else ""
        if es_porcelanato(producto):
            area = f" - {_numero(item.siigo_cantidad)} M2" if item.siigo_cantidad else ""
            return f"{cantidad} CAJAS {nombre}{codigo}{area}".strip()[:500]
        corte = f" CORTADO A {_numero(item.medida)} MTS" if item.medida else ""
        return f"{cantidad} {nombre}{codigo}{corte}".strip()[:500]
    tipo = NOMBRE_TIPO.get(item.tipo_producto or "", "TEJAS")
    metros = metros_de_linea(item.cantidad or 0, item.medida, item.tipo_producto,
                             item.descripcion if item.tipo_producto in SECCIONES_POR_TIPO_PRODUCTO else None)
    unidad = UNIDAD_POR_EMPRESA.get(item.apartado.empresa if item.apartado is not None else "", "kg")
    peso = f" - {_numero(item.siigo_cantidad)} KG" if unidad == "kg" and item.siigo_cantidad else ""
    return f"{cantidad} {tipo} DE {_numero(item.medida or 0)} MTS - {item.codigo_interno} ({_numero(metros)} MTS{peso})"[:500]


def _con_agregados(descripcion: str, agregados: list[str]) -> str:
    """La descripción con " - BODEGA X - VENDEDOR: Y" al final (sin repetir lo
    que ya diga), recortada para que lo agregado no se pierda en los 500 de Siigo."""
    nuevos = [a for a in agregados if a and a.split(" ", 1)[-1].upper() not in descripcion.upper()]
    cola = "".join(f" - {a}" for a in nuevos)
    return descripcion[:500 - len(cola)] + cola


def cuerpo_para_siigo(apartado: Apartado, items: list[ApartadoItem], config: dict, vendedor: str = "") -> dict:
    impuestos = [{"id": config["iva"]}] if apartado.siigo_iva else []
    if apartado.siigo_retefuente:
        impuestos.append({"id": config["retefuente"]})
    fecha = apartado.fecha_creacion or datetime.now(timezone.utc)
    return {
        "document": {"id": config["documento"]},
        "date": fecha.date().isoformat(),
        # Solo el Siigo que maneja centros de costo (Arquitejas): si la
        # cotización empezó en Arquitejas y luego se cambió de empresa, el
        # centro que quedó no existe en el otro Siigo y lo rechaza (PEND-330).
        **({"cost_center": apartado.siigo_centro_costo}
           if apartado.siigo_centro_costo and apartado.empresa in siigo.EMPRESAS_CON_CENTRO_COSTO else {}),
        "customer": {"identification": re.sub(r"[^0-9A-Za-z]", "", apartado.cliente_identificacion), "branch_office": 0},
        "seller": apartado.siigo_vendedor,
        "items": [{
            "code": item.siigo_producto,
            "description": _con_agregados(descripcion_para_siigo(item), [
                f"BODEGA {item.apartado.bodega_nombre}".upper() if item.apartado is not None and item.apartado.bodega_nombre else "",
                f"VENDEDOR: {vendedor}".upper() if vendedor and numero == 0 else ""]),
            "quantity": round(float(item.siigo_cantidad), 2),
            "price": round(float(item.precio), 6),
            "taxes": impuestos,
        } for numero, item in enumerate(i for i in items if not i.siigo_incluido)],
    }


def _con_linea_del_error(mensaje: str, items: list[ApartadoItem]) -> str:
    """Siigo dice la línea como "items[12]" (cuenta desde 0 y solo las que se
    envían, de todas las bodegas): se cambia por la línea que se ve en pantalla."""
    enviados = [i for i in items if not i.siigo_incluido]

    def linea(coincidencia: re.Match) -> str:
        posicion = int(coincidencia.group(1))
        if posicion >= len(enviados):
            return coincidencia.group(0)
        item = enviados[posicion]
        bodega = item.apartado.bodega_nombre if item.apartado is not None else ""
        return (f"línea «{(item.descripcion or '').strip()[:80]}»"
                f"{f' de {bodega}' if bodega else ''}, producto de Siigo {item.siigo_producto or '—'}")

    if re.search(r"seller doesn'?t exist", mensaje, re.IGNORECASE):
        return ("El vendedor elegido no existe en el Siigo de esta empresa (cada empresa tiene sus vendedores). "
                "Edita la cotización, elige el vendedor otra vez, guarda y dale «Subir a Siigo».")
    return re.sub(r"items\[(\d+)\](?:\.\w+)?", linea, mensaje)


def es_de_siigo(apartado: Apartado) -> bool:
    """La cotización va (o ya está) en Siigo: se creó en el programa con la
    empresa conectada. Las viejas (hechas en Siigo a mano) no se tocan."""
    return bool(apartado.siigo_id or apartado.siigo_pendiente)


def _enviar(db: Session, apartado: Apartado, usuario: Usuario) -> tuple[list[Apartado], dict, bool]:
    """Crea en Siigo la cotización completa (todas sus partes) o, si ya está,
    la actualiza. Guarda en cada parte el id, el número y el total de Siigo.
    Devuelve (partes, lo que respondió Siigo, si se creó). No hace commit."""
    if apartado.orden_interna:
        raise HTTPException(status_code=400, detail="Una orden de producción interna no va a Siigo: no tiene cliente.")
    partes = partes_de_la_cotizacion(db, apartado) or [apartado]
    siigo_id = next((p.siigo_id for p in partes if p.siigo_id), "")
    empresa = apartado.empresa
    try:
        config = siigo._config(empresa)
    except siigo.ErrorSiigo as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not siigo.esta_configurada(empresa):
        raise HTTPException(status_code=400, detail=f"{EMPRESAS_CONOCIDAS[empresa]} todavía no tiene configurado su Siigo.")
    if siigo_id:
        # Siigo no deja cambiar el vendedor de una cotización ya creada: se
        # deja el que tiene allá (si en el programa escogieron otro, se pierde).
        try:
            vendedor_siigo = siigo.vendedor_de_cotizacion(empresa, siigo_id)
        except siigo.ErrorSiigo as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        if vendedor_siigo:
            apartado.siigo_vendedor = vendedor_siigo
    # Los datos de la cotización (cliente, vendedor, impuestos) son los de esta
    # parte para todas: una parte nueva de otra bodega no los trae.
    for parte in partes:
        parte.cliente_identificacion, parte.siigo_vendedor = apartado.cliente_identificacion, apartado.siigo_vendedor
        parte.siigo_iva, parte.siigo_retefuente = apartado.siigo_iva, apartado.siigo_retefuente
        parte.siigo_centro_costo = apartado.siigo_centro_costo
    # En el orden del formulario, aunque las líneas estén repartidas en varias partes.
    items = sorted((item for parte in partes for item in parte.items),
                   key=lambda it: (it.orden if it.orden is not None else it.id, it.id))
    faltan = _faltantes(apartado, items, config)
    if faltan:
        raise HTTPException(status_code=400, detail="Para subirla a Siigo falta: " + "; ".join(faltan) + ".")
    cuerpo = cuerpo_para_siigo(apartado, items, config, siigo.nombre_vendedor(empresa, apartado.siigo_vendedor))
    try:
        cliente = siigo.buscar_cliente(empresa, cuerpo["customer"]["identification"])
        if cliente is None:
            raise HTTPException(status_code=400, detail=(
                f"El cliente con NIT/cédula {apartado.cliente_identificacion} no existe en el Siigo de "
                f"{EMPRESAS_CONOCIDAS[empresa]}: créalo allá primero (o revisa el número)."))
        cuerpo["customer"]["branch_office"] = cliente["sucursal"]
        if siigo_id:
            respuesta = siigo.actualizar_cotizacion(empresa, siigo_id, cuerpo)
        else:
            respuesta = _crear_sin_repetir(db, apartado, partes, empresa, cuerpo)
    except siigo.ErrorSiigo as error:
        raise HTTPException(status_code=502, detail=_con_linea_del_error(str(error), items)) from error
    ahora = datetime.now(timezone.utc)
    for parte in partes:
        parte.siigo_id = str(respuesta.get("id") or siigo_id)
        parte.siigo_numero = str(respuesta.get("name") or respuesta.get("number") or parte.siigo_numero or "")
        parte.siigo_total, parte.fecha_siigo = respuesta.get("total"), ahora
    _recordar_para_la_proxima(db, apartado, items, usuario)
    return partes, respuesta, not siigo_id


def _crear_sin_repetir(db: Session, apartado: Apartado, partes: list[Apartado], empresa: str, cuerpo: dict) -> dict:
    """Crea la cotización en Siigo sin repetirla: al reintentar primero se
    busca si un intento anterior sí la creó; dos intentos a la vez no se
    cruzan, y tras un intento sin confirmar no se crea otra por unos minutos."""
    clave = min(p.id for p in partes)
    with _candado_subidas:
        if clave in _subiendo:
            raise HTTPException(status_code=409, detail="Esta cotización ya se está subiendo a Siigo (Siigo está lento). "
                                "Espera un par de minutos y recarga: no le des otra vez.")
        _subiendo.add(clave)
    try:
        ya_ligadas = {p.siigo_id for p in db.query(Apartado.siigo_id).filter(Apartado.siigo_id != "")}
        desde = (apartado.fecha_creacion or datetime.now(timezone.utc)).date()
        # Al reintentar, primero se busca si el intento anterior sí la creó.
        if apartado.siigo_error or clave in _sin_confirmar:
            encontrada = siigo.buscar_creada(empresa, cuerpo, ya_ligadas, desde=desde)
            if encontrada is not None:
                _sin_confirmar.pop(clave, None)
                return encontrada
        intento = _sin_confirmar.get(clave)
        if intento is not None and time.monotonic() - intento < MINUTOS_SIN_RECREAR * 60:
            faltan = max(1, round(MINUTOS_SIN_RECREAR - (time.monotonic() - intento) / 60))
            raise HTTPException(status_code=409, detail=(
                "Siigo no confirmó el intento anterior y puede que todavía la esté creando. Para no repetirla, "
                f"espera unos {faltan} min y vuelve a darle «Subir a Siigo»: si ya quedó creada, se liga sola."))
        try:
            respuesta = siigo.crear_cotizacion(empresa, cuerpo, ya_usadas=ya_ligadas)
        except siigo.ErrorSiigo as error:
            if error.codigo == "timeout":
                _sin_confirmar[clave] = time.monotonic()
            raise
        _sin_confirmar.pop(clave, None)
        return respuesta
    finally:
        with _candado_subidas:
            _subiendo.discard(clave)


def _recordar_para_la_proxima(db: Session, apartado: Apartado, items: list[ApartadoItem], usuario: Usuario) -> None:
    """Se recuerda el producto de cada código (una vez por código, aunque se
    repita en varias líneas: gana la última), el vendedor de este usuario y
    los impuestos de este cliente. Es solo una ayuda: si falla, la cotización
    se guarda igual."""
    empresa = apartado.empresa
    productos = {clave_de_linea(item).strip().upper(): item.siigo_producto for item in items if not item.siigo_incluido}
    try:
        with db.begin_nested():
            for clave, producto in productos.items():
                recordar(db, empresa, TIPO_PRODUCTO, clave, producto, "", usuario)
            recordar(db, empresa, TIPO_VENDEDOR, usuario.correo, str(apartado.siigo_vendedor), "", usuario)
            if apartado.siigo_centro_costo:
                recordar(db, empresa, TIPO_CENTRO_COSTO, usuario.correo, str(apartado.siigo_centro_costo), "", usuario)
            recordar(db, empresa, TIPO_CLIENTE, apartado.cliente_identificacion,
                     ",".join(n for n, si in (("iva", apartado.siigo_iva), ("retefuente", apartado.siigo_retefuente)) if si),
                     apartado.cliente, usuario)
    except Exception:  # noqa: BLE001 - la cotización no se cae por la ayuda
        logger.exception("Siigo: no se pudo recordar lo de la cotización %s para la próxima.", apartado.id)


def guardar_o_deshacer_en_siigo(db: Session, apartado: Apartado, siigo_id_antes: str) -> None:
    """Hace commit. Si falla y la cotización se acaba de crear en Siigo (su id
    cambió), se borra allá: que no quede en Siigo una que el programa no tiene."""
    nueva = apartado.siigo_id if apartado.siigo_id and apartado.siigo_id != siigo_id_antes else ""
    if nueva in db.info.get("siigo_enlazadas", ()):
        nueva = ""  # la hicieron a mano allá: solo se enlazó, no se borra
    empresa = apartado.empresa
    try:
        db.commit()
    except Exception:
        db.rollback()
        if nueva:
            try:
                siigo.borrar_cotizacion(empresa, nueva)
            except siigo.ErrorSiigo as error:
                logger.error("Siigo: la cotización %s quedó en Siigo sin guardarse en el programa y no se pudo borrar: %s",
                             nueva, error)
        raise


def enlazar_con_la_de_siigo(db: Session, apartado: Apartado, numero: str) -> dict:
    """La cotización quedó pendiente (Siigo no la recibió) y la hicieron a mano
    en Siigo: se enlaza con esa, SIN crear nada allá. Toma su número
    (PEND-146 -> 4140). Devuelve lo que dice Siigo. No hace commit."""
    from app.services import apartados as srv

    if apartado.siigo_id:
        raise HTTPException(status_code=400, detail=f"Esta cotización ya está enlazada con {apartado.siigo_numero} de Siigo.")
    partes = partes_de_la_cotizacion(db, apartado) or [apartado]
    try:
        encontrada = siigo.buscar_cotizacion(apartado.empresa, numero)
    except siigo.ErrorSiigo as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    if encontrada is None:
        raise HTTPException(status_code=404, detail=f"No encuentro la cotización {numero} en el Siigo de {EMPRESAS_CONOCIDAS[apartado.empresa]}.")
    # Una anulada no cuenta: ej. la 4150 hecha aparte, anulada para separarla
    # bien de la 4009, deja libre su cotización de Siigo.
    otra = db.query(Apartado).filter(Apartado.siigo_id == encontrada["id"], Apartado.id.notin_([p.id for p in partes]),
                                     Apartado.estado != EstadoApartado.CANCELADO).first()
    if otra is not None:
        raise HTTPException(status_code=400, detail=f"{encontrada['numero']} de Siigo ya está enlazada con la cotización {otra.numero_cotizacion}.")
    nit = re.sub(r"[^0-9A-Za-z]", "", apartado.cliente_identificacion or "")
    if nit and encontrada["cliente_identificacion"] and nit != re.sub(r"[^0-9A-Za-z]", "", encontrada["cliente_identificacion"]):
        raise HTTPException(status_code=400, detail=(
            f"{encontrada['numero']} de Siigo es de otro cliente ({encontrada['cliente'] or encontrada['cliente_identificacion']}), "
            f"no del NIT/cédula {apartado.cliente_identificacion}. Revisa el número."))
    consecutivo = encontrada["consecutivo"] or encontrada["numero"]
    srv.exigir_numero_libre_en_la_empresa(db, consecutivo, apartado.empresa, excepto=[p.id for p in partes])
    ahora = datetime.now(timezone.utc)
    for parte in partes:
        parte.siigo_id, parte.siigo_numero, parte.siigo_total = encontrada["id"], encontrada["numero"], encontrada["total"]
        parte.fecha_siigo, parte.numero_cotizacion = ahora, consecutivo
        parte.siigo_pendiente, parte.siigo_error = False, ""
    return encontrada


def hecha_a_mano(partes: list[Apartado]) -> str:
    """El número de Siigo que escribieron al crearla ("ya está en Siigo con el
    número 4330") mientras no se haya enlazado; "" si no."""
    if any(p.siigo_id for p in partes):
        return ""
    return next((p.siigo_numero for p in partes if p.siigo_pendiente and p.siigo_numero), "")


def _enlazar_la_hecha_a_mano(db: Session, apartado: Apartado, partes: list[Apartado], numero: str) -> str:
    """Nunca se crea otra en Siigo: se enlaza con la que hicieron a mano. Si
    Siigo no responde, sigue pendiente con el motivo. No hace commit."""
    try:
        encontrada = enlazar_con_la_de_siigo(db, apartado, numero)
        db.info.setdefault("siigo_enlazadas", set()).add(encontrada["id"])
        motivo = ""
    except HTTPException as error:
        motivo = f"Ya está en Siigo como {numero}: falta enlazarla. {error.detail}"
    for parte in partes:
        parte.siigo_pendiente, parte.siigo_error = bool(motivo), motivo
    db.flush()
    return motivo


def sincronizar(db: Session, apartado: Apartado, usuario: Usuario) -> str:
    """Pasa la cotización a Siigo (la crea o la actualiza). Si Siigo falla, la
    cotización queda guardada en el programa marcada "pendiente de Siigo" con
    el motivo, para volver a intentarlo. Devuelve ese motivo ("" si quedó bien).
    La que se crea en Siigo toma su número (la provisional "PEND-..." lo
    cambia). No hace commit."""
    from app.services import apartados as srv

    db.flush()
    db.expire_all()
    apartado = db.get(Apartado, apartado.id)
    partes = partes_de_la_cotizacion(db, apartado) or [apartado]
    a_mano = hecha_a_mano(partes)
    if a_mano:
        return _enlazar_la_hecha_a_mano(db, apartado, partes, a_mano)
    try:
        partes, respuesta, creada = _enviar(db, apartado, usuario)
        if creada:
            numero = str(respuesta.get("number") or "").strip()
            try:
                if not numero:
                    raise HTTPException(status_code=502, detail="Siigo creó la cotización pero no devolvió su número.")
                srv.exigir_numero_libre_en_la_empresa(db, numero, apartado.empresa, excepto=[p.id for p in partes])
            except HTTPException:
                # Para no dejar en Siigo una cotización que el programa no tiene ligada.
                try:
                    siigo.borrar_cotizacion(apartado.empresa, respuesta["id"])
                except siigo.ErrorSiigo:
                    pass
                for parte in partes:
                    parte.siigo_id, parte.siigo_numero, parte.siigo_total, parte.fecha_siigo = "", "", None, None
                raise
            for parte in partes:
                parte.numero_cotizacion = numero
        motivo = ""
    except HTTPException as error:
        motivo = str(error.detail)
    for parte in partes:
        parte.siigo_pendiente, parte.siigo_error = bool(motivo), motivo
    db.flush()
    return motivo
