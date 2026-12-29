type ValorApi = string | number | boolean | null | undefined;
type RegistroApi = Record<string, unknown>;
type BodegasPorId = Record<number, string>;

const numero = (valor: unknown) => Number(valor);
const texto = (valor: unknown) => typeof valor === "string" ? valor : "";
// bodega_id es null para el material de Admin Inventario (sin repartir a
// ninguna sede) — numero(null) daría 0, que se confundiría con un id real.
const numeroOpcional = (valor: unknown) => valor == null ? null : Number(valor);

export function usuarioDesdeApi(u: RegistroApi) {
  return { id: numero(u.id), correo: texto(u.correo), rol: texto(u.rol),
    bodegaId: numeroOpcional(u.bodega_id), activo: Boolean(u.activo),
    bodegasExtraIds: Array.isArray(u.bodegas_extra_ids) ? (u.bodegas_extra_ids as unknown[]).map(numero) : [],
    permisos: Array.isArray(u.permisos) ? (u.permisos as unknown[]).map(texto) : [] };
}

export function productoDesdeApi(p: RegistroApi) {
  return { id: numero(p.id), bodegaId: numeroOpcional(p.bodega_id), codigoImportacion: texto(p.codigo_importacion),
    codigo: texto(p.codigo), referencia: texto(p.referencia), descripcion: texto(p.descripcion), familia: texto(p.familia), calibre: texto(p.calibre),
    // "AR", "ABG" o "" (sin empresa): el mismo código puede ser de las dos.
    empresa: texto(p.empresa),
    entrada: numero(p.entrada), stock: numero(p.stock), stockMinimo: numeroOpcional(p.stock_minimo), stockSegunda: numero(p.stock_segunda),
    pesoNeto: p.peso_neto == null ? null : numero(p.peso_neto), rolloId: p.rollo_id == null ? null : numero(p.rollo_id),
    identificadorRollo: texto(p.identificador_rollo),
    estadoRollo: texto(p.estado_rollo), pesoActualKg: p.peso_actual_kg == null ? null : numero(p.peso_actual_kg),
    // Solo poblados para el stock adicional que genera Producción — ver
    // Producto.color/ral/calidad/... en el backend.
    color: texto(p.color), ral: texto(p.ral), calidad: p.calidad == null ? null : texto(p.calidad),
    motivoSegunda: texto(p.motivo_segunda), metrosPorUnidad: p.metros_por_unidad == null ? null : numero(p.metros_por_unidad),
    produccionId: p.produccion_id == null ? null : numero(p.produccion_id), fechaProduccion: texto(p.fecha_produccion),
    codigoRolloOrigen: texto(p.codigo_rollo_origen), anchoRollo: p.ancho_rollo == null ? null : numero(p.ancho_rollo),
    tipoProducto: texto(p.tipo_producto) };
}

export function movimientoDesdeApi(m: RegistroApi) {
  return { id: numero(m.id), fecha: texto(m.fecha), tipo: texto(m.tipo), motivo: texto(m.motivo),
    productoCodigo: texto(m.producto_codigo), productoDescripcion: texto(m.producto_descripcion),
    rolloId: m.rollo_id == null ? null : numero(m.rollo_id), identificadorRollo: texto(m.identificador_rollo),
    // El rollo del movimiento o, en el stock de una producción, los que usó.
    referencia: texto(m.identificador_rollo) || texto(m.rollos_produccion),
    bodegaOrigenId: numero(m.bodega_origen_id), bodegaDestinoId: numero(m.bodega_destino_id),
    // Unidades de segunda: se ve en todas las listas, el kardex y los Excel.
    cantidad: numero(m.cantidad), usuario: texto(m.usuario), deSegunda: Boolean(m.de_segunda),
    observaciones: (m.de_segunda ? "DE SEGUNDA. " : "") + texto(m.observaciones),
    cotizacion: texto(m.cotizacion), cotizacionProduccion: texto(m.cotizacion_produccion),
    // Stock que dejó una producción: qué cotización se estaba fabricando.
    cotizacionTexto: texto(m.cotizacion) + (texto(m.cotizacion_produccion) ? ` (fabricando ${texto(m.cotizacion_produccion)})` : ""),
    empresaExterna: texto(m.empresa_externa),
    // Kardex: lo que quedó en cada bodega del movimiento justo después de él.
    saldo: Object.fromEntries(Object.entries((m.saldo as Record<string, unknown>) || {}).map(([b, v]) => [b, numero(v)])) as Record<string, number> };
}

