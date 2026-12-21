// Porcelanato: el stock va en cajas (m² por caja en el producto) y se puede
// vender media caja, que es la tableta suelta de una caja de 2 tabletas.

const num = (n: number) => n.toLocaleString("es-CO", { maximumFractionDigits: 2 });

export function esPorcelanato(familia: string | null | undefined) {
  return (familia || "").trim().toUpperCase() === "PORCELANATO";
}

/** Solo cajas enteras o media caja (0,5; 1,5; 10,5...). */
export function esCantidadDeCajas(cantidad: number) {
  return cantidad > 0 && Math.abs(cantidad * 2 - Math.round(cantidad * 2)) < 1e-9;
}

/** «10 cajas + 1 tableta = 15,12 m²»; sin m² por caja, solo las cajas. */
export function textoCajas(cantidad: number, m2PorCaja: number | null | undefined) {
  // Saldo guardado por tableta (0,72 m² por unidad): cada unidad es una tableta, no una caja.
  if (m2PorCaja && m2PorCaja < 1) {
    return `${num(cantidad)} tableta${cantidad === 1 ? "" : "s"} = ${num(Math.round(cantidad * m2PorCaja * 100) / 100)} m²`;
  }
  const cajas = Math.floor(cantidad + 1e-9);
  const tableta = cantidad - cajas > 0.25;
  const partes = [cajas ? `${num(cajas)} caja${cajas === 1 ? "" : "s"}` : "", tableta ? "1 tableta" : ""].filter(Boolean);
  const texto = partes.length ? partes.join(" + ") : `${num(cantidad)} cajas`;
  return m2PorCaja ? `${texto} = ${num(Math.round(cantidad * m2PorCaja * 100) / 100)} m²` : texto;
}
