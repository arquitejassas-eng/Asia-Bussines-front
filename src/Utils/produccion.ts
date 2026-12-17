import { modeloEnDescripcion } from "./teja";
import { desarrolloEnTexto, SECCIONES_CABALLETE_POR_DESARROLLO } from "./flanche";
/** Regla física de los productos "seccionados": el ancho del rollo se
 * divide siempre en N partes iguales según el tipo, así que cada corte
 * produce SIEMPRE esas N unidades. Un solo lugar (reutilizado por el
 * controlador de Producción y por Inventario) define cuántas secciones
 * tiene cada tipo — agregar un producto nuevo de esta misma familia física
 * es sumar una entrada aquí, no repetir el número por toda la app. Debe
 * coincidir exactamente con SECCIONES_POR_TIPO_PRODUCTO del backend
 * (app/services/produccion.py). */
export const SECCIONES_POR_TIPO_PRODUCTO: Record<string, number> = { caballete: 3, flanche: 5 };
/** Piezas por corte de una línea: el caballete de desarrollo 60 sale de 2 (backend seccionados.secciones_de). */
export function seccionesDe(tipoProducto: string | null | undefined, descripcion?: string | null): number | undefined {
  const secciones = SECCIONES_POR_TIPO_PRODUCTO[tipoProducto || ""];
  if (secciones && tipoProducto === "caballete") {
    const desarrollo = Number(desarrolloEnTexto(descripcion));
    if (desarrollo) return SECCIONES_CABALLETE_POR_DESARROLLO[Math.round(desarrollo)] ?? secciones;
  }
  return secciones;
}
/** La teja COLONIAL gasta un 6 % más de lámina que su medida, sin importar
 * calibre ni lámina (backend seccionados.FACTOR_COLONIAL). En Siigo va la medida. */
export const FACTOR_COLONIAL = 1.06;
/** Más tejas de stock que estas, de un rollo en una cotización: la observación es obligatoria (igual que el backend). */
export const MAX_TEJAS_STOCK_SIN_OBSERVACION = 10;
export function esColonial(descripcion: string | null | undefined) {
  return modeloEnDescripcion(descripcion) === "COLONIAL";
}
/** Cuánta lámina gasta cada metro de una línea de cotización: 1,06 en teja
 * COLONIAL (según su descripción, igual que al apartar), 1 en lo demás. Toda
 * cuenta de metros de una línea de teja en Producción debe pasar por aquí. */
export function factorLaminaDeLinea(linea: { tipoProducto?: string | null; descripcion?: string | null } | null | undefined) {
  return linea && !linea.tipoProducto && esColonial(linea.descripcion) ? FACTOR_COLONIAL : 1;
}
export const NOMBRE_POR_TIPO_PRODUCTO: Record<string, string> = { caballete: "caballete", flanche: "flanche" };

/** Metros de lámina que necesita una línea por rollo de la cotización (misma
 * regla que backend app/services/seccionados.py::metros_de_linea): teja =
 * cantidad × medida; caballete/flanche = cortes × medida, con cortes =
 * cantidad entre las secciones, hacia arriba (5 caballetes de 3 m = 2 cortes
 * = 6 m, y sobra 1). */
export function metrosDeLinea(cantidad: number, medida: number, tipoProducto = "", descripcion = ""): { metros: number; cortes: number; sobrantes: number } {
  const secciones = seccionesDe(tipoProducto, descripcion);
  if (!secciones) {
    // Teja COLONIAL: gasta 6 % más de lámina (60 × 3 m = 190,8 m). Igual que el backend.
    const factor = factorLaminaDeLinea({ tipoProducto, descripcion });
    return { metros: Math.round(cantidad * medida * factor * 100) / 100, cortes: 0, sobrantes: 0 };
  }
  const cortes = Math.ceil(Math.round((cantidad / secciones) * 1e6) / 1e6);
  return { metros: Math.round(cortes * medida * 100) / 100, cortes, sobrantes: cortes * secciones - cantidad };
}