export function solicitudDesdeApi(s: RegistroApi, bodegasPorId: BodegasPorId = {}) {
  const solicitanteId = numero(s.bodega_solicitante_id);
  const propietariaId = numero(s.bodega_propietaria_id);
  return { id: numero(s.id), fecha: texto(s.fecha), estado: texto(s.estado), tipoOperacion: texto(s.tipo_operacion),
    cantidad: numero(s.cantidad), productoCodigo: texto(s.producto_codigo), productoDescripcion: texto(s.producto_descripcion),
    rolloId: s.rollo_id == null ? null : numero(s.rollo_id),
    bodegaSolicitanteId: solicitanteId, bodegaSolicitanteNombre: bodegasPorId[solicitanteId] || "",
    bodegaPropietariaId: propietariaId, bodegaPropietariaNombre: bodegasPorId[propietariaId] || "",
    solicitadoPor: texto(s.solicitado_por), observaciones: texto(s.observaciones),
    numeroCotizacion: texto(s.numero_cotizacion),
    fechaAceptada: s.fecha_aceptada == null ? null : texto(s.fecha_aceptada),
    fechaDespachada: s.fecha_despachada == null ? null : texto(s.fecha_despachada),
    fechaRecibida: s.fecha_recibida == null ? null : texto(s.fecha_recibida) };
}

export function rolloDesdeApi(r: RegistroApi) {
  const historial = Array.isArray(r.historial_consumos) ? r.historial_consumos : [];
  return { id: numero(r.id), bodegaId: numeroOpcional(r.bodega_id), codigoInterno: texto(r.codigo_interno),
    identificadorRollo: texto(r.identificador_rollo), codigoProveedor: texto(r.codigo_proveedor), empresa: texto(r.empresa),
    descripcion: texto(r.descripcion), familia: texto(r.familia), colorMaterial: texto(r.color_material),
    calibre: numero(r.calibre), anchoMaterial: numero(r.ancho_material), pesoNeto: r.peso_neto == null ? null : numero(r.peso_neto),
    pesoActualToneladas: r.peso_actual_toneladas == null ? null : numero(r.peso_actual_toneladas),
    metrosPorPeso: r.metros_por_peso == null ? null : numero(r.metros_por_peso),
    mermaMetros: r.merma_metros == null ? null : numero(r.merma_metros),
    sobranteMetros: r.sobrante_metros == null ? null : numero(r.sobrante_metros),
    fechaMerma: r.fecha_merma == null ? null : texto(r.fecha_merma),
    mermaRevision: texto(r.merma_revision),
    vendidoEn: r.vendido_en == null ? null : texto(r.vendido_en),
    metrosProveedor: numero(r.metros_proveedor), metrosCalculados: numero(r.metros_calculados),
    metrosDisponibles: numero(r.metros_disponibles), metrosConsumidos: numero(r.metros_consumidos),
    fechaIngreso: texto(r.fecha_ingreso), estado: texto(r.estado), observaciones: texto(r.observaciones), nota: texto(r.nota),
    proveedor: texto(r.proveedor), lote: texto(r.lote),
    // Material de un cliente para su fabricación (maquila): la cotización de la que es.
    maquilaApartadoId: r.maquila_apartado_id == null ? null : numero(r.maquila_apartado_id),
    historialConsumos: historial.map((h) => ({
      fecha: texto(h.fecha), cantidad: numero(h.cantidad), usuario: texto(h.usuario), observaciones: texto(h.observaciones),
    })) };
}

// Bodegas donde hay libre de lo que se aparta (para "Despachar desde ...").
function otrasBodegasDesdeApi(lista: unknown) {
  return (Array.isArray(lista) ? lista : []).map((o: RegistroApi) => ({
    bodegaId: numero(o.bodega_id), bodega: texto(o.bodega), cantidad: numero(o.cantidad),
  }));
}

