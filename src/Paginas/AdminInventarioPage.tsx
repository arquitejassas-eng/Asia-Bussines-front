import { Fragment, useState } from "react";
import BarraLateral from "../Componentes/BarraLateral";
import { formatearFechaColombia } from "../Utils/fechas";
import { SIN_COLOR, useControladorAdminInventario } from "../Componentes/AdminInventario";
import { ESTADOS_ROLLO } from "../Componentes/Rollos";
import { claseColorMaterial } from "../Utils/colorRollo";
import Paginacion from "../Componentes/Paginacion";
import PanelBuscarRollos from "../Componentes/PanelBuscarRollos";
import ModalHistorialRollo from "../Componentes/ModalHistorialRollo";
import { useHistorialRollo } from "../Hooks/useHistorialRollo";
import { useSalidaExternaRollo } from "../Hooks/useSalidaExternaRollo";
import ModalSalidaExternaRollo from "../Componentes/ModalSalidaExternaRollo";
import CeldaApartado from "../Componentes/CeldaApartado";
import PanelResumenProductos from "../Componentes/PanelResumenProductos";
import NotaEditable from "../Componentes/NotaEditable";
import PanelAdminUnidadesFamilia from "../Componentes/PanelAdminUnidadesFamilia";
import PanelNuevoProducto from "../Componentes/PanelNuevoProducto";
import PanelEntradaProducto from "../Componentes/PanelEntradaProducto";
import PanelEliminarProducto from "../Componentes/PanelEliminarProducto";
import PanelTrasladosRollos from "../Componentes/PanelTrasladosRollos";
import PanelProductosSinCodigo from "../Componentes/PanelProductosSinCodigo";
import PanelRollosPrestados from "../Componentes/PanelRollosPrestados";
import ModalPedirTraslado from "../Componentes/ModalPedirTraslado";
import ModalPedirProducto, { type ProductoParaPedir } from "../Componentes/ModalPedirProducto";
import ModalCorregirRollo from "../Componentes/ModalCorregirRollo";
import { IconoDescargar } from "../Componentes/Iconos";
import { pasoDelTraslado } from "../Componentes/AvisosTrasladosRollos";
import { exportarArregloAExcel } from "../Utils/exportarExcel";
import { EMPRESAS, FILTRO_SIN_EMPRESA, nombreEmpresa } from "../Utils/empresas";
import { formatearCalibre } from "../Utils/calibre";
import { textoKilos } from "../Utils/kilos";
import "../Style/Inventario.css";
import "../Style/Rollos.css";
import type { AlmacenGlobal, Sesion } from "../types/dominio";

const formatoNumero = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });

const ETIQUETAS_ESTADO_ENVIO: Record<string, string> = {
  pendiente_confirmacion: "Pendiente de confirmar",
  recibido: "Recibido",
  no_llego: "No llegó",
};

/** Metros de una empresa en un código: lo libre (como STOCK ARQUITEJAS /
 * STOCK ASIA del Excel) y, si hay algo apartado, el físico y lo apartado. */
function CeldaEmpresa({ metros }: { metros?: { fisico: number; reservado: number; libre: number } }) {
  if (!metros) return <td className="rollos-texto-ayuda">—</td>;
  return (
    <td>
      <strong className={metros.libre < 0 ? "u-rojo" : undefined}>{metros.libre} m</strong>
      {metros.reservado > 0 && (
        <span className="rollos-texto-ayuda u-bloque-sin-margen">
          Físico {metros.fisico} m<br />Apartado {metros.reservado} m
        </span>
      )}
    </td>
  );
}

