// Desarrollo del flanche (ancho de la lámina en cm: 24, 30...). Va escrito en la
// descripción («FLANCHES DE 3 MTS DESARROLLO 24 AZUL»): de ahí lo leen Siigo
// (kilos) y la lista de precios. Mismo patrón que DESARROLLO_EN_TEXTO del backend.
const DESARROLLO = /\bDES(?:ARROLLO)?\.?\s*(\d+(?:[.,]\d+)?)/i;

export const DESARROLLOS_FLANCHE = ["24", "30"];

export function desarrolloEnTexto(texto: string | null | undefined): string {
  const m = DESARROLLO.exec(texto || "");
  return m ? m[1].replace(",", ".") : "";
}

/** FC24A50170,27 / 2FC30... -> "24" / "30"; "" si el código no lo dice. */
export function desarrolloDeCodigo(codigo: string | null | undefined): string {
  const m = /^2?FC(\d+)/i.exec((codigo || "").trim());
  return m ? m[1] : "";
}

/** La descripción con «DESARROLLO n» (reemplaza el que tenga, o lo pone después de FLANCHE). */
export function conDesarrollo(descripcion: string, desarrollo: string): string {
  const texto = descripcion || "";
  const d = desarrollo.trim();
  if (!d) return texto.replace(DESARROLLO, "").replace(/\s{2,}/g, " ").trim();
  if (DESARROLLO.test(texto)) return texto.replace(DESARROLLO, `DESARROLLO ${d}`);
  const flanche = /\bFLANCHES?\b/i.exec(texto);
  if (flanche) {
    const fin = flanche.index + flanche[0].length;
    return `${texto.slice(0, fin)} DESARROLLO ${d}${texto.slice(fin)}`;
  }
  return `FLANCHE DESARROLLO ${d} ${texto}`.trim();
}

export function esLineaFlanche(item: { modalidad: string; tipoProducto?: string; productoFamilia?: string }): boolean {
  return (item.modalidad === "por_rollo" && item.tipoProducto === "flanche")
    || (item.modalidad === "por_stock" && (item.productoFamilia || "").trim().toUpperCase() === "FLANCHES");
}

/** Qué falta o no cuadra del desarrollo de una línea de flanche ("" = bien). */
export function problemaDesarrollo(item: { modalidad: string; tipoProducto?: string; productoFamilia?: string;
  productoCodigo?: string; descripcion: string }): string {
  if (!esLineaFlanche(item)) return "";
  const d = desarrolloEnTexto(item.descripcion);
  if (!(Number(d) > 0)) return "escribe el desarrollo del flanche (24, 30...).";
  const delCodigo = item.modalidad === "por_stock" ? desarrolloDeCodigo(item.productoCodigo) : "";
  if (delCodigo && Number(delCodigo) !== Number(d)) {
    return `el ${item.productoCodigo} es un flanche desarrollo ${delCodigo}. Para desarrollo ${d} escoge ese código.`;
  }
  return "";
}