// En la misma bodega hay libre de la otra empresa (para "Usar material de ...").
function otrasEmpresasDesdeApi(lista: unknown) {
  return (Array.isArray(lista) ? lista : []).map((o: RegistroApi) => ({
    empresa: texto(o.empresa), cantidad: numero(o.cantidad), total: numero(o.total || 0),
  }));
}

export function disponibilidadCodigoDesdeApi(d: RegistroApi) {
  return { codigoInterno: texto(d.codigo_interno), familia: texto(d.familia), colorMaterial: texto(d.color_material),
    calibre: numero(d.calibre), cantidadRollos: numero(d.cantidad_rollos), metrosDisponibles: numero(d.metros_disponibles),
    metrosReservados: numero(d.metros_reservados), metrosConsumidos: numero(d.metros_consumidos),
    metrosEnCamino: numero(d.metros_en_camino || 0), metrosPorRepartir: numero(d.metros_por_repartir || 0),
    metrosEsperando: numero(d.metros_esperando || 0), metrosParaApartar: numero(d.metros_para_apartar || 0),
    disponibleEmpresa: d.disponible_empresa == null ? null : numero(d.disponible_empresa),
    otrasBodegas: otrasBodegasDesdeApi(d.otras_bodegas), otrasEmpresas: otrasEmpresasDesdeApi(d.otras_empresas) };
}

export function reservaCodigoDesdeApi(r: RegistroApi) {
  return { codigoInterno: texto(r.codigo_interno), metrosReservados: numero(r.metros_reservados) };
}

// Análogo a `disponibilidadCodigoDesdeApi`, pero para un Producto de stock
// (ver GET /apartados/disponibilidad-producto).
export function disponibilidadProductoDesdeApi(d: RegistroApi) {
  return { productoId: numero(d.producto_id), codigo: texto(d.codigo), descripcion: texto(d.descripcion),
    stock: numero(d.stock), cantidadReservada: numero(d.cantidad_reservada), cantidadDisponible: numero(d.cantidad_disponible),
    // En toda la empresa (todas las bodegas menos San Gil) y dónde hay fuera de esta.
    disponibleEmpresa: d.disponible_empresa == null ? null : numero(d.disponible_empresa), enOtrasBodegas: texto(d.en_otras_bodegas),
    otrasBodegas: otrasBodegasDesdeApi(d.otras_bodegas), otrasEmpresas: otrasEmpresasDesdeApi(d.otras_empresas) };
}

export function apartadoItemDesdeApi(i: RegistroApi) {
  return { id: numero(i.id), orden: i.orden == null ? null : numero(i.orden), modalidad: texto(i.modalidad) || "por_rollo",
    codigoInterno: i.codigo_interno == null ? null : texto(i.codigo_interno), descripcion: texto(i.descripcion),
    cantidad: numero(i.cantidad), medida: i.medida == null ? null : numero(i.medida),
    metrosRequeridos: i.metros_requeridos == null ? null : numero(i.metros_requeridos),
    metrosConsumidos: numero(i.metros_consumidos),
    productoId: i.producto_id == null ? null : numero(i.producto_id), stockDescontado: Boolean(i.stock_descontado),
    metrosPendientes: i.metros_pendientes == null ? null : numero(i.metros_pendientes),
    tieneProduccionRegistrada: Boolean(i.tiene_produccion_registrada),
    rolloId: i.rollo_id == null ? null : numero(i.rollo_id), rolloReferencia: texto(i.rollo_referencia),
    // Solo por stock: el producto que se apartó (código y nombre).
    productoCodigo: texto(i.producto_codigo), productoDescripcion: texto(i.producto_descripcion),
    // Producto de stock de lámina: largo de cada pieza (para decir los metros) y su tipo.
    productoMetrosPorUnidad: i.producto_metros_por_unidad == null ? null : numero(i.producto_metros_por_unidad),
    productoTipo: texto(i.producto_tipo), productoCalibre: texto(i.producto_calibre), productoFamilia: texto(i.producto_familia),
    // Solo por rollo: "" = teja; "caballete" / "flanche" (apartan cortes × medida).
    tipoProducto: texto(i.tipo_producto),
    // Empresa del material de la línea cuando no es la de la cotización ("" = la misma).
    empresaMaterial: texto(i.empresa_material),
    // Stock que el sistema no tenía pero sí estaba en la bodega (se apartó igual).
    hayFisico: Boolean(i.hay_fisico), deSegunda: Boolean(i.de_segunda), productoSegunda: numero(i.producto_segunda),
    // Orden interna, lámina lisa: en qué se convierte, en qué bodega y cuántas van.
    convertirEn: texto(i.convertir_en), bodegaConversionId: i.bodega_conversion_id == null ? null : numero(i.bodega_conversion_id),
    laminasConvertidas: numero(i.laminas_convertidas || 0),
    // Siigo: precio por unidad de Siigo, cantidad en esa unidad y producto de Siigo.
    precio: i.precio == null ? null : numero(i.precio),
    siigoCantidad: i.siigo_cantidad == null ? null : numero(i.siigo_cantidad), siigoProducto: texto(i.siigo_producto),
    // Va incluida en otra línea de Siigo (capuchón con su tornillo): no sube.
    siigoIncluido: Boolean(i.siigo_incluido),
    producidaEnNombre: String(i.producida_en_nombre || ""), enCamino: Boolean(i.en_camino) };
}

