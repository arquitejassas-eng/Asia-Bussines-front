/** Parte una lista ya cargada en páginas, con los datos que pide <Paginacion>.
 * Si la página pedida ya no existe (la lista se acortó), da la última. */
export function paginar<T>(items: T[], pagina: number, tamano = 10) {
  const total = items.length;
  const totalPaginas = Math.max(1, Math.ceil(total / tamano));
  const paginaSegura = Math.min(Math.max(1, pagina), totalPaginas);
  const inicio = (paginaSegura - 1) * tamano;
  return {
    items: items.slice(inicio, inicio + tamano),
    paginacion: { total, pagina: paginaSegura, total_paginas: totalPaginas },
  };
}
