// Lista de precios: qué categoría es una línea de la cotización y su precio
// mínimo por metro según el tipo de cliente. Misma regla que
// backend/app/services/precios.py (allá es la que bloquea al guardar).
import { modeloEnDescripcion } from "./teja";

export type PrecioLista = {
  id: number; categoria: string; calibre: string; espesor: number;
  precio_cliente_final: number | null; precio_mayorista: number | null; precio_exento: number | null;
  actualizado_por: string; fecha_actualizado: string | null;
};
export type TipoCliente = "" | "cliente_final" | "mayorista" | "exento";

export const TIPOS_CLIENTE: { valor: TipoCliente; etiqueta: string }[] = [
  { valor: "cliente_final", etiqueta: "Cliente final" },
  { valor: "mayorista", etiqueta: "Mayorista" },
  { valor: "exento", etiqueta: "Exento" },
];
const CAMPO: Record<string, keyof PrecioLista> = {
  cliente_final: "precio_cliente_final", mayorista: "precio_mayorista", exento: "precio_exento",
};
// Por redondeo del precio por kilo/centímetro: menos de un peso por metro no cuenta.
const TOLERANCIA = 1;

function sinTildes(texto: string | null | undefined) {
  return String(texto ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase();
}

export function espesorDeCodigo(codigo: string | null | undefined): number | null {
  const m = /,(\d+)$/.exec(String(codigo ?? "").trim());
  return m ? Number(`0.${m[1]}`) : null;
}

/** Solo lámina por producir de tipo teja (no rollo completo, caballete, flanche ni lámina lisa). */
export function categoriaDeLinea(linea: { modalidad: string; codigoInterno?: string | null; descripcion?: string | null;
  tipoProducto?: string | null; rolloId?: number | null }): string {
  if (linea.modalidad !== "por_rollo" || linea.rolloId || linea.tipoProducto) return "";
  const codigo = String(linea.codigoInterno ?? "").trim().toUpperCase();
  const texto = sinTildes(linea.descripcion);
  if (codigo.startsWith("MD")) {
    if (texto.includes("MANCHAD")) return "METALDECK MANCHADA";
    if (texto.includes("AZUL") && texto.includes("NEGRO")) return "METALDECK AZUL Y NEGRO";
    return "METALDECK NORMAL";
  }
  const modelo = modeloEnDescripcion(linea.descripcion);
  if (modelo === "COLONIAL") {
    const terracota = codigo.startsWith("LT") || texto.includes("TERRACOTA") || texto.includes("TEXTURIZ");
    return terracota ? "COLONIAL TERRACOTA TEXTURIZADO" : "COLONIAL";
  }
  // Sin modelo escrito (o con otro): se revisa como Arqui-Super-Master, para que no se escape sin revisar.
  return "TEJA ARQUI-SUPER-MASTER";
}

// UPVC (producto de stock): UT = teja / UC = caballete; la letra que sigue es el modelo.
const MODELO_UPVC: Record<string, string> = { A: "ARQUITECTONICA", S: "SUPERMIL", C: "COLONIAL", L: "LIMATESA" };
const CATEGORIAS_UPVC = ["UPVC TEJA SUPERMIL", "UPVC TEJA ARQUITECTONICA", "UPVC TEJA COLONIAL",
  "UPVC CABALLETE COLONIAL", "UPVC CABALLETE LIMATESA", "UPVC CABALLETE SUPERMIL"];

export function categoriaUpvc(codigo: string | null | undefined, descripcion: string | null | undefined): string {
  const c = String(codigo ?? "").trim().toUpperCase();
  const texto = sinTildes(descripcion);
  const m = /^U([TC])([ASCL])/.exec(c);
  let categoria = "";
  if (m) categoria = `UPVC ${m[1] === "T" ? "TEJA" : "CABALLETE"} ${MODELO_UPVC[m[2]]}`;
  else if (texto.includes("UPVC") && (texto.includes("TEJA") || texto.includes("CABALLETE"))) {
    const modelo = texto.includes("LIMAT") ? "LIMATESA" : modeloEnDescripcion(descripcion);
    categoria = `UPVC ${texto.includes("TEJA") ? "TEJA" : "CABALLETE"} ${modelo}`;
  }
  return CATEGORIAS_UPVC.includes(categoria) ? categoria : "";
}
/** "1,8mm" -> 1.8; sin número en el calibre, el del código "(2,0)". */
export function espesorMm(calibre: string | null | undefined, codigo: string | null | undefined): number | null {
  for (const texto of [calibre ?? "", /\(([\d,]+)\)/.exec(codigo ?? "")?.[1] ?? ""]) {
    const m = /(\d+(?:[.,]\d+)?)/.exec(texto);
    if (m) return Number(m[1].replace(",", "."));
  }
  return null;
}
// Un largo que termina en ,05 es una teja de metro entero con 5 cm de fábrica que
// no se cobran (3,05 es de 3; 4,05 es de 4). Los demás tal cual (3,72).
function largoQueSeCobra(largo: number) {
  const centimetros = Math.round(largo * 100);
  return centimetros % 100 === 5 ? (centimetros - 5) / 100 : largo;
}
function largoUpvc(medida: number, metrosPorUnidad: number | null | undefined, codigo: string, categoria: string): number | null {
  if (medida > 0) return medida;
  if (metrosPorUnidad) return largoQueSeCobra(metrosPorUnidad);
  const m = /-(\d+(?:,\d+)?)/.exec(codigo);
  if (m) return largoQueSeCobra(Number(m[1].replace(",", ".")));
  return categoria.includes("CABALLETE") ? 1 : null;
}

type LineaParaRevisar = Parameters<typeof categoriaDeLinea>[0] & {
  cantidad: string | number; medida: string | number | null;
  productoCodigo?: string; productoDescripcion?: string; productoCalibre?: string; productoMetrosPorUnidad?: number | null;
};

function numeroLibre(valor: string | number | null | undefined) {
  const n = Number(String(valor ?? "").replace(",", "."));
  return Number.isFinite(n) ? n : 0;
}

/** Categoría, espesor y metros de la línea según la lista (lámina por rollo o UPVC de stock). */
function datosDeLinea(linea: LineaParaRevisar): { categoria: string; espesor: number | null; metros: number } {
  const cantidad = numeroLibre(linea.cantidad);
  if (linea.modalidad === "por_stock") {
    const codigo = String(linea.productoCodigo ?? "");
    const categoria = categoriaUpvc(codigo, linea.productoDescripcion);
    const largo = categoria ? largoUpvc(numeroLibre(linea.medida), linea.productoMetrosPorUnidad, codigo, categoria) : null;
    return { categoria, espesor: espesorMm(linea.productoCalibre, codigo), metros: cantidad * (largo ?? 0) };
  }
  return { categoria: categoriaDeLinea(linea), espesor: espesorDeCodigo(linea.codigoInterno), metros: cantidad * numeroLibre(linea.medida) };
}

export function precioMinimo(lista: PrecioLista[], categoria: string, espesor: number | null, tipo: TipoCliente): number | null {
  if (!tipo || !categoria || espesor == null) return null;
  const fila = lista.find((p) => p.categoria === categoria && Math.abs(p.espesor - espesor) < 0.001);
  const valor = fila ? fila[CAMPO[tipo]] : null;
  return typeof valor === "number" ? valor : null;
}

/** Lo que paga el cliente por metro y el mínimo de la lista; `bajo` si queda por debajo. */
export function revisarPrecioLinea(lista: PrecioLista[], linea: LineaParaRevisar,
  tipo: TipoCliente, pagado: number | null): { minimo: number; porMetro: number; bajo: boolean } | null {
  const { categoria, espesor, metros } = datosDeLinea(linea);
  const minimo = precioMinimo(lista, categoria, espesor, tipo);
  if (minimo == null || pagado == null || !(metros > 0)) return null;
  const porMetro = pagado / metros;
  return { minimo, porMetro, bajo: porMetro + TOLERANCIA < minimo };
}