const numeroONulo = (valor: unknown) => (valor == null ? null : numero(valor));

export type MaterialCliente = {
  rollos: { id: number; referencia: string; codigo: string; metrosRecibidos: number; kilosRecibidos: number | null;
    metrosUsados: number; metrosDevueltos: number; metrosQuedan: number; estado: string }[];
  metrosRecibidos: number; metrosUsados: number; metrosDevueltos: number; metrosQuedan: number; metrosMerma: number;
  kilosRecibidos: number | null; kilosUsados: number | null; kilosDevueltos: number | null; kilosQuedan: number | null; kilosMerma: number | null;
  faltan: string[];
};

function materialClienteDesdeApi(m: RegistroApi | null | undefined): MaterialCliente | null {
  if (!m) return null;
  return {
    rollos: (Array.isArray(m.rollos) ? m.rollos : []).map((r: RegistroApi) => ({
      id: numero(r.id), referencia: texto(r.referencia), codigo: texto(r.codigo), metrosRecibidos: numero(r.metros_recibidos),
      kilosRecibidos: numeroONulo(r.kilos_recibidos), metrosUsados: numero(r.metros_usados), metrosDevueltos: numero(r.metros_devueltos),
      metrosQuedan: numero(r.metros_quedan), estado: texto(r.estado),
    })),
    metrosRecibidos: numero(m.metros_recibidos), metrosUsados: numero(m.metros_usados), metrosDevueltos: numero(m.metros_devueltos),
    metrosQuedan: numero(m.metros_quedan), metrosMerma: numero(m.metros_merma),
    kilosRecibidos: numeroONulo(m.kilos_recibidos), kilosUsados: numeroONulo(m.kilos_usados), kilosDevueltos: numeroONulo(m.kilos_devueltos),
    kilosQuedan: numeroONulo(m.kilos_quedan), kilosMerma: numeroONulo(m.kilos_merma),
    faltan: Array.isArray(m.faltan) ? m.faltan.map(texto) : [],
  };
}

