// Lista de precios: tipos y nombres que usan la pantalla de precios y la
// cotización. La regla de qué es cada línea y si queda por debajo está solo
// en el servidor (backend/app/services/precios.py, POST /precios/revisar).

export type PrecioLista = {
  id: number; categoria: string; calibre: string; espesor: number;
  precio_cliente_final: number | null; precio_mayorista: number | null; precio_exento: number | null;
  actualizado_por: string; fecha_actualizado: string | null;
};
export type CategoriaPrecio = { nombre: string; unidad: "m" | "und"; clave: "espesor" | "detalle" | "unica" };
export type TipoCliente = "" | "cliente_final" | "mayorista" | "exento";
// `por`: de qué es el precio que escribe el vendedor ("metro", "unidad", "unidad de 3 m").
export type RevisionPrecio = { minimo: number | null; por: string; cantidadLista: number; porUnidad: number | null; unidad: string; bajo: boolean };

export const TIPOS_CLIENTE: { valor: TipoCliente; etiqueta: string }[] = [
  { valor: "cliente_final", etiqueta: "Cliente final" },
  { valor: "mayorista", etiqueta: "Mayorista" },
  { valor: "exento", etiqueta: "Exento" },
];
export const NOMBRE_UNIDAD_PRECIO: Record<string, string> = { m: "el metro", und: "la unidad" };
export const SIGLA_UNIDAD_PRECIO: Record<string, string> = { m: "$/m", und: "$/und" };
