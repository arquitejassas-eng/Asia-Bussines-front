import { useContext, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ApartadosPorEnviarContexto } from "./AvisosApartados";
import { TrasladosRollosContexto } from "./AvisosTrasladosRollos";
import { MermaPorRevisarContexto } from "./AvisosMerma";
import { AlertasImportacionContexto, ProductosSinCodigoContexto } from "./AvisosProductosSinCodigo";
import { PedirMaterialContexto, totalesPorCodigo } from "./AvisosPedirMaterial";
import SelectorBodega from "./SelectorBodega";
import { EMPRESAS } from "../Utils/empresas";
import "../Style/Barralateral.css";

type Sesion = { rol?: string; bodegaNombre?: string; bodegaId?: number | null; bodegas?: { id: number; nombre: string }[]; permisos?: string[] } | null | undefined;
type Props = { sesion: Sesion; onCerrarSesion: () => void; notificaciones?: number };

// `roles` debe reflejar exactamente los mismos arrays que protegen cada ruta
// en App.tsx (paginaProtegida) — si un rol no puede entrar a la página, tampoco
// debería ver el enlace en la barra lateral.
type Modulo = { clave: string; etiqueta: string; ruta: string; disponible: boolean; roles?: string[]; permiso?: string; notificable?: boolean };
const MODULOS: Modulo[] = [
  { clave: "inventario", etiqueta: "Inventario", ruta: "/inventario", disponible: true, roles: ["administrativo"] },
  { clave: "apartados", etiqueta: "Apartados", ruta: "/apartados", disponible: true, roles: ["administrativo", "jefe_planta", "admin_inventario", "vendedor"] },
  { clave: "recepcion", etiqueta: "Recepción y Verificación", ruta: "/recepcion", disponible: true, roles: ["admin_inventario"] },
  { clave: "bodegas", etiqueta: "Bodegas", ruta: "/bodegas", disponible: true, notificable: true, roles: ["administrativo"] },
  { clave: "rollos", etiqueta: "Rollos almacenados", ruta: "/rollos", disponible: true, roles: ["administrativo", "admin_inventario"] },
  { clave: "admin_inventario", etiqueta: "Inventario total", ruta: "/admin-inventario", disponible: true, roles: ["admin_inventario", "vendedor"] },
  { clave: "merma", etiqueta: "Merma", ruta: "/merma", disponible: true, roles: ["admin_inventario"] },
  { clave: "prestamos", etiqueta: "Préstamos entre empresas", ruta: "/prestamos", disponible: true, roles: ["admin_inventario"] },
  { clave: "reportes", etiqueta: "Reportes", ruta: "/reportes", disponible: true, roles: ["administrativo", "superadmin", "admin_inventario"] },
  { clave: "ia", etiqueta: "Asistente de IA", ruta: "/ia", disponible: true, roles: ["administrativo", "admin_inventario"] },
  { clave: "produccion", etiqueta: "Registrar Producción", ruta: "/produccion", disponible: true, notificable: true, roles: ["jefe_planta"] },
  { clave: "merma_planta", etiqueta: "Merma", ruta: "/merma-planta", disponible: true, roles: ["jefe_planta"] },
  { clave: "hoja_vida", etiqueta: "Hoja de Vida", ruta: "/hoja-vida", disponible: true, roles: ["administrativo", "admin_inventario"] },
  { clave: "usuarios", etiqueta: "Administrar usuarios", ruta: "/usuarios", disponible: true, roles: ["superadmin"] },
  // Por permiso (lo da el superadmin a la cuenta), no por rol.
  { clave: "precios", etiqueta: "Lista de precios", ruta: "/precios", disponible: true, permiso: "precios" },
];