export function apartadoDesdeApi(a: RegistroApi) {
  const items = Array.isArray(a.items) ? a.items : [];
  return { id: numero(a.id), bodegaId: numero(a.bodega_id), bodegaNombre: texto(a.bodega_nombre), numeroCotizacion: texto(a.numero_cotizacion), empresa: texto(a.empresa),
    // Ya salió pero falta saber de qué rollo (REFERENCIA "SI" en el Excel).
    salidaPendiente: Boolean(a.salida_pendiente),
    // Orden de producción interna de Admin Inventario (para stock, sin cliente).
    ordenInterna: Boolean(a.orden_interna), trasladoA: texto(a.traslado_a),
    // Fabricación con material del cliente: sus rollos y el cuadre (ver backend services/maquila.py).
    maquila: Boolean(a.maquila), materialCliente: materialClienteDesdeApi(a.material_cliente as RegistroApi | null),
    cliente: texto(a.cliente), creadoPor: texto(a.creado_por), fechaCreacion: texto(a.fecha_creacion),
    estado: texto(a.estado), enviadoAProduccionPor: texto(a.enviado_a_produccion_por),
    fechaEnviadoAProduccion: a.fecha_enviado_a_produccion == null ? null : texto(a.fecha_enviado_a_produccion),
    aprobadaPor: texto(a.aprobada_por), aprobadaEn: a.aprobada_en == null ? null : texto(a.aprobada_en),
    despachoAutorizadoPor: texto(a.despacho_autorizado_por),
    despachoAutorizadoEn: a.despacho_autorizado_en == null ? null : texto(a.despacho_autorizado_en),
    canceladoPor: texto(a.cancelado_por), fechaCancelado: a.fecha_cancelado == null ? null : texto(a.fecha_cancelado),
    fechaEntregado: a.fecha_entregado == null ? null : texto(a.fecha_entregado), observaciones: texto(a.observaciones),
    stockSeparadoConfirmado: Boolean(a.stock_separado_confirmado), stockSeparadoPor: texto(a.stock_separado_por),
    stockSeparadoEn: a.stock_separado_en == null ? null : texto(a.stock_separado_en),
    // Lo que todavía no llega a la bodega (material en camino).
    faltantes: Array.isArray(a.faltantes) ? a.faltantes.map(texto) : [],
    // Todo lo que falta ya viene en camino: se puede enviar a producción.
    faltantesEnCamino: Boolean(a.faltantes_en_camino),
    // Otras partes activas de la misma cotización ("SANTANDER", "3811-AR (RICAURTE)").
    otrasPartes: Array.isArray(a.otras_partes) ? a.otras_partes.map(texto) : [],
    // Siigo: cédula/NIT del cliente y, si ya se subió, su número y total allá.
    clienteIdentificacion: texto(a.cliente_identificacion), siigoId: texto(a.siigo_id), siigoNumero: texto(a.siigo_numero),
    siigoTotal: a.siigo_total == null ? null : numero(a.siigo_total), siigoIva: a.siigo_iva == null ? true : Boolean(a.siigo_iva),
    tipoCliente: texto(a.tipo_cliente),
    siigoRetefuente: Boolean(a.siigo_retefuente), siigoVendedor: a.siigo_vendedor == null ? null : numero(a.siigo_vendedor),
    siigoCentroCosto: a.siigo_centro_costo == null ? null : numero(a.siigo_centro_costo),
    // Va a Siigo pero el último envío falló (y por qué): se vuelve a intentar desde la lista.
    siigoPendiente: Boolean(a.siigo_pendiente), siigoError: texto(a.siigo_error),
    // Lo producido aquí que se entrega en otra bodega ("" / "en_camino" / "recibido").
    envioEstado: texto(a.envio_estado), envioDestinoBodegaId: numeroOpcional(a.envio_destino_bodega_id),
    envioDestinoNombre: texto(a.envio_destino_nombre), envioOrigenNombre: texto(a.envio_origen_nombre),
    envioTransporta: texto(a.envio_transporta), envioEnviadoPor: texto(a.envio_enviado_por),
    envioFechaEnvio: a.envio_fecha_envio == null ? "" : texto(a.envio_fecha_envio),
    envioRecibidoPor: texto(a.envio_recibido_por), envioFechaRecibido: a.envio_fecha_recibido == null ? "" : texto(a.envio_fecha_recibido),
    items: items.map(apartadoItemDesdeApi) };
}

export function envioItemDesdeApi(i: RegistroApi) {
  return { id: numero(i.id), rolloId: i.rollo_id == null ? null : numero(i.rollo_id),
    productoCodigo: i.producto_codigo == null ? null : texto(i.producto_codigo),
    descripcion: texto(i.descripcion), cantidad: i.cantidad == null ? null : numero(i.cantidad) };
}

