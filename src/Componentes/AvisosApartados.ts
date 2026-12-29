import { createContext } from "react";

/** Avisos de Apartados para la encargada de la bodega (rol administrativo).
 * Lo llena App.tsx desde useAlmacenGlobal y BarraLateral lo muestra, así se
 * entera desde cualquier pantalla:
 * - porEnviar: cotizaciones listas para enviar a producción (con material y aprobadas).
 * - aprobadas: números de las ventas/maquilas que ya aprobaron y siguen sin enviar.
 * - despachos: números con el despacho autorizado que esperan la Salida. */
export type AvisosApartados = { porEnviar: number; aprobadas: string[]; despachos: string[] };
export const SIN_AVISOS_APARTADOS: AvisosApartados = { porEnviar: 0, aprobadas: [], despachos: [] };
export const ApartadosPorEnviarContexto = createContext<AvisosApartados>(SIN_AVISOS_APARTADOS);
