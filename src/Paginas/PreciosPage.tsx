import { useCallback, useEffect, useMemo, useState } from "react";
import BarraLateral from "../Componentes/BarraLateral";
import { api, ErrorApi } from "../Componentes/Api";
import { contarNotificaciones } from "../Utils/notificaciones";
import { formatearFechaColombia } from "../Utils/fechas";
import { SIGLA_UNIDAD_PRECIO, type CategoriaPrecio, type PrecioLista } from "../Utils/precios";
import "../Style/Inventario.css";
import "../Style/Precios.css";
import type { AlmacenGlobal, Sesion } from "../types/dominio";

// Lista de precios por metro: solo la ven y cambian las cuentas con el
// permiso "precios" (lo da el superadmin). La cotización no deja guardar una
// línea por debajo (backend/app/services/precios.py).

type Fila = {
  clave: string; id: number | null; categoria: string; calibre: string; espesor: string;
  final: string; mayorista: string; exento: string; actualizadoPor: string; fecha: string | null;
};
type CampoPrecio = "final" | "mayorista" | "exento";
const CAMPOS_PRECIO: [CampoPrecio, string][] = [["final", "Cliente final"], ["mayorista", "Mayorista"], ["exento", "Exento"]];

// Color de cada tarjeta.
function tonoDe(categoria: string) {
  if (categoria.startsWith("UPVC")) return "upvc";
  if (categoria.startsWith("ROLLO")) return "rollo";
  if (["PERFIL", "TORNILLO", "OTROS", "FIBRA DE VIDRIO"].includes(categoria)) return "otros";
  if (categoria.startsWith("METALDECK")) return "acero";
  if (categoria.includes("TERRACOTA") || categoria.includes("TEXTURIZADO")) return "terracota";
  if (categoria.startsWith("COLONIAL")) return "colonial";
  return "teja";
}

