// Interpretación de información codificada en `Producto.codigo` para la
// familia TEJA — solo se usa como respaldo cuando el producto no trae ya
// `calidad`/`metros_por_unidad` explícitos (ej. productos cargados por
// Excel masivo, que hoy no traen esos campos, a diferencia del stock que
// genera Producción). Nunca se persiste: es puramente de presentación.

/** Nombre oficial del modelo de teja a partir de lo que se escribe:
 * "arqui" -> ARQUITECTONICA, "super" -> SUPERMIL, "master" -> MASTERMIL; lo
 * demás en mayúsculas. Misma lista que backend/app/services/modelos_teja.py. */
export const MODELOS_TEJA: Record<string, string[]> = {
  ARQUITECTONICA: ["arq"],
  SUPERMIL: ["super"],
  MASTERMIL: ["master"],
  COLONIAL: ["colon"],
};
export function normalizarModeloTeja(texto: string | null | undefined): string {
  const compacto = String(texto ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]/g, "");
  if (!compacto) return "";
  for (const [nombre, comienzos] of Object.entries(MODELOS_TEJA)) {
    if (comienzos.some((c) => compacto.startsWith(c))) return nombre;
  }
  return String(texto ?? "").trim().split(/\s+/).join(" ").toUpperCase();
}

/** El modelo que trae escrito una línea de cotización ("...5.10 MTR
 * ARQUITECTONICA CAL 31" -> ARQUITECTONICA; "MASTER MIL" -> MASTERMIL), o
 * "" si no nombra ninguno conocido. Igual que modelo_en_descripcion del backend. */
export function modeloEnDescripcion(texto: string | null | undefined): string {
  const palabras = String(texto ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().split(/\s+/);
  for (const palabra of palabras) {
    const compacta = palabra.replace(/[^a-z0-9]/g, "");
    for (const [nombre, comienzos] of Object.entries(MODELOS_TEJA)) {
      if (compacta && comienzos.some((c) => compacta.startsWith(c))) return nombre;
    }
  }
  return "";
}

/** "2T..." (sin distinguir mayúsculas/minúsculas ni espacios) = Segunda.
 * No asume "Primera" para lo demás -- eso lo decide quien llama, igual que
 * ya hacía la lógica existente basada en `Producto.calidad`. */
export function esSegundaPorCodigo(codigo: string): boolean {
  return (codigo || "").trim().toUpperCase().startsWith("2T");
}

/** Espesor que trae el código del rollo: "LR30020,43" / "1ABGLR30020,43-12" -> "0,43". null si no lo trae. */
export function calibreDeCodigoRollo(codigo: string): string | null {
  const m = (codigo || "").toUpperCase().match(/[A-Z]\d{4}(0[,.]\d{2})/);
  return m ? m[1].replace(".", ",") : null;
}

/** "0,43", "0.43" o "43" -> 0.43, para comparar espesores escritos de distinta forma. */
export function valorCalibre(texto: string): number | null {
  const n = Number(calibreIdentidad(texto).replace(",", "."));
  if (!(n > 0)) return null;
  return Math.round((n >= 1 ? n / 100 : n) * 100) / 100;
}

/** Toma el texto después del ÚLTIMO "-" del código (ignora cualquier otro
 * guion anterior, ej. el de "2T-..." o el de un prefijo "M-..."). Devuelve
 * el texto tal cual si es un número válido (admite coma o punto decimal,
 * sin convertir el separador -- se muestra como está escrito en el
 * código), o null si el código no trae un sufijo de longitud reconocible. */
export function longitudDesdeCodigo(codigo: string): string | null {
  const limpio = (codigo || "").trim();
  const indice = limpio.lastIndexOf("-");
  if (indice === -1) return null;
  const sufijo = limpio.slice(indice + 1).trim();
  return /^\d+([.,]\d+)?$/.test(sufijo) ? sufijo : null;
}

/** Algunos productos TEJA del catálogo importado traen el calibre en formato
 * compuesto "NN - (0,NN)" (ej. "28 - (0,33)") -- NN es un número de gauge,
 * el valor real está entre paréntesis. El dato en BD NUNCA se modifica; esta
 * función es puramente de presentación: solo quita los paréntesis,
 * conservando ambos números tal cual. "28 - (0,33)" -> "28 - 0,33". Un valor
 * ya limpio (sin paréntesis) queda igual. */
export function calibrePantalla(calibre: string | number | null | undefined): string {
  return String(calibre ?? "").trim().replace(/[()]/g, "");
}

/** El calibre VERDADERO (según quien pidió esta regla) es el valor entre
 * paréntesis -- el número de afuera es un dato distinto (gauge), no el
 * calibre real. Se usa solo para comparar identidad/agrupar, nunca para
 * mostrar en pantalla (ver `calibrePantalla`) ni para escribir en BD. */
export function calibreIdentidad(calibre: string | number | null | undefined): string {
  const texto = String(calibre ?? "").trim();
  const m = texto.match(/\(([^)]+)\)/);
  return m ? m[1].trim() : texto;
}