export default function BarraLateral({ sesion, onCerrarSesion, notificaciones = 0 }: Props) {
  const location = useLocation();
  const avisosApartados = useContext(ApartadosPorEnviarContexto);
  const apartadosPorEnviar = avisosApartados.porEnviar;
  const esEncargadaBodega = sesion?.rol === "administrativo";
  const trasladosRollos = useContext(TrasladosRollosContexto);
  const productosSinCodigo = useContext(ProductosSinCodigoContexto);
  const alertasImportacion = useContext(AlertasImportacionContexto);
  const mermaPorRevisar = useContext(MermaPorRevisarContexto);
  const pedirMaterial = useContext(PedirMaterialContexto);
  const [verPedir, setVerPedir] = useState(false);
  const pedirRef = useRef<HTMLDivElement>(null);
  // El aviso abierto se cierra con Esc o tocando fuera de él.
  useEffect(() => {
    if (!verPedir) return;
    const alTecla = (e: KeyboardEvent) => { if (e.key === "Escape") setVerPedir(false); };
    const alTocar = (e: PointerEvent) => {
      if (pedirRef.current && !pedirRef.current.contains(e.target as Node)) setVerPedir(false);
    };
    document.addEventListener("keydown", alTecla);
    document.addEventListener("pointerdown", alTocar);
    return () => { document.removeEventListener("keydown", alTecla); document.removeEventListener("pointerdown", alTocar); };
  }, [verPedir]);
  // La encargada (su bodega) y Admin Inventario (todas): cotizaciones a las que les falta material que nadie ha mandado.
  const esAdminInventario = sesion?.rol === "admin_inventario";
  const veAviso = sesion?.rol === "administrativo" || esAdminInventario;
  const cotizacionesPorPedir = veAviso ? pedirMaterial.filter((c) => c.porPedir) : [];
  const yaPedidas = veAviso ? pedirMaterial.filter((c) => !c.porPedir) : [];
  const rutaPedir = esAdminInventario ? "/admin-inventario" : "/bodegas";
  const formato = (n: number) => n.toLocaleString("es-CO", { maximumFractionDigits: 2 });
  const totales = totalesPorCodigo([...cotizacionesPorPedir, ...yaPedidas]);
  // En la misma bodega hay de la otra empresa: se puede prestar en vez de pedir traslado.
  const deLaOtraEmpresa = (l: { codigo: string; otraEmpresa: string; otraEmpresaAqui: number; unidad: "m" | "und" }, bodega: string) =>
    l.otraEmpresa && l.otraEmpresaAqui > 0.005
      ? <em className="barra-pedir-otra">En {bodega || "tu bodega"} hay {formato(l.otraEmpresaAqui)}{l.unidad === "m" ? " m" : ""} de {l.codigo} de {EMPRESAS[l.otraEmpresa] || l.otraEmpresa} (otra empresa)</em>
      : null;
  const dondeHay = (detalle: string) => {
    const donde = detalle.match(/\(([^)]*)\)/)?.[1];
    return donde ? `Hay en ${donde.replace(/^hay en /, "")}` : "No hay en otra bodega";
  };
  const modulosVisibles = MODULOS.filter((modulo) => (modulo.permiso
    ? (sesion?.permisos || []).includes(modulo.permiso)
    : !modulo.roles || modulo.roles.includes(sesion?.rol ?? "")));

  return (
    <aside className="barra-lateral">
      <div className="barra-marca"><span className="barra-marca-icono">◆</span> Arquitejas</div>
      {(sesion?.bodegas?.length ?? 0) > 1 ? (
        <SelectorBodega rol={sesion?.rol || ""} bodegaId={sesion?.bodegaId ?? null} bodegas={sesion?.bodegas || []} />
      ) : (
        <p className="barra-bodega">{sesion?.bodegaNombre || "—"}</p>
      )}
      <nav className="barra-nav">
        {modulosVisibles.map((modulo) => modulo.disponible && (
          <div key={modulo.clave} className="barra-item-grupo">
            <Link to={modulo.ruta} className={`barra-item ${location.pathname === modulo.ruta ? "barra-item-activo" : ""}`}>
              <span>{modulo.etiqueta}</span>
              {modulo.notificable && notificaciones > 0 && <span className="barra-notificacion">{notificaciones}</span>}
              {modulo.clave === "apartados" && sesion?.rol === "administrativo" && apartadosPorEnviar > 0 && (
                <span className="barra-notificacion" title="Cotizaciones aprobadas por enviar a producción">{apartadosPorEnviar}</span>
              )}
              {modulo.clave === "apartados" && sesion?.rol === "admin_inventario" && alertasImportacion > 0 && (
                <span className="barra-notificacion barra-notificacion-aviso" title="Cotizaciones esperando tu decisión: necesitan material de una importación que solo se vende en rollo completo">
                  ⚠ {alertasImportacion}
                </span>
              )}
              {modulo.clave === "merma" && mermaPorRevisar > 0 && (
                <span className="barra-notificacion barra-notificacion-aviso" title="Rollos que terminaron con más de 25 m de merma, por revisar">
                  ⚠ {mermaPorRevisar} por revisar
                </span>
              )}
              {modulo.clave === "admin_inventario" && sesion?.rol === "admin_inventario" && trasladosRollos > 0 && (
                <span className="barra-notificacion" title="Pedidos entre bodegas que todavía no llegan">{trasladosRollos}</span>
              )}
              {modulo.clave === "admin_inventario" && sesion?.rol === "admin_inventario" && productosSinCodigo > 0 && (
                <span className="barra-notificacion barra-notificacion-aviso" title="Productos de producción a los que les falta el código"
                  aria-label={`${productosSinCodigo} ${productosSinCodigo === 1 ? "producto" : "productos"} sin código`}>
                  {productosSinCodigo} sin código
                </span>
              )}
            </Link>
            {modulo.clave === "inventario" && <p className="barra-item-nota">Productos · Movimientos · Historial</p>}
          </div>
        ))}
      </nav>
      {esEncargadaBodega && avisosApartados.aprobadas.length > 0 && (
        <Link to="/apartados" className="barra-aviso-aprobacion">
          ✓ Aprobada{avisosApartados.aprobadas.length === 1 ? "" : "s"}, enviar a producción: <strong>{avisosApartados.aprobadas.join(", ")}</strong>
        </Link>
      )}
      {esEncargadaBodega && avisosApartados.despachos.length > 0 && (
        <Link to="/apartados" className="barra-aviso-aprobacion">
          🚚 Despacho autorizado, dar salida: <strong>{avisosApartados.despachos.join(", ")}</strong>
        </Link>
      )}
      {(cotizacionesPorPedir.length > 0 || yaPedidas.length > 0) && (
        <div className="barra-pedir" ref={pedirRef}>
          <button type="button" className={`barra-pedir-boton ${cotizacionesPorPedir.length ? "" : "barra-pedir-boton-ok"}`}
            onClick={() => setVerPedir((v) => !v)} aria-expanded={verPedir}>
            {cotizacionesPorPedir.length
              ? <>⚠ Pide material: <strong>{cotizacionesPorPedir.length}</strong> cotizaci{cotizacionesPorPedir.length === 1 ? "ón" : "ones"}</>
              : <>⏳ Material pedido: {yaPedidas.length} cotizaci{yaPedidas.length === 1 ? "ón" : "ones"}</>}
          </button>
          {verPedir && (
            <div className="barra-pedir-panel" role="dialog" aria-label="Material por pedir">
              <div className="barra-pedir-cabeza">
                <strong>Material para sustentar cotizaciones</strong>
                <button type="button" onClick={() => setVerPedir(false)} aria-label="Cerrar">✕</button>
              </div>
              <p className="barra-pedir-ayuda">
                {esAdminInventario
                  ? <>A estas cotizaciones les falta material en su bodega y nadie lo ha mandado. Pídelo en
                    <strong> Inventario total</strong> (Pedir) a la bodega que lo tiene.</>
                  : <>A estas cotizaciones les falta material en tu bodega y nadie lo ha mandado. Pídelo en
                    <strong> Bodegas</strong> (Solicitar) a la bodega que lo tiene; escribe el número de la cotización al pedirlo.</>}
              </p>
              <div className="barra-pedir-totales">
                <strong>Total por código</strong>
                <ul>
                  {totales.map((t) => {
                    const u = t.unidad === "m" ? " m" : "";
                    return (
                      <li key={t.codigo + t.empresa + t.unidad} className={t.porPedir > 0.005 ? "" : "barra-pedir-total-ok"}>
                        <div>
                          <strong>{t.codigo}</strong>{esAdminInventario && t.bodegaNombre ? <> para <strong>{t.bodegaNombre}</strong></> : null}{" · "}
                          {t.porPedir > 0.005
                            ? <>pide <strong>{formato(t.porPedir)}{u}</strong> · sugerido <strong>{formato(t.sugerido)}{u}</strong></>
                            : <>ya pedido todo</>}
                        </div>
                        <span>
                          Faltan {formato(t.falta)}{u} para {t.cotizaciones.join(", ")}
                          {t.yaPedido > 0.005 ? ` · ya pediste ${formato(t.yaPedido)}${u}` : ""} · {dondeHay(t.detalle)}
                        </span>
                        {deLaOtraEmpresa(t, t.bodegaNombre)}
                      </li>
                    );
                  })}
                </ul>
              </div>
              {[...cotizacionesPorPedir, ...yaPedidas].map((c) => (
                <div key={c.id} className={`barra-pedir-cot ${c.porPedir ? "" : "barra-pedir-cot-ok"}`}>
                  <div>
                    <strong>{c.numeroCotizacion}</strong> · {c.cliente || "sin cliente"}
                    {esAdminInventario && c.bodegaNombre ? <> · {c.bodegaNombre}</> : null}
                  </div>
                  <ul>
                    {c.lineas.map((l) => (
                      <li key={l.codigo + l.empresa}>
                        {l.porPedir > 0.005
                          ? <>Pide <strong>{formato(l.porPedir)}{l.unidad === "m" ? " m" : ""}</strong> de {l.codigo}</>
                          : <>Ya pediste {formato(l.yaPedido)}{l.unidad === "m" ? " m" : ""} de {l.codigo}: falta que la otra bodega lo despache</>}
                        <span>
                          {dondeHay(l.detalle)}
                          {l.porPedir > 0.005 && l.yaPedido > 0 ? ` · ya pediste ${formato(l.yaPedido)}` : ""}
                        </span>
                        {deLaOtraEmpresa(l, c.bodegaNombre)}
                        {l.autorizacion && <em className="barra-pedir-autorizacion">⚠ {l.autorizacion}</em>}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              <div className="barra-pedir-acciones">
                <Link to={rutaPedir} onClick={() => setVerPedir(false)}>{esAdminInventario ? "Ir a Inventario total a pedirlo" : "Ir a Bodegas a pedirlo"}</Link>
                <Link to="/apartados" onClick={() => setVerPedir(false)}>Ver en Apartados</Link>
              </div>
            </div>
          )}
        </div>
      )}
      <button type="button" className="barra-boton-salir" onClick={onCerrarSesion}>Cerrar sesión</button>
    </aside>
  );
}