const enTexto = (n: number | null | undefined) => (n == null ? "" : n.toLocaleString("es-CO", { maximumFractionDigits: 2 }));
function aNumero(texto: string): number | null {
  const limpio = texto.trim().replace(/\s|\$/g, "").replace(/\./g, "").replace(",", ".");
  if (!limpio) return null;
  const n = Number(limpio);
  return Number.isFinite(n) ? n : NaN;
}
const espesorTexto = (n: number) => n.toLocaleString("es-CO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// Mientras escribe: solo dígitos, con puntos de miles (14000 -> 14.000).
function conMiles(texto: string) {
  const digitos = texto.replace(/[^\d]/g, "");
  return digitos ? Number(digitos).toLocaleString("es-CO") : "";
}
function filaDesde(p: PrecioLista): Fila {
  return {
    clave: String(p.id), id: p.id, categoria: p.categoria, calibre: p.calibre, espesor: espesorTexto(p.espesor),
    final: enTexto(p.precio_cliente_final), mayorista: enTexto(p.precio_mayorista), exento: enTexto(p.precio_exento),
    actualizadoPor: p.actualizado_por, fecha: p.fecha_actualizado,
  };
}
const firma = (f: Fila) => [f.categoria, f.calibre, f.espesor, f.final, f.mayorista, f.exento].join("|");

export default function PreciosPage({ sesion, onCerrarSesion, almacen }: { sesion: Sesion; onCerrarSesion: () => void; almacen: AlmacenGlobal }) {
  const notificaciones = contarNotificaciones(almacen, sesion);
  const [categorias, setCategorias] = useState<CategoriaPrecio[]>([]);
  const [filas, setFilas] = useState<Fila[]>([]);
  const [originales, setOriginales] = useState<Record<string, string>>({});
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [guardando, setGuardando] = useState(false);
  const [nuevas, setNuevas] = useState(0);

  const cargar = useCallback(async () => {
    setCargando(true);
    try {
      const datos = await api.get<{ categorias: CategoriaPrecio[]; precios: PrecioLista[] }>("/precios");
      const lista = (datos?.precios || []).map(filaDesde);
      setCategorias(datos?.categorias || []);
      setFilas(lista);
      setOriginales(Object.fromEntries(lista.map((f) => [f.clave, firma(f)])));
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo cargar la lista de precios.");
    } finally {
      setCargando(false);
    }
  }, []);
  useEffect(() => { cargar(); }, [cargar]);

  const cambiada = useCallback((f: Fila) => f.id == null || originales[f.clave] !== firma(f), [originales]);
  const pendientes = useMemo(() => filas.filter(cambiada), [filas, cambiada]);

  function cambiar(clave: string, campo: keyof Fila, valor: string) {
    setAviso("");
    setFilas((actual) => actual.map((f) => (f.clave === clave ? { ...f, [campo]: valor } : f)));
  }

  function agregar(categoria: string) {
    setNuevas((n) => n + 1);
    setFilas((actual) => [...actual, {
      clave: `nueva-${nuevas}`, id: null, categoria, calibre: "", espesor: "", final: "", mayorista: "", exento: "", actualizadoPor: "", fecha: null,
    }]);
  }

  function deshacer() {
    setAviso("");
    setError("");
    cargar();
  }

  async function guardarTodo() {
    const cuerpos = [];
    for (const f of pendientes) {
      const clave = categorias.find((c) => c.nombre === f.categoria)?.clave || "espesor";
      const espesor = clave === "espesor" ? Number(f.espesor.trim().replace(",", ".")) : 0;
      const precios = CAMPOS_PRECIO.map(([campo]) => aNumero(f[campo]));
      if (clave === "espesor" && !(espesor > 0 && espesor < 10)) return setError(`${f.categoria}: el espesor va en milímetros, ej. 0,27 o 1,8.`);
      if (clave === "detalle" && !f.calibre.trim()) return setError(`${f.categoria}: escribe qué es (ej. 4X8 CAL 18).`);
      if (precios.some((p) => Number.isNaN(p))) return setError(`${f.categoria} ${f.espesor}: revisa los precios, solo números.`);
      cuerpos.push({ f, cuerpo: {
        categoria: f.categoria, calibre: f.calibre.trim(), espesor,
        precio_cliente_final: precios[0], precio_mayorista: precios[1], precio_exento: precios[2],
      } });
    }
    setError("");
    setGuardando(true);
    try {
      for (const { f, cuerpo } of cuerpos) {
        if (f.id == null) await api.post("/precios", cuerpo);
        else await api.put(`/precios/${f.id}`, cuerpo);
      }
      setAviso(`${cuerpos.length} ${cuerpos.length === 1 ? "precio guardado" : "precios guardados"}.`);
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo guardar.");
    } finally {
      setGuardando(false);
      await cargar();
    }
  }

  async function borrar(f: Fila) {
    if (f.id == null) {
      setFilas((actual) => actual.filter((x) => x.clave !== f.clave));
      return;
    }
    if (!window.confirm(`¿Quitar ${f.categoria} ${f.espesor} de la lista?`)) return;
    try {
      await api.delete(`/precios/${f.id}`);
      await cargar();
    } catch (err) {
      setError(err instanceof ErrorApi ? err.message : "No se pudo borrar.");
    }
  }

  const ultimoCambio = filas.filter((f) => f.fecha).sort((a, b) => String(b.fecha).localeCompare(String(a.fecha)))[0];

  return (
    <div className="layout-con-sidebar">
      <BarraLateral sesion={sesion} onCerrarSesion={onCerrarSesion} notificaciones={notificaciones} />
      <div className="layout-contenido">
        <div className="inventario-page precios-page">
          <header className="precios-cabecera">
            <div>
              <h1 className="inventario-titulo">Lista de precios</h1>
              <p className="precios-sub">
                Precio mínimo por metro
                {ultimoCambio?.fecha && <> · último cambio {formatearFechaColombia(ultimoCambio.fecha)} por {ultimoCambio.actualizadoPor}</>}
              </p>
            </div>
          </header>

          {error && <p className="inventario-error">{error}</p>}
          {aviso && <p className="precios-aviso">✓ {aviso}</p>}

          {cargando && !filas.length ? (
            <p className="inventario-cargando">Cargando...</p>
          ) : (
            <div className="precios-tarjetas">
              {categorias.map(({ nombre: categoria, unidad, clave: claveCategoria }) => {
                const deEsta = filas.filter((f) => f.categoria === categoria);
                const porDetalle = claveCategoria === "detalle";
                const conPrecio = deEsta.filter((f) => f.final || f.mayorista || f.exento).length;
                return (
                  <section key={categoria} className={`precios-tarjeta precios-${tonoDe(categoria)}`}>
                    <div className="precios-tarjeta-cabecera">
                      <h2>{categoria} <small className="precios-unidad">{SIGLA_UNIDAD_PRECIO[unidad]}</small></h2>
                      <span className={`precios-contador ${conPrecio === deEsta.length && deEsta.length ? "completo" : ""}`}>
                        {conPrecio} de {deEsta.length} con precio
                      </span>
                    </div>
                    <div className="precios-grilla">
                      <div className="precios-fila precios-titulos">
                        <span>{porDetalle ? "Producto" : claveCategoria === "unica" ? "" : categoria.startsWith("UPVC") ? "Espesor" : "Calibre"}</span>
                        {CAMPOS_PRECIO.map(([campo, nombre]) => <span key={campo}>{nombre}</span>)}
                        <span />
                      </div>
                      {deEsta.map((f) => (
                        <div key={f.clave} className={`precios-fila ${cambiada(f) ? "precios-cambiada" : ""}`}>
                          {f.id == null ? (
                            <div className="precios-calibre precios-calibre-nuevo">
                              <input value={f.calibre} onChange={(e) => cambiar(f.clave, "calibre", e.target.value)}
                                placeholder={porDetalle ? "Ej. 4X8 CAL 18" : "Cal"} aria-label={porDetalle ? "Producto" : "Calibre"} />
                              {claveCategoria === "espesor" && (
                                <input value={f.espesor} onChange={(e) => cambiar(f.clave, "espesor", e.target.value)} placeholder="0,27" aria-label="Espesor" />
                              )}
                            </div>
                          ) : porDetalle || claveCategoria === "unica" ? (
                            <div className="precios-calibre"><strong className="precios-detalle">{f.calibre || "Todas"}</strong></div>
                          ) : (
                            <div className="precios-calibre">
                              {f.categoria.startsWith("UPVC") ? (
                                <><strong>{f.espesor.replace(/0$/, "")} mm</strong><small>{f.calibre}</small></>
                              ) : (
                                <><strong>{f.espesor}</strong><small>cal {f.calibre || "—"}</small></>
                              )}
                            </div>
                          )}
                          {CAMPOS_PRECIO.map(([campo, nombre]) => (
                            <label key={campo} className={`precios-monto ${f[campo] ? "" : "vacio"}`}>
                              <span>$</span>
                              <input value={f[campo]} inputMode="numeric" placeholder="N/A" aria-label={`${nombre} ${f.espesor}`}
                                onChange={(e) => cambiar(f.clave, campo, conMiles(e.target.value))} />
                            </label>
                          ))}
                          <button type="button" className="precios-quitar" title="Quitar de la lista" aria-label="Quitar" onClick={() => borrar(f)}>×</button>
                        </div>
                      ))}
                    </div>
                    {claveCategoria !== "unica" && (
                      <button type="button" className="precios-agregar" onClick={() => agregar(categoria)}>
                        {porDetalle ? "+ Agregar producto" : "+ Agregar calibre"}
                      </button>
                    )}
                  </section>
                );
              })}
            </div>
          )}

          {pendientes.length > 0 && (
            <div className="precios-barra-guardar" role="status">
              <span><strong>{pendientes.length}</strong> {pendientes.length === 1 ? "cambio sin guardar" : "cambios sin guardar"}</span>
              <button type="button" className="precios-deshacer" onClick={deshacer} disabled={guardando}>Deshacer</button>
              <button type="button" className="precios-guardar" onClick={guardarTodo} disabled={guardando}>
                {guardando ? "Guardando..." : "Guardar cambios"}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
