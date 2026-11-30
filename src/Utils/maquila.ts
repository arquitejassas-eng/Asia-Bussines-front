// Fabricación con material del cliente (maquila). Las líneas de esa
// cotización y los rollos que trae el cliente usan el código
// "MAQ<id>-<código>" (ej. "MAQ812-LA50170,27"): así nada más aparta ni usa
// ese material. En pantalla se muestra el código de clasificación de siempre.
// Ver backend app/services/maquila.py.

const PREFIJO = /^MAQ\d+-/;

/** "MAQ812-LA50170,27" -> "LA50170,27". Cualquier otro código queda igual. */
export function codigoReal(codigo: string | null | undefined) {
  return String(codigo ?? "").replace(PREFIJO, "");
}

export function esCodigoDeMaquila(codigo: string | null | undefined) {
  return PREFIJO.test(String(codigo ?? ""));
}

/** Para mostrar: "LA50170,27 (material del cliente)". */
export function codigoParaMostrar(codigo: string | null | undefined) {
  return esCodigoDeMaquila(codigo) ? `${codigoReal(codigo)} (material del cliente)` : String(codigo ?? "");
}