export function envioDesdeApi(e: RegistroApi, bodegasPorId: BodegasPorId = {}) {
  const items = Array.isArray(e.items) ? e.items : [];
  const bodegaDestinoId = numero(e.bodega_destino_id);
  return { id: numero(e.id), bodegaDestinoId, bodegaDestinoNombre: bodegasPorId[bodegaDestinoId] || "",
    estado: texto(e.estado), enviadoPor: texto(e.enviado_por), fechaEnvio: texto(e.fecha_envio),
    respondidoPor: texto(e.respondido_por),
    fechaRespuesta: e.fecha_respuesta == null ? null : texto(e.fecha_respuesta),
    observaciones: texto(e.observaciones), items: items.map(envioItemDesdeApi) };
}

export function alertaIaDesdeApi(a: RegistroApi) {
  return { id: numero(a.id), nivel: texto(a.nivel), tipo: texto(a.tipo), titulo: texto(a.titulo), mensaje: texto(a.mensaje),
    productoId: a.producto_id == null ? null : numero(a.producto_id), productoCodigo: texto(a.producto_codigo),
    productoDescripcion: texto(a.producto_descripcion), fecha: texto(a.fecha) };
}

export function prediccionStockDesdeApi(p: RegistroApi) {
  return { productoId: numero(p.producto_id), productoCodigo: texto(p.producto_codigo), productoDescripcion: texto(p.producto_descripcion),
    stockActual: numero(p.stock_actual), diasEstimadosAgotamiento: p.dias_estimados_agotamiento == null ? null : numero(p.dias_estimados_agotamiento),
    cantidadSugeridaReabastecer: p.cantidad_sugerida_reabastecer == null ? null : numero(p.cantidad_sugerida_reabastecer),
    confianza: p.confianza == null ? null : numero(p.confianza), nota: texto(p.nota) };
}

export function prediccionNegocioDesdeApi(p: RegistroApi) {
  return { periodo: texto(p.periodo), tendencia: texto(p.tendencia), resumen: texto(p.resumen),
    factoresClave: Array.isArray(p.factores_clave) ? p.factores_clave.map(String) : [],
    recomendaciones: Array.isArray(p.recomendaciones) ? p.recomendaciones.map(String) : [] };
}

export function produccionDesdeApi(p: RegistroApi) {
  const rollos = Array.isArray(p.rollos_utilizados) ? p.rollos_utilizados : [];
  const productosStock = Array.isArray(p.productos_stock) ? p.productos_stock : [];
  return { id: numero(p.id), codigoUnico: texto(p.codigo_unico), cotizacion: texto(p.cotizacion), fecha: texto(p.fecha), usuario: texto(p.usuario),
    responsable: texto(p.responsable), bodegaId: numero(p.bodega_id), tipoProducto: texto(p.tipo_producto) || "teja", productoFabricado: texto(p.producto_fabricado),
    modelo: texto(p.modelo), medidaProducto: texto(p.medida_producto), cantidadProductos: numero(p.cantidad_productos),
    codigoClasificacion: texto(p.codigo_clasificacion), totalMetrosConsumidos: numero(p.total_metros_consumidos),
    saldoCodigo: numero(p.saldo_codigo), metrosExcedente: numero(p.metros_excedente), observaciones: texto(p.observaciones),
    apartadoItemId: p.apartado_item_id == null ? null : numero(p.apartado_item_id), clienteApartado: texto(p.cliente_apartado),
    rollosUtilizados: rollos.map((r) => ({ rolloId: numero(r.rollo_id), identificadorRollo: texto(r.identificador_rollo), metrosConsumidos: numero(r.metros_consumidos), kilosRollo: r.kilos_rollo == null ? null : numero(r.kilos_rollo) })),
    productosStock: productosStock.map((s) => ({
      id: numero(s.id), codigo: texto(s.codigo), descripcion: texto(s.descripcion), stock: numero(s.stock),
      calidad: texto(s.calidad), motivoSegunda: texto(s.motivo_segunda), color: texto(s.color), ral: texto(s.ral),
      calibre: texto(s.calibre), metrosPorUnidad: s.metros_por_unidad == null ? null : numero(s.metros_por_unidad),
      codigoRolloOrigen: texto(s.codigo_rollo_origen), anchoRollo: s.ancho_rollo == null ? null : numero(s.ancho_rollo),
      tipoProducto: texto(s.tipo_producto), referencia: texto(s.referencia),
    })) };
}