// ======= Descripción de una teja en la cotización =======
// El vendedor elige el modelo y escribe solo el detalle (calibre, color): la
// cantidad y la medida salen de sus campos y el RAL del código, así la descripción
// que va a Siigo no puede decir otra cosa. Ej. "12 TEJAS DE 5,10 MTS ARQUITECTONICA RAL 3002 CAL 30 (0,27) AZUL".
// El código de la lámina es tipo + inicial del color + RAL + espesor (LR30020,27 = RAL 3002 de 0,27).
export function ralDeCodigo(codigo: string | null | undefined): string {
  return /^[A-Z]{2}(\w+?)\d,\d+$/.exec(String(codigo ?? "").trim().toUpperCase())?.[1] || "";
}
// El color también sale del código: la letra después del tipo (LR30020,27 = ROJO).
const COLOR_POR_LETRA: Record<string, string> = {
  A: "AZUL", R: "ROJO", B: "BLANCO", N: "NEGRO", P: "PLATEADO", T: "TERRACOTA", V: "VERDE",
};
const NOMBRES_COLOR = /\b(AZUL|ROJO|ROJA|BLANCO|BLANCA|NEGRO|NEGRA|PLATEADO|PLATEADA|PLATA|TERRACOTA|VERDE|GRIS|GALVANIZADO)\b/i;
export function colorDeCodigo(codigo: string | null | undefined): string {
  const m = /^[A-Z]([A-Z])\d{4}\d,\d+$/.exec(String(codigo ?? "").trim().toUpperCase());
  return m ? COLOR_POR_LETRA[m[1]] || "" : "";
}
// Modelos que se eligen al cotizar una teja: los de siempre más Metaldeck (códigos MD…, sin RAL).
export const MODELOS_TEJA_COTIZACION = [...Object.keys(MODELOS_TEJA), "METALDECK"];
const esMetaldeck = (codigo: string) => /^MD/i.test(codigo.trim());
// El modelo tiene que cuadrar con el código: Metaldeck solo con MD… y MD… solo como Metaldeck.
export function modeloQueNoCuadra(modelo: string, codigo: string): string {
  if (!modelo || !codigo.trim()) return "";
  if (modelo === "METALDECK" && !esMetaldeck(codigo)) return `El código ${codigo.trim().toUpperCase()} no es de metaldeck.`;
  if (modelo !== "METALDECK" && esMetaldeck(codigo)) return `El código ${codigo.trim().toUpperCase()} es de metaldeck: elige el modelo Metaldeck.`;
  return "";
}
const numeroTexto = (valor: string | number) => String(valor ?? "").trim().replace(".", ",");

export function armarDescripcionTeja(cantidad: string | number, medida: string | number, modelo: string, detalle: string, codigo = ""): string {
  const n = Number(String(cantidad ?? "").replace(",", "."));
  const ral = ralDeCodigo(codigo);
  // Si el detalle ya dice un color, no se repite.
  const color = NOMBRES_COLOR.test(detalle) ? "" : colorDeCodigo(codigo);
  // El espesor también sale del código ("(0,27)"): va pegado al "CAL 30" del detalle, o después del RAL.
  const espesor = /,(\d+)$/.exec(String(codigo ?? "").trim())?.[1];
  let texto = detalle.trim().toUpperCase();
  let espesorSuelto = "";
  if (espesor && !/\(\s*0\s*[.,]\s*\d+\s*\)/.test(texto)) {
    const conCalibre = texto.replace(/\bCAL\.?\s*\d+/, (cal) => `${cal} (0,${espesor})`);
    if (conCalibre !== texto) texto = conCalibre;
    else espesorSuelto = `(0,${espesor})`;
  }
  const partes = [
    numeroTexto(cantidad), n === 1 ? "TEJA" : "TEJAS",
    numeroTexto(medida) ? `DE ${numeroTexto(medida)} MTS` : "", modelo, color,
    // Si el detalle ya dice el RAL (descripción vieja), no se repite.
    ral && !/\bRAL\b/i.test(detalle) ? `RAL ${ral}` : "", espesorSuelto, texto,
  ];
  return partes.filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
}

// "10 TEJAS DE 5 MTS ARQUITECTONICA CAL 30..." -> modelo y detalle; null si no tiene esa forma.
const DESCRIPCION_TEJA = /^\s*\d+(?:[.,]\d+)?\s+TEJAS?\s+DE\s+\d+(?:[.,]\d+)?\s*(?:MTS?|MTRS?|METROS?|M)\.?\s+(\S+)\s*(.*)$/i;
export function leerDescripcionTeja(texto: string | null | undefined): { modelo: string; detalle: string } | null {
  const m = DESCRIPCION_TEJA.exec(texto || "");
  if (!m) return null;
  const modelo = normalizarModeloTeja(m[1]);
  if (!MODELOS_TEJA_COTIZACION.includes(modelo)) return null;
  // "SUPER MIL" / "MASTER MIL": el "MIL" es parte del modelo.
  const detalle = /^(super|master)$/i.test(m[1]) ? m[2].replace(/^MIL\b\s*/i, "") : m[2];
  // El RAL lo pone la página con el código: se quita para no repetirlo.
  // El espesor también: si cambian el código, la descripción no queda con el viejo.
  // El color que va antes del RAL también lo pone la página.
  return { modelo, detalle: detalle.replace(new RegExp(`^${NOMBRES_COLOR.source}\\s+(?=RAL\\b)`, "i"), "").replace(/^RAL\s*\w+\s*/i, "").replace(/\s*\(\s*0\s*[.,]\s*\d+\s*\)/g, "").replace(/\s+/g, " ").trim() };
}

// El detalle no lleva cantidad ni medida (las pone la página): devuelve lo que sobra, o "".
const CANTIDAD_EN_DETALLE = /\b\d+(?:[.,]\d+)?\s*(?:TEJAS?|UNDS?|UNIDADES?|PIEZAS?|PZAS?|LAMINAS?|MTS?|MTRS?|METROS?)\b/i;
export function cantidadEnDetalle(detalle: string): string {
  return CANTIDAD_EN_DETALLE.exec(detalle || "")?.[0] || "";
}
