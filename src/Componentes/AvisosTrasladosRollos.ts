import { createContext } from "react";

/** Rollo o producto que una bodega le pidió a otra y todavía no llega.
 * Admin Inventario no aprueba ni despacha estos traslados, pero ve qué se
 * pidió, cuánto y para qué (ver /admin-inventario/traslados-rollos).
 * `rolloId` es null cuando lo pedido es un producto. */
export type TrasladoRollo = {
  id: number; estado: "pendiente" | "aceptada" | "despachada"; rolloId: number | null; referencia: string; codigo: string;
  descripcion: string; empresa: string; metros: number; cantidad: number; kilos: number | null; desde: string; hacia: string;
  tipo: string; cotizacion: string; motivo: string; fecha: string; solicitadoPor: string;
};

export function trasladoRolloDesdeApi(t: Record<string, unknown>): TrasladoRollo {
  return {
    id: Number(t.id), estado: String(t.estado) as TrasladoRollo["estado"], rolloId: t.rollo_id == null ? null : Number(t.rollo_id),
    referencia: String(t.referencia ?? ""), codigo: String(t.codigo ?? ""), empresa: String(t.empresa ?? ""),
    descripcion: String(t.descripcion ?? ""), metros: Number(t.metros ?? 0), cantidad: Number(t.cantidad ?? 0),
    tipo: String(t.tipo ?? ""), motivo: String(t.motivo ?? ""), kilos: t.kilos == null ? null : Number(t.kilos),
    desde: String(t.desde ?? ""), hacia: String(t.hacia ?? ""), cotizacion: String(t.cotizacion ?? ""),
    fecha: String(t.fecha ?? ""), solicitadoPor: String(t.solicitado_por ?? ""),
  };
}

/** En qué paso va el traslado, dicho desde la bodega que lo pidió. */
export function pasoDelTraslado(t: TrasladoRollo): string {
  if (t.estado === "pendiente") return `Pedido por ${t.hacia} – falta que ${t.desde} lo acepte`;
  if (t.estado === "aceptada") return `Aceptado para ${t.hacia} – falta despacharlo`;
  return `En camino a ${t.hacia}`;
}

/** Cuántos pedidos entre bodegas van sin llegar: badge de "Inventario total" para Admin
 * Inventario. Lo llena App.tsx desde useAlmacenGlobal. */
export const TrasladosRollosContexto = createContext(0);