function AdminInventarioPage({ sesion, onCerrarSesion, almacen }: { sesion: Sesion; onCerrarSesion: () => void; almacen: AlmacenGlobal }) {
  const c = useControladorAdminInventario(sesion, almacen);
  // Pedidos entre bodegas (rollos y productos; solo llegan para Admin Inventario).
  const trasladosRollos = almacen?.trasladosRollos || [];
  // Los productos pedidos solo van en el aviso; el resumen de rollos usa los rollos.
  const soloRollos = trasladosRollos.filter((t) => t.rolloId != null);
  const trasladoDelRollo = new Map(soloRollos.map((t) => [t.rolloId as number, t]));
  const enTrasladoPorCodigo = soloRollos.reduce<Record<string, number>>((cuenta, t) => {
    cuenta[t.codigo] = (cuenta[t.codigo] || 0) + 1;
    return cuenta;
  }, {});
  function verCodigoEnResumen(codigo: string) {
    c.buscarResumenRollos(codigo);
    if (c.codigoRolloExpandido !== codigo) c.alternarExpandirCodigoRollo(codigo);
    document.getElementById("resumen-rollos")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  const marcados = c.formularioEnvio.rollosSeleccionados.length;
  // En el orden en que se fueron marcando.
  const rollosMarcados = c.formularioEnvio.rollosSeleccionados
    .map((id) => c.misRollos.find((r) => r.id === id))
    .filter((r): r is (typeof c.misRollos)[number] => r !== undefined);
  // "Ver historial" de cada rollo del resumen por código (Admin Inventario).
  const historial = useHistorialRollo<(typeof c.rollosDelCodigoExpandido)[number]>();
  // "Salida externa" de cada rollo: sale completo a otra empresa y no vuelve.
  const salida = useSalidaExternaRollo<(typeof c.rollosDelCodigoExpandido)[number]>(c.recargarRollosExpandido);
  const bodegas = c.comparativo.bodegas;
  const [mostrarAdminUnidades, setMostrarAdminUnidades] = useState(false);
  // Rollo que Admin Inventario pide de una bodega para otra (y el aviso de que quedó pedido).
  const [productoAPedir, setProductoAPedir] = useState<ProductoParaPedir | null>(null);
  const [rolloAPedir, setRolloAPedir] = useState<{ id: number; identificadorRollo: string; bodegaId: number | null; metrosDisponibles: number } | null>(null);
  const [avisoPedido, setAvisoPedido] = useState("");
  const [rolloACorregir, setRolloACorregir] = useState<{ id: number; identificadorRollo: string; metrosDisponibles: number } | null>(null);


  function exportarResumenRollos() {
    // Mismas columnas por empresa en todas las filas (AR, ABG y, si hay, sin empresa).
    const siglasEmpresa = [...new Set([...Object.keys(EMPRESAS), ...c.comparativo.rollos.flatMap((f) => Object.keys(f.porEmpresa))])];
    const filas = c.comparativo.rollos.map((f) => {
      const fila: Record<string, string | number> = {
        Código: f.codigo, Descripción: f.descripcion, Color: f.colorMaterial || "Sin color", Calibre: f.calibre,
      };
      for (const b of bodegas) {
        fila[`${b.nombre} (m)`] = f.porBodega[b.id] ?? 0;
        fila[`${b.nombre} (rollos)`] = f.cantidadPorBodega[b.id] ?? 0;
        fila[`${b.nombre} apartado (m)`] = f.reservadoPorBodega[b.id] ?? 0;
        fila[`${b.nombre} libre (m)`] = f.librePorBodega[b.id] ?? (f.porBodega[b.id] ?? 0);
      }
      fila["Total empresa (m)"] = f.total;
      fila["Apartado (m)"] = f.reservadoTotal;
      fila["Libre para vender (m)"] = f.libreTotal;
      for (const sigla of siglasEmpresa) {
        const nombre = sigla ? EMPRESAS[sigla] || sigla : "Sin empresa";
        const m = f.porEmpresa[sigla];
        fila[`${nombre} físico (m)`] = m?.fisico ?? 0;
        fila[`${nombre} apartado (m)`] = m?.reservado ?? 0;
        fila[`${nombre} libre (m)`] = m?.libre ?? 0;
      }
      fila["Total rollos"] = f.cantidadTotal;
      fila["Peso actual (t)"] = f.pesoActualTotal;
      fila["Rollos sin peso actual"] = f.rollosSinPesoActual;
      return fila;
    });
    const sufijoEmpresa = c.empresaResumen ? `_${c.empresaResumen === FILTRO_SIN_EMPRESA ? "Sin_empresa" : c.empresaResumen}` : "";
    exportarArregloAExcel(filas, `Resumen_Rollos_Por_Codigo${sufijoEmpresa}.xlsx`, "Rollos por código");
  }

  function exportarResumenProductos() {
    const filas = c.comparativo.productos.map((f) => {
      const fila: Record<string, string | number> = { Código: f.codigo, Descripción: f.descripcion, Calibre: f.calibre };
      for (const b of bodegas) {
        fila[b.nombre] = f.porBodega[b.id] ?? 0;
        fila[`${b.nombre} apartado`] = f.reservadoPorBodega[b.id] ?? 0;
      }
      for (const sigla of ["AR", "ABG"]) {
        fila[EMPRESAS[sigla]] = f.porEmpresa[sigla]?.fisico ?? 0;
      }
      fila["Total empresa"] = f.total;
      fila["Apartado"] = f.reservadoTotal;
      fila["Libre para vender"] = f.libreTotal;
      return fila;
    });
    exportarArregloAExcel(filas, "Resumen_Productos_Por_Codigo.xlsx", "Productos por código");
  }

  return (
    <div className="layout-con-sidebar">
      <BarraLateral sesion={sesion} onCerrarSesion={onCerrarSesion} />

      <div className="layout-contenido">
        <div className="inventario-page">
          <div className="pagina-cabecera">
            <div className="pagina-cabecera-texto">
              <h1 className="inventario-titulo">Inventario total</h1>
            </div>
            {!c.soloLectura && !c.mostrarFormularioEnvio && (
              <div className="pagina-acciones">
                <button className="boton-terciario" aria-expanded={mostrarAdminUnidades}
                  onClick={() => setMostrarAdminUnidades((actual) => !actual)}>
                  {mostrarAdminUnidades ? "Ocultar" : "Administrar"} unidades por familia
                </button>
                <button className="inventario-boton" onClick={c.abrirFormularioEnvio}>
                  + Nuevo envío
                </button>
              </div>
            )}
          </div>

          {mostrarAdminUnidades && !c.mostrarFormularioEnvio && (
            <PanelAdminUnidadesFamilia
              unidadesFamilia={almacen?.unidadesFamilia || []}
              guardarUnidadFamilia={almacen?.guardarUnidadFamilia}
            />
          )}

          {c.mostrarFormularioEnvio && (
            <form className="inventario-form" onSubmit={c.crearEnvio} noValidate>
              <h2 className="inventario-form-subtitulo">Nuevo envío</h2>

              <div className="inventario-form-grid">
                <div>
                  <label>Bodega destino *</label>
                  <select
                    value={c.formularioEnvio.bodegaDestinoId}
                    onChange={(e) => c.actualizarCampoEnvio("bodegaDestinoId", e.target.value)}
                  >
                    <option value="">— Selecciona —</option>
                    {bodegas.map((b) => (
                      <option key={b.id} value={b.id}>{b.nombre}</option>
                    ))}
                  </select>
                </div>
              </div>

              <h3 className="inventario-form-subtitulo envio-seccion">Rollos que envías</h3>
              {c.cargandoPropio ? (
                <p className="inventario-cargando">Cargando...</p>
              ) : c.misRollos.length === 0 ? (
                <p className="inventario-carga-ayuda">No tienes rollos sin repartir en este momento.</p>
              ) : (
                <>
                  <div className="envio-busqueda">
                    <label htmlFor="envio-buscar-rollo">Buscar rollo</label>
                    <div className="inventario-buscador">
                      <input
                        id="envio-buscar-rollo"
                        type="search"
                        autoComplete="off"
                        placeholder="Referencia, código, color o kilos (ej. 4558)"
                        value={c.busquedaRollosEnvio}
                        onChange={(e) => c.setBusquedaRollosEnvio(e.target.value)}
                      />
                    </div>
                    <p className="envio-busqueda-ayuda" aria-live="polite">
                      {c.busquedaRollosEnvio
                        ? `${c.misRollosFiltrados.length} de ${c.misRollos.length} rollos`
                        : `${c.misRollos.length} rollos sin repartir`}
                      {c.busquedaRollosEnvio && (
                        <button type="button" className="envio-limpiar" onClick={() => c.setBusquedaRollosEnvio("")}>Limpiar búsqueda</button>
                      )}
                    </p>
                  </div>

                  {/* Los marcados se ven siempre, busques lo que busques (como en Producción). */}
                  <div className={`envio-seleccion${marcados ? " activa" : ""}`} aria-live="polite">
                    {marcados === 0 ? (
                      <span>Toca un rollo para marcarlo. Puedes buscar otro y marcarlo también: se van sumando aquí.</span>
                    ) : (
                      <>
                        <div className="envio-seleccion-cabeza">
                          <strong>{marcados} rollo{marcados === 1 ? "" : "s"} marcado{marcados === 1 ? "" : "s"} para enviar</strong>
                          <button type="button" className="envio-limpiar" onClick={() => c.marcarRollosEnvio(c.formularioEnvio.rollosSeleccionados, false)}>
                            Desmarcar todos
                          </button>
                        </div>
                        <ul className="envio-marcados">
                          {rollosMarcados.map((r) => (
                            <li key={r.id}>
                              <span className="envio-ref">{r.identificadorRollo}</span>
                              <span className="envio-kilos">{r.pesoNeto != null ? `${formatoNumero.format(r.pesoNeto)} kg` : "—"}</span>
                              <span>{r.codigoInterno}</span>
                              <span>{formatoNumero.format(r.metrosDisponibles)} m</span>
                              <button type="button" className="envio-quitar" aria-label={`Quitar el rollo ${r.identificadorRollo}`}
                                onClick={() => c.alternarRolloEnvio(r.id)}>Quitar</button>
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                  </div>

                  {c.misRollosFiltrados.length === 0 ? (
                    <p className="envio-sin-resultados">
                      Ningún rollo coincide con «{c.busquedaRollosEnvio}». Revisa el número o escribe solo una parte
                      de la referencia o de los kilos.
                    </p>
                  ) : (
                    <div className="inventario-tabla-contenedor envio-tabla">
                      <table className="inventario-tabla">
                        <thead>
                          <tr>
                            <th className="envio-col-marca">
                              <input
                                type="checkbox"
                                aria-label="Marcar todos los rollos de la lista"
                                checked={c.misRollosFiltrados.every((r) => c.formularioEnvio.rollosSeleccionados.includes(r.id))}
                                onChange={(e) => c.marcarRollosEnvio(c.misRollosFiltrados.map((r) => r.id), e.target.checked)}
                              />
                            </th>
                            <th>Referencia</th>
                            <th className="envio-num">Kilos</th>
                            <th>Código interno</th>
                            <th>Color</th>
                            <th className="envio-num">Metros</th>
                          </tr>
                        </thead>
                        <tbody>
                          {c.misRollosFiltrados.map((r) => {
                            const marcado = c.formularioEnvio.rollosSeleccionados.includes(r.id);
                            return (
                              <tr key={r.id} className={`envio-fila${marcado ? " marcada" : ""}`} onClick={() => c.alternarRolloEnvio(r.id)}>
                                <td className="envio-col-marca">
                                  <input
                                    type="checkbox"
                                    aria-label={`Enviar el rollo ${r.identificadorRollo}`}
                                    checked={marcado}
                                    onClick={(e) => e.stopPropagation()}
                                    onChange={() => c.alternarRolloEnvio(r.id)}
                                  />
                                </td>
                                <td className="envio-ref">{r.identificadorRollo}</td>
                                <td className="envio-num envio-kilos">{r.pesoNeto != null ? `${formatoNumero.format(r.pesoNeto)} kg` : "—"}</td>
                                <td>{r.codigoInterno}</td>
                                <td>{r.colorMaterial || "—"}</td>
                                <td className="envio-num">{formatoNumero.format(r.metrosDisponibles)} m</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}

              <h3 className="inventario-form-subtitulo envio-seccion">Productos que envías (escribe la cantidad)</h3>
              {c.cargandoPropio ? (
                <p className="inventario-cargando">Cargando...</p>
              ) : c.misProductos.filter((p) => Number(p.stock) > 0).length === 0 ? (
                <p className="inventario-carga-ayuda">No tienes productos sin repartir en este momento.</p>
              ) : (
                <div className="inventario-tabla-contenedor">
                  <table className="inventario-tabla">
                    <thead>
                      <tr>
                        <th>Código</th>
                        <th>Empresa</th>
                        <th>Descripción</th>
                        <th>Stock disponible</th>
                        <th>Cantidad a enviar</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(c.misProductos as { id: number; codigo: string; empresa: string; descripcion: string; stock: number; familia: string }[])
                        .filter((p) => Number(p.stock) > 0).map((p) => (
                        <tr key={p.id}>
                          <td>{p.codigo}</td>
                          <td>{p.empresa ? nombreEmpresa(p.empresa) : "—"}</td>
                          <td>{p.descripcion}</td>
                          <td>{p.stock} {almacen?.unidadPorFamilia?.[p.familia] || ""}</td>
                          <td>
                            <input
                              type="number" min="0" max={p.stock}
                              step={almacen?.decimalesPorFamilia?.[p.familia] === false ? "1" : "any"}
                              className="u-ancho-6"
                              value={c.formularioEnvio.itemsProducto.find((it) => it.codigo === p.codigo && it.empresa === (p.empresa || ""))?.cantidad || ""}
                              onChange={(e) => c.actualizarCantidadProductoEnvio(p.codigo, p.empresa || "", e.target.value)}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="inventario-form-grid envio-observaciones">
                <div>
                  <label htmlFor="envio-observaciones">Observaciones</label>
                  <textarea
                    id="envio-observaciones"
                    rows={2}
                    placeholder="Ej. va en la mula de la tarde"
                    value={c.formularioEnvio.observaciones}
                    onChange={(e) => c.actualizarCampoEnvio("observaciones", e.target.value)}
                  />
                </div>
              </div>

              {c.errorFormularioEnvio && <p className="inventario-error">{c.errorFormularioEnvio}</p>}

              <div className="inventario-form-botones">
                <button type="submit" className="inventario-boton" disabled={c.guardandoEnvio}>
                  {c.guardandoEnvio ? "Enviando..." : "Enviar"}
                </button>
                <button type="button" className="inventario-boton-cancelar" onClick={c.cerrarFormularioEnvio}>
                  Cancelar
                </button>
              </div>
            </form>
          )}

          {!c.mostrarFormularioEnvio && (
            <>
              <PanelProductosSinCodigo productos={almacen?.productosSinCodigo || []}
                alCambiar={() => Promise.all([almacen?.refrescarProductosSinCodigo(), c.cargarComparativo(true)]).then(() => undefined)} />
              <PanelRollosPrestados alCambiar={() => c.cargarComparativo(true)} />
              {avisoPedido && <p className="sincodigo-listo u-solo-abajo-100" role="status">{avisoPedido}</p>}
              {salida.avisoSalidaExterna && (
                <p className="sincodigo-listo u-solo-abajo-100" role="status">{salida.avisoSalidaExterna}</p>
              )}
              {productoAPedir && (
                <ModalPedirProducto producto={productoAPedir} bodegas={bodegas} alCerrar={() => setProductoAPedir(null)}
                  alPedir={(mensaje) => {
                    setProductoAPedir(null); setAvisoPedido(mensaje); void almacen?.refrescarTrasladosRollos();
                    window.scrollTo({ top: 0, behavior: "smooth" });
                  }} />
              )}
              {rolloAPedir && (
                <ModalPedirTraslado rollo={rolloAPedir} bodegas={bodegas} alCerrar={() => setRolloAPedir(null)}
                  alPedir={(mensaje) => {
                    setRolloAPedir(null); setAvisoPedido(mensaje); void almacen?.refrescarTrasladosRollos();
                    window.scrollTo({ top: 0, behavior: "smooth" });
                  }} />
              )}
              {rolloACorregir && (
                <ModalCorregirRollo rollo={rolloACorregir} alCerrar={() => setRolloACorregir(null)}
                  alGuardar={(mensaje) => {
                    setRolloACorregir(null); setAvisoPedido(mensaje);
                    void c.recargarRollosExpandido(); void c.cargarComparativo(true);
                    window.scrollTo({ top: 0, behavior: "smooth" });
                  }} />
              )}
              <PanelTrasladosRollos traslados={trasladosRollos} verCodigo={verCodigoEnResumen} />

              {/* ================== RESUMEN: TOTAL POR CÓDIGO EN TODA LA EMPRESA ================== */}
              <div id="resumen-rollos" className="seccion-cabecera">
                <div>
                  <h2>Rollos en toda la empresa</h2>
                  <p>Total por código, sumando todas las bodegas.</p>
                </div>
                {c.comparativo.rollos.length > 0 && (
                  <button className="boton-terciario" onClick={exportarResumenRollos}>
                    <IconoDescargar /> Exportar a Excel
                  </button>
                )}
              </div>
              <PanelBuscarRollos bodegas={bodegas} empresa={c.empresaResumen} setEmpresa={c.setEmpresaResumen} conHistorial={!c.soloLectura}
                rollosEnTraslado={new Set(trasladoDelRollo.keys())}
                pedirTraslado={c.soloLectura ? undefined : (rollo) => { setAvisoPedido(""); setRolloAPedir(rollo); }} />
              {c.errorComparativo && <p className="inventario-error">{c.errorComparativo}</p>}
              {c.cargandoComparativo ? (
                <p className="inventario-cargando">Cargando...</p>
              ) : (
                <>
                  <div className="inventario-buscador u-fila-flexible-centrada">
                    <input
                      type="text"
                      placeholder="Buscar por código o descripción..."
                      value={c.busquedaResumenRollos}
                      onChange={(e) => c.buscarResumenRollos(e.target.value)}
                      className="u-crece-240"
                    />
                    <select aria-label="Filtrar por color" value={c.colorResumenRollos}
                      onChange={(e) => c.filtrarColorResumenRollos(e.target.value)} className="u-no-crece">
                      <option value="">Todos los colores</option>
                      {c.coloresResumenRollos.map((color) => <option key={color} value={color}>{color.charAt(0).toUpperCase() + color.slice(1)}</option>)}
                      <option value={SIN_COLOR}>Sin color</option>
                    </select>
                  </div>
                  <div className="inventario-tabla-contenedor inventario-tabla-fija">
                    <table className="inventario-tabla">
                      <thead>
                        <tr>
                          <th></th>
                          <th>Código (rollo)</th>
                          <th>Descripción</th>
                          <th>Color</th>
                          <th>Calibre</th>
                          {bodegas.map((b) => <th key={b.id}>{b.nombre}</th>)}
                          <th>Total empresa</th>
                          {!c.empresaResumen && <th>Arquitejas</th>}
                          {!c.empresaResumen && <th>Asia</th>}
                          <th>Peso actual (t)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {c.rollosResumenPagina.length === 0 ? (
                          <tr><td colSpan={bodegas.length + (c.empresaResumen ? 7 : 9)} className="inventario-vacio">
                            {c.busquedaResumenRollos || c.colorResumenRollos ? "Sin resultados para tu búsqueda." : "Sin datos."}
                          </td></tr>
                        ) : (
                          c.rollosResumenPagina.map((f) => {
                            const colorClase = claseColorMaterial(f.colorMaterial);
                            const expandido = c.codigoRolloExpandido === f.codigo;
                            return (
                              <Fragment key={f.codigo}>
                                <tr className={`rollos-color-${colorClase} rollos-fila-color`}>
                                  <td>
                                    <button
                                      type="button"
                                      className="rollos-boton-secundario admin-inv-boton-corto"
                                      onClick={() => c.alternarExpandirCodigoRollo(f.codigo)}
                                      title="Ver cada rollo individual y su peso"
                                    >
                                      {expandido ? "▲" : "▼"}
                                    </button>
                                  </td>
                                  <td>
                                    {f.codigo}
                                    {enTrasladoPorCodigo[f.codigo] > 0 && (
                                      <span className="traslados-rollos-marca" title="Rollos de este código pedidos entre bodegas">
                                        ⇄ {enTrasladoPorCodigo[f.codigo]} en traslado
                                      </span>
                                    )}
                                    {f.rollosConNota > 0 && (
                                      <span className="resumen-nota">✎ {f.rollosConNota} con nota</span>
                                    )}
                                  </td>
                                  <td>{f.descripcion || "—"}</td>
                                  <td>
                                    <span className={`rollos-color-etiqueta color-${colorClase}`}>
                                      <span className="rollos-color-muestra" aria-hidden="true" />
                                      {f.colorMaterial || "Sin color"}
                                    </span>
                                  </td>
                                  <td>{f.calibre || "—"}</td>
                                  {bodegas.map((b) => {
                                    const cant = f.cantidadPorBodega[b.id] ?? 0;
                                    return (
                                      <td key={b.id}>
                                        {f.porBodega[b.id] ?? 0} m
                                        <br />
                                        <span className="rollos-texto-ayuda u-sin-margen">
                                          {cant} rollo{cant === 1 ? "" : "s"}
                                        </span>
                                        <CeldaApartado reservado={f.reservadoPorBodega[b.id]} libre={f.librePorBodega[b.id]} unidad=" m" />
                                      </td>
                                    );
                                  })}
                                  <td>
                                    <strong>{f.total} m</strong>
                                    <br />
                                    <span className="rollos-texto-ayuda u-sin-margen">
                                      {f.cantidadTotal} rollo{f.cantidadTotal === 1 ? "" : "s"}
                                    </span>
                                    <CeldaApartado reservado={f.reservadoTotal} libre={f.libreTotal} unidad=" m" />
                                  </td>
                                  {!c.empresaResumen && ["AR", "ABG"].map((sigla) => <CeldaEmpresa key={sigla} metros={f.porEmpresa[sigla]} />)}
                                  <td>
                                    {f.pesoActualTotal} t
                                    {f.rollosSinPesoActual > 0 && (
                                      <>
                                        <br />
                                        <span
                                          className="rollos-texto-ayuda u-sin-margen"
                                          title="El calibre de estos rollos no está en la tabla de equivalencias de espesor (metros por tonelada), así que no se puede calcular su peso."
                                        >
                                          no incluye {f.rollosSinPesoActual} rollo{f.rollosSinPesoActual === 1 ? "" : "s"}:
                                          {" "}{f.calibre ? `calibre ${formatearCalibre(f.calibre)}` : "calibre vacío"} sin equivalencia
                                        </span>
                                      </>
                                    )}
                                  </td>
                                </tr>
                                {expandido && (
                                  <tr>
                                    <td colSpan={bodegas.length + (c.empresaResumen ? 7 : 9)} className="u-sin-relleno">
                                      {c.cargandoRollosExpandido ? (
                                        <p className="inventario-cargando">Cargando rollos...</p>
                                      ) : (
                                        <table className="rollos-tabla rollos-del-codigo u-vertical-050">
                                          <thead>
                                            <tr>
                                              <th>Bodega</th>
                                              <th>Referencia</th>
                                              <th>Empresa</th>
                                              <th>Peso neto (kg)</th>
                                              <th>Peso actual (kg)</th>
                                              <th>Metros disponibles</th>
                                              <th>Metros consumidos</th>
                                              <th>Merma</th>
                                              <th>Metros de más</th>
                                              <th>Ingreso</th>
                                              <th>Nota</th>
                                              <th>Estado</th>
                                            </tr>
                                          </thead>
                                          <tbody>
                                            {c.rollosDelCodigoExpandido.map((rollo) => (
                                              <tr key={rollo.id}>
                                                <td>{bodegas.find((b) => b.id === rollo.bodegaId)?.nombre || "—"}</td>
                                                <td>{rollo.identificadorRollo}</td>
                                                <td>{nombreEmpresa(rollo.empresa)}</td>
                                                <td><strong>{textoKilos(rollo.pesoNeto)}</strong></td>
                                                <td>{textoKilos(rollo.pesoActualToneladas, true)}</td>
                                                <td>{rollo.metrosDisponibles}</td>
                                                <td>{rollo.metrosConsumidos}</td>
                                                <td>{rollo.mermaMetros ? `${rollo.mermaMetros} m` : "—"}</td>
                                                <td>{rollo.sobranteMetros ? `${rollo.sobranteMetros} m` : "—"}</td>
                                                <td>{formatearFechaColombia(rollo.fechaIngreso, false)}</td>
                                                <td>
                                                  <NotaEditable nota={rollo.nota} etiqueta={rollo.identificadorRollo}
                                                    alGuardar={c.soloLectura ? undefined : (nota) => c.guardarNotaRollo(rollo.id, nota)} />
                                                </td>
                                                <td>
                                                  <span className={`rollos-estado-badge estado-${rollo.estado}`}>
                                                    {(ESTADOS_ROLLO as Record<string, string>)[rollo.estado]}
                                                  </span>
                                                  {trasladoDelRollo.has(rollo.id) && (() => {
                                                    const t = trasladoDelRollo.get(rollo.id)!;
                                                    return (
                                                      <span className={`traslados-rollos-paso paso-${t.estado}`}>
                                                        {pasoDelTraslado(t)}{t.cotizacion ? ` · Cotización ${t.cotizacion}` : ""}
                                                      </span>
                                                    );
                                                  })()}
                                                  {!c.soloLectura && (
                                                    <button type="button" className="rollos-boton-secundario buscar-rollos-historial"
                                                      onClick={() => historial.abrirHistorial(rollo)}>
                                                      Ver historial
                                                    </button>
                                                  )}
                                                  {!c.soloLectura && rollo.metrosDisponibles > 0 && rollo.bodegaId != null
                                                    && !trasladoDelRollo.has(rollo.id) && (
                                                    <button type="button" className="rollos-boton-secundario buscar-rollos-historial"
                                                      onClick={() => { setAvisoPedido(""); setRolloAPedir(rollo); }}>
                                                      Pedir para otra bodega
                                                    </button>
                                                  )}
                                                  {!c.soloLectura && rollo.metrosDisponibles > 0 && rollo.bodegaId != null
                                                    && !trasladoDelRollo.has(rollo.id) && (
                                                    <button type="button" className="rollos-boton-secundario buscar-rollos-historial"
                                                      onClick={() => salida.abrirSalidaExterna(rollo)}>
                                                      Salida externa
                                                    </button>
                                                  )}
                                                  {!c.soloLectura && (
                                                    <button type="button" className="rollos-boton-secundario buscar-rollos-historial"
                                                      onClick={() => { setAvisoPedido(""); setRolloACorregir(rollo); }}>
                                                      Corregir rollo
                                                    </button>
                                                  )}
                                                </td>
                                              </tr>
                                            ))}
                                          </tbody>
                                        </table>
                                      )}
                                    </td>
                                  </tr>
                                )}
                              </Fragment>
                            );
                          })
                        )}
                      </tbody>
                      {c.comparativo.rollos.length > 0 && (
                        <tfoot>
                          <tr>
                            <td colSpan={5}><strong>Peso actual por bodega (t)</strong></td>
                            {bodegas.map((b) => (
                              <td key={b.id}><strong>{c.comparativo.pesoActualTotalPorBodega[b.id] ?? 0} t</strong></td>
                            ))}
                            <td></td>
                            {!c.empresaResumen && ["AR", "ABG"].map((sigla) => (
                              <td key={sigla}><strong>{(c.comparativo.totalesPorEmpresa[sigla]?.libre ?? 0).toLocaleString("es-CO", { maximumFractionDigits: 2 })} m</strong></td>
                            ))}
                            <td><strong>{c.comparativo.pesoActualTotalGeneral} t</strong></td>
                          </tr>
                        </tfoot>
                      )}
                    </table>
                  </div>
                  <Paginacion paginacion={c.paginacionRollos} alCambiarPagina={c.setPaginaRollos} etiqueta="códigos" />
                  {salida.rolloParaSalidaExterna && <ModalSalidaExternaRollo {...salida} />}
                  {historial.rolloParaHistorial && (
                    <ModalHistorialRollo
                      rolloParaHistorial={historial.rolloParaHistorial}
                      cerrarHistorial={historial.cerrarHistorial}
                      ESTADOS_ROLLO={ESTADOS_ROLLO}
                      cargandoHistorial={historial.cargandoHistorial}
                      errorHistorial={historial.errorHistorial}
                      historialRollo={historial.historialRollo}
                    />
                  )}
                  {c.comparativo.rollosSinPesoActualTotal > 0 && (
                    <p className="inventario-carga-ayuda u-arriba-025">
                      ⚠ {c.comparativo.rollosSinPesoActualTotal} rollo{c.comparativo.rollosSinPesoActualTotal === 1 ? "" : "s"} no
                      {c.comparativo.rollosSinPesoActualTotal === 1 ? " está incluido" : " están incluidos"} en estos totales de peso
                      porque {c.comparativo.calibresSinEquivalencia.length === 1 ? "su calibre no está" : "sus calibres no están"} en
                      la tabla de equivalencias de espesor (metros por tonelada):{" "}
                      <strong>{c.comparativo.calibresSinEquivalencia.map((cal) => (cal ? formatearCalibre(cal) : "vacío")).join(", ")}</strong>.
                      {c.soloLectura ? "" : " Agrégalos en Recepción y Verificación → Administrar tablas de equivalencias."}
                    </p>
                  )}

                  {!c.soloLectura && (
                    <PanelNuevoProducto
                      bodegas={bodegas}
                      familias={(almacen?.unidadesFamilia || []).map((u) => u.familia)}
                      alCrear={() => c.cargarComparativo()}
                    />
                  )}
                  {!c.soloLectura && (
                    <PanelEntradaProducto bodegas={bodegas} alGuardar={() => c.cargarComparativo(true)} />
                  )}
                  {!c.soloLectura && (
                    <PanelEliminarProducto bodegas={bodegas} alEliminar={() => c.cargarComparativo(true)}
                      familias={(almacen?.unidadesFamilia || []).map((u) => u.familia)} />
                  )}
                  <div className="seccion-cabecera">
                    <div>
                      <h2>Productos en toda la empresa</h2>
                      <p>Mercancía por unidades, total por código sumando todas las bodegas.</p>
                    </div>
                    {c.comparativo.productos.length > 0 && (
                      <button className="boton-terciario" onClick={exportarResumenProductos}>
                        <IconoDescargar /> Exportar a Excel
                      </button>
                    )}
                  </div>
                  <div className="inventario-buscador">
                    <input
                      type="text"
                      placeholder="Buscar por código o descripción..."
                      value={c.busquedaResumenProductos}
                      onChange={(e) => c.buscarResumenProductos(e.target.value)}
                      className="u-crece-240"
                    />
                    <select aria-label="Filtrar de segunda" value={c.segundaResumenProductos}
                      onChange={(e) => c.filtrarSegundaResumenProductos(e.target.value)} className="u-no-crece">
                      <option value="">Primera y segunda</option>
                      <option value="segunda">Solo de segunda</option>
                      <option value="primera">Solo de primera</option>
                    </select>
                  </div>
                  <PanelResumenProductos
                    grupos={c.gruposResumenProductos}
                    bodegas={bodegas}
                    unidadPorFamilia={almacen?.unidadPorFamilia}
                    busqueda={c.busquedaResumenProductos}
                    alGuardarNota={c.soloLectura ? undefined : c.guardarNotaProducto}
                    alPedir={c.soloLectura ? undefined : (p) => { setAvisoPedido(""); setProductoAPedir(p); }}
                  />
                </>
              )}

              {!c.soloLectura && <h2 className="inventario-form-subtitulo">Envíos enviados</h2>}
              {c.soloLectura ? null : c.cargandoEnvios ? (
                <p className="inventario-cargando">Cargando...</p>
              ) : (
                <div className="inventario-tabla-contenedor">
                  <table className="inventario-tabla">
                    <thead>
                      <tr>
                        <th>Sale de</th>
                        <th>Destino</th>
                        <th>Contenido</th>
                        <th>Estado</th>
                        <th>Enviado</th>
                      </tr>
                    </thead>
                    <tbody>
                      {c.enviosEnviados.length === 0 ? (
                        <tr><td colSpan={5} className="inventario-vacio">No has creado envíos todavía.</td></tr>
                      ) : (
                        c.enviosEnviados.map((e) => (
                          <tr key={e.id}>
                            <td>Sin repartir{e.enviadoPor ? <><br /><small>{e.enviadoPor}</small></> : null}</td>
                            <td>{e.bodegaDestinoNombre || e.bodegaDestinoId}</td>
                            <td><ContenidoEnvio items={e.items} /></td>
                            <td>{ETIQUETAS_ESTADO_ENVIO[e.estado] || e.estado}</td>
                            <td>{formatearFechaColombia(e.fechaEnvio)}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

type ItemEnvio = { rolloId: number | null; descripcion: string; cantidad: number | null; productoCodigo: string | null };

/** Contenido de un envío ordenado: un renglón por material con cuántos rollos
 * van ("Lamina AZUL 0.38 · 13 rollos"), las referencias al abrir, y los
 * productos uno por renglón. */
function ContenidoEnvio({ items }: { items: ItemEnvio[] }) {
  const [abierto, setAbierto] = useState(false);
  const grupos = new Map<string, string[]>();
  for (const it of items.filter((i) => i.rolloId != null)) {
    const m = it.descripcion.match(/^(.*?)\s*\(rollo\s+(.+)\)\s*$/);
    const material = (m ? m[1] : it.descripcion).trim() || "Rollo";
    grupos.set(material, [...(grupos.get(material) ?? []), m ? m[2] : ""]);
  }
  const productos = items.filter((i) => i.rolloId == null);
  return (
    <div className="admin-inv-detalle">
      {[...grupos.entries()].map(([material, refs]) => (
        <div key={material}>
          <strong>{material}</strong> · {refs.length} rollo{refs.length === 1 ? "" : "s"}
          {abierto && refs.some(Boolean) && (
            <div className="admin-inv-detalle-nota">{refs.filter(Boolean).join(" · ")}</div>
          )}
        </div>
      ))}
      {productos.map((p, i) => (
        <div key={`p${i}`}>{p.cantidad} × <strong>{p.productoCodigo}</strong> {p.descripcion ? `· ${p.descripcion}` : ""}</div>
      ))}
      {grupos.size > 0 && (
        <button type="button" onClick={() => setAbierto((v) => !v)}
          className="admin-inv-detalle-enlace">
          {abierto ? "Ocultar rollos ▲" : "Ver rollos ▼"}
        </button>
      )}
    </div>
  );
}

export default AdminInventarioPage;