type ApartadoItemPendiente = {
  id: number; modalidad: string; codigoInterno: string | null; descripcion: string;
  cantidad: number; medida: number | null; metrosPendientes: number | null; metrosRequeridos?: number | null;
  rolloId?: number | null; rolloReferencia?: string; stockDescontado?: boolean; tipoProducto?: string;
  empresaMaterial?: string; // "" = la de la cotización
};
type ApartadoParaProduccion = { id: number; numeroCotizacion: string; cliente: string; empresa?: string; items: ApartadoItemPendiente[] };
export type SolicitudProduccionPendiente = {
  ordenInterna?: boolean;
  // `empresa`: de la que sale el material de la línea; `empresaCotizacion`: la de la cotización.
  itemId: number; apartadoId: number; numeroCotizacion: string; cliente: string; empresa: string; empresaCotizacion: string;
  codigoInterno: string | null; descripcion: string; cantidad: number; medida: number | null; metrosPendientes: number;
  // Rollo completo: Planta no lo produce, solo lo alista y lo mueve.
  rolloCompleto?: boolean; rolloReferencia?: string;
  // "" = teja; "caballete" / "flanche": se corta a lo ancho del rollo.
  tipoProducto?: string;
  // Metros que apartó la línea (después de "Separar" no son cortes × medida).
  metrosRequeridos?: number | null;
};

/** Metros que vale cada unidad de una línea de caballete/flanche, igual que
 * el backend (produccion.py): lo que la línea apartó ÷ su cantidad. Después
 * de "Separar" los metros se reparten en proporción y ya no son cortes ×
 * medida; recalcularlos hacía que Planta viera más unidades de las que eran. */
export function metrosPorUnidadDeLinea(solicitud: SolicitudProduccionPendiente) {
  if (solicitud.metrosRequeridos && solicitud.cantidad) return solicitud.metrosRequeridos / solicitud.cantidad;
  return metrosDeLinea(solicitud.cantidad, solicitud.medida ?? 0, solicitud.tipoProducto ?? "", solicitud.descripcion).metros / solicitud.cantidad;
}

/** Ítems POR_ROLLO de apartados ya enviados a producción que todavía tienen
 * metros pendientes por producir -- explícito por `modalidad` (nunca por un
 * efecto colateral de que `metrosPendientes` sea `null` en los ítems
 * POR_STOCK). Compartido entre el panel de "Registrar Producción" y el
 * botón "Iniciar Producción" de Apartados, para no duplicar el criterio. */
export function calcularSolicitudesPendientes(apartados: ApartadoParaProduccion[]): SolicitudProduccionPendiente[] {
  // Las "pendientes por dar salida" ya salieron de la bodega: no se producen.
  return apartados.filter((ap) => !(ap as { salidaPendiente?: boolean }).salidaPendiente).flatMap((ap) =>
    ap.items
      // Un rollo completo también llega a Planta (lo alistan y lo mueven),
      // pero no se produce: su salida se registra después desde Apartados.
      .filter((it) => it.modalidad === "por_rollo" && (it.metrosPendientes ?? 0) > 0)
      .map((it) => ({
        // Empresa de la que sale el material de ESTA línea (Planta escoge sus rollos).
        itemId: it.id, apartadoId: ap.id, numeroCotizacion: ap.numeroCotizacion, cliente: ap.cliente,
        empresa: it.empresaMaterial || ap.empresa || "", empresaCotizacion: ap.empresa || "",
        codigoInterno: it.codigoInterno, descripcion: it.descripcion, cantidad: it.cantidad, medida: it.medida,
        metrosPendientes: it.metrosPendientes ?? 0,
        rolloCompleto: Boolean(it.rolloId), rolloReferencia: it.rolloReferencia || "",
        tipoProducto: it.tipoProducto || "",
        metrosRequeridos: it.metrosRequeridos ?? null,
        ordenInterna: Boolean((ap as { ordenInterna?: boolean }).ordenInterna),
      }))
  );
}

export type LineaParaAlistar = {
  itemId: number; apartadoId: number; numeroCotizacion: string; cliente: string; empresa: string; empresaCotizacion: string;
  descripcion: string; cantidad: number; stockDescontado: boolean; cortar: boolean;
  // Medida a la que se corta cada unidad (m), si la cotización la indicó.
  medidaCorte: number | null;
};

