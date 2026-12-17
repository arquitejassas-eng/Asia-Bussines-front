import { createContext } from "react";
import { rolloDesdeApi } from "./Mapeo";

// Rollos que se terminaron con mucha merma (más de 25 m) y Admin Inventario
// todavía no ha revisado (ver backend services/merma_rollo.py).

export type RolloPorRevisar = ReturnType<typeof rolloDesdeApi> & { terminadoPor: string; observacionMerma: string };

export function rolloPorRevisarDesdeApi(r: Record<string, unknown>): RolloPorRevisar {
  return { ...rolloDesdeApi(r), terminadoPor: String(r.terminado_por ?? ""), observacionMerma: String(r.observacion_merma ?? "") };
}

/** Cuántos rollos hay por revisar: aviso de "Merma" en el menú. Lo llena App.tsx desde useAlmacenGlobal. */
export const MermaPorRevisarContexto = createContext(0);
