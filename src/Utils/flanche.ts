// Desarrollo del flanche o del caballete (ancho de la lámina en cm). Va escrito
// en la descripción («FLANCHES DESARROLLO 24 DE 3 MTS AZUL»): de ahí lo leen
// Siigo (kilos), la lista de precios y los cortes (caballete de desarrollo 60
// = 2 por corte; ver backend seccionados.secciones_de). Mismo patrón que
// DESARROLLO_EN_TEXTO del backend.
const DESARROLLO = /\bDES(?:ARROLLO)?\.?\s*(\d+(?:[.,]\d+)?)/i;

/** Botones de cada tipo; el flanche además deja escribir otro. */
export const DESARROLLOS: Record<string, { opciones: string[]; otro: boolean }> = {
  flanche: { opciones: ["24", "30"], otro: true },
  caballete: { opciones: ["40", "60"], otro: false },
};
/** Caballete: piezas por corte según el desarrollo (40 = 3, 60 = 2). */
export const SECCIONES_CABALLETE_POR_DESARROLLO: Record<number, number> = { 40: 3, 60: 2 };

export function desarrolloEnTexto(texto: string | null | undefined): string {
  const m = DESARROLLO.exec(texto || "");
  return m ? m[1].replace(",", ".") : "";
}

/** FC24A50170,27 / 2FC30... -> "24" / "30"; "" si el código no lo dice. */
export function desarrolloDeCodigo(codigo: string | null | undefined): string {
  const m = /^2?FC(\d+)/i.exec((codigo || "").trim());
  return m ? m[1] : "";
}

/** La descripción con «DESARROLLO n» (reemplaza el que tenga, o lo pone después de FLANCHE/CABALLETE). */
export function conDesarrollo(descripcion: string, desarrollo: string, tipo = "flanche"): string {
  const texto = descripcion || "";
  const d = desarrollo.trim();
  if (!d) return texto.replace(DESARROLLO, "").replace(/\s{2,}/g, " ").trim();
  if (DESARROLLO.test(texto)) return texto.replace(DESARROLLO, `DESARROLLO ${d}`);
  const pieza = /\b(FLANCHES?|CABALLETES?)\b/i.exec(texto);
  if (pieza) {
    const fin = pieza.index + pieza[0].length;
    return `${texto.slice(0, fin)} DESARROLLO ${d}${texto.slice(fin)}`;
  }
  return `${tipo.toUpperCase()} DESARROLLO ${d} ${texto}`.trim();
}

/** "flanche" / "caballete" si la línea pide el desarrollo; "" si no.
 *  Flanche: por fabricar y de stock. Caballete: solo por fabricar (el de stock lo dice su código). */
export function tipoConDesarrollo(item: { modalidad: string; tipoProducto?: string; productoFamilia?: string }): string {
  if (item.modalidad === "por_rollo" && (item.tipoProducto === "flanche" || item.tipoProducto === "caballete")) return item.tipoProducto;
  if (item.modalidad === "por_stock" && (item.productoFamilia || "").trim().toUpperCase() === "FLANCHES") return "flanche";
  return "";
}

/** Qué falta o no cuadra del desarrollo de una línea ("" = bien). */
export function problemaDesarrollo(item: { modalidad: string; tipoProducto?: string; productoFamilia?: string;
  productoCodigo?: string; descripcion: string }): string {
  const tipo = tipoConDesarrollo(item);
  if (!tipo) return "";
  const d = desarrolloEnTexto(item.descripcion);
  if (tipo === "caballete") {
    return SECCIONES_CABALLETE_POR_DESARROLLO[Number(d)] ? "" : "elige el desarrollo del caballete (40 o 60).";
  }
  if (!(Number(d) > 0)) return "escribe el desarrollo del flanche (24, 30...).";
  const delCodigo = item.modalidad === "por_stock" ? desarrolloDeCodigo(item.productoCodigo) : "";
  if (delCodigo && Number(delCodigo) !== Number(d)) {
    return `el ${item.productoCodigo} es un flanche desarrollo ${delCodigo}. Para desarrollo ${d} escoge ese código.`;
  }
  return "";
}