// "CORTE A 7 MTR", "CORTAR A LA MITAD"...: la línea de stock lleva un corte que hace Planta.
const PIDE_CORTE = /\bCORT(E|AR|ADA|ADAS|ADO|ADOS)\b/;
export function pideCorte(descripcion: string) {
  return PIDE_CORTE.test((descripcion || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase());
}

/** Líneas de stock (tornillos, capuchones, perfiles, tejas UPVC...) de las
 * cotizaciones enviadas a producción: Planta las alista con el pedido y hace
 * los cortes que digan. Las de stock ya descontado (cargadas del Excel) se
 * alistan igual; el stock solo se descuenta una vez. */
export function calcularStockParaAlistar(apartados: ApartadoParaProduccion[]): LineaParaAlistar[] {
  return apartados.filter((ap) => !(ap as { salidaPendiente?: boolean }).salidaPendiente).flatMap((ap) =>
    ap.items
      .filter((it) => it.modalidad === "por_stock")
      .map((it) => ({
        itemId: it.id, apartadoId: ap.id, numeroCotizacion: ap.numeroCotizacion, cliente: ap.cliente,
        empresa: it.empresaMaterial || ap.empresa || "", empresaCotizacion: ap.empresa || "",
        descripcion: it.descripcion, cantidad: it.cantidad, stockDescontado: Boolean(it.stockDescontado),
        cortar: Boolean(it.medida) || pideCorte(it.descripcion), medidaCorte: it.medida || null,
      }))
  );
}

/** Cotizaciones con trabajo para Planta: lámina por producir o stock por alistar. */
export function cotizacionesParaPlanta(apartados: ApartadoParaProduccion[]): Set<number> {
  return new Set([...calcularSolicitudesPendientes(apartados), ...calcularStockParaAlistar(apartados)].map((s) => s.apartadoId));
}

/** `ancho_rollo` (m) de un stock, dividido por el número de secciones que
 * le corresponde según su `tipoProducto` — o null si no aplica (tejas y
 * cualquier producto que no venga de un tipo seccionado). */
export function anchoPorSeccion(anchoRollo: number | null | undefined, tipoProducto: string) {
  const secciones = SECCIONES_POR_TIPO_PRODUCTO[tipoProducto];
  if (anchoRollo == null || !secciones) return null;
  return Math.round((anchoRollo / secciones) * 10000) / 10000;
}

type ProductoStockItem = {
  id: number | string; calidad?: string; motivoSegunda?: string;
  metrosPorUnidad?: number | null; stock: number; codigoRolloOrigen?: string; referencia?: string;
};
type RolloUtilizado = { identificadorRollo: string };
type ProduccionParaStock = {
  id: number | string; codigoUnico: string; fecha: string; responsable: string;
  productoFabricado: string; modelo: string; medidaProducto: string;
  codigoClasificacion: string; saldoCodigo: number;
  productosStock?: ProductoStockItem[]; rollosUtilizados?: RolloUtilizado[];
};

/** Cada unidad de stock adicional que generó una producción se muestra como
 * una fila aparte en el historial (Hoja de Vida / Producciones registradas),
 * nunca fusionada con la fila de la cotización real: mismo código de
 * producción que la fila de arriba, pero con Cotización = "STOCK" y
 * Cliente = "-", para que quede claro que esa unidad no salió con el
 * cliente de esa cotización, sino que quedó disponible en inventario. */
export function filasStockAdicional(prod: ProduccionParaStock) {
  if (!prod.productosStock || prod.productosStock.length === 0) return [];
  const referencia = (prod.rollosUtilizados || []).map((r) => r.identificadorRollo).join(", ");
  return prod.productosStock.map((item) => {
    // Genérico a propósito: no asume "teja" ni ningún otro producto — la
    // columna Producto/Modelo de la misma fila ya dice qué se fabricó.
    let observaciones = item.calidad === "segunda" ? "Segunda" : "Primera";
    if (item.calidad === "segunda" && item.motivoSegunda) observaciones += `: ${item.motivoSegunda}`;
    const metrosConsumidos = item.metrosPorUnidad != null
      ? Math.round(item.stock * item.metrosPorUnidad * 100) / 100
      : null;
    return {
      key: `${prod.id}-stock-${item.id}`,
      codigoProduccion: prod.codigoUnico,
      cotizacion: "STOCK",
      cliente: "-",
      fecha: prod.fecha,
      responsable: prod.responsable,
      productoFabricado: prod.productoFabricado,
      // Tejas: cada línea de stock puede ser de otro modelo.
      modelo: item.referencia || prod.modelo,
      medida: prod.medidaProducto,
      cantidad: item.stock,
      codigoClasificacion: prod.codigoClasificacion,
      referencia,
      metrosConsumidos,
      saldoRestante: prod.saldoCodigo,
      codigoRolloOrigen: item.codigoRolloOrigen,
      observaciones,
    };
  });
}
