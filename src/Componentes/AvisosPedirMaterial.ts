import { createContext } from "react";

/** Cotización activa de la bodega a la que le falta material que no viene en
 * camino: la encargada tiene que pedirlo (traslado) para poder cumplirla.
 * Sale de /apartados/esperando-material. */
export type LineaPorPedir = {
  codigo: string; empresa: string; unidad: "m" | "und"; falta: number; yaPedido: number; porPedir: number; detalle: string;
  /** Lo libre de la OTRA empresa en la misma bodega (se puede prestar en vez de pedir traslado). */
  otraEmpresa: string; otraEmpresaAqui: number;
  /** Espera la autorización de Admin Inventario por rollos de importación ("" si no). */
  autorizacion: string;
};
export type CotizacionPorPedir = {
  id: number; numeroCotizacion: string; cliente: string; estado: string; lineas: LineaPorPedir[]; porPedir: boolean;
  bodegaId: number; bodegaNombre: string;
};

export function cotizacionPorPedirDesdeApi(c: Record<string, unknown>): CotizacionPorPedir {
  const lineas = Array.isArray(c.lineas) ? (c.lineas as Record<string, unknown>[]) : [];
  return {
    id: Number(c.id), numeroCotizacion: String(c.numero_cotizacion ?? ""), cliente: String(c.cliente ?? ""),
    estado: String(c.estado ?? ""), porPedir: Boolean(c.por_pedir),
    bodegaId: Number(c.bodega_id ?? 0), bodegaNombre: String(c.bodega_nombre ?? ""),
    lineas: lineas.map((l) => ({
      codigo: String(l.codigo ?? ""), empresa: String(l.empresa ?? ""), unidad: l.unidad === "m" ? "m" : "und",
      falta: Number(l.falta ?? 0), yaPedido: Number(l.ya_pedido ?? 0), porPedir: Number(l.por_pedir ?? 0),
      detalle: String(l.detalle ?? ""),
      otraEmpresa: String(l.otra_empresa ?? ""), otraEmpresaAqui: Number(l.otra_empresa_aqui ?? 0),
      autorizacion: String(l.autorizacion ?? ""),
    })),
  };
}

// Lo que se sugiere pedir de más para las próximas cotizaciones.
export const MARGEN_SUGERIDO = 0.2;

/** Un código que les falta a varias cotizaciones: lo que falta en total, lo
 * ya pedido y lo que queda por pedir (más la sugerencia con margen). */
export type TotalPorPedir = {
  codigo: string; empresa: string; unidad: "m" | "und"; falta: number; yaPedido: number; porPedir: number;
  sugerido: number; cotizaciones: string[]; detalle: string; bodegaId: number; bodegaNombre: string;
  otraEmpresa: string; otraEmpresaAqui: number;
};

export function totalesPorCodigo(cotizaciones: CotizacionPorPedir[]): TotalPorPedir[] {
  const porClave = new Map<string, TotalPorPedir>();
  for (const c of cotizaciones) {
    for (const l of c.lineas) {
      // Por bodega: Admin Inventario ve las de todas, y cada una pide lo suyo.
      const clave = `${c.bodegaId}|${l.codigo}|${l.empresa}|${l.unidad}`;
      const t = porClave.get(clave) ?? { codigo: l.codigo, empresa: l.empresa, unidad: l.unidad, falta: 0, yaPedido: 0,
        porPedir: 0, sugerido: 0, cotizaciones: [], detalle: l.detalle, bodegaId: c.bodegaId, bodegaNombre: c.bodegaNombre,
        otraEmpresa: l.otraEmpresa, otraEmpresaAqui: l.otraEmpresaAqui };
      t.falta += l.falta; t.yaPedido += l.yaPedido; t.porPedir += l.porPedir;
      if (!t.cotizaciones.includes(c.numeroCotizacion)) t.cotizaciones.push(c.numeroCotizacion);
      porClave.set(clave, t);
    }
  }
  const redondo = (n: number) => Math.round(n * 100) / 100;
  return [...porClave.values()].map((t) => ({
    ...t, falta: redondo(t.falta), yaPedido: redondo(t.yaPedido), porPedir: redondo(t.porPedir),
    sugerido: t.porPedir > 0.005 ? Math.ceil(t.porPedir * (1 + MARGEN_SUGERIDO)) : 0,
  })).sort((x, y) => y.porPedir - x.porPedir || x.codigo.localeCompare(y.codigo));
}

/** Lo llena App.tsx desde useAlmacenGlobal; BarraLateral muestra la alerta
 * en cualquier pantalla de la bodega. */
export const PedirMaterialContexto = createContext<CotizacionPorPedir[]>([]);
