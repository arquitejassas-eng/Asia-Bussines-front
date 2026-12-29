import { useCallback, useEffect, useState } from "react";
import { cotizacionPorPedirDesdeApi, type CotizacionPorPedir } from "./AvisosPedirMaterial";
import { api, ErrorApi } from "./Api";
import { apartadoDesdeApi, envioDesdeApi, solicitudDesdeApi } from "./Mapeo";
import { SIN_AVISOS_APARTADOS, type AvisosApartados } from "./AvisosApartados";
import { useUnidadesFamilia } from "../Hooks/useUnidadesFamilia";
import { useActualizacionAutomatica } from "../Hooks/useActualizacionAutomatica";
import { cotizacionesParaPlanta } from "../Utils/produccion";
import { trasladoRolloDesdeApi, type TrasladoRollo } from "./AvisosTrasladosRollos";
import { rolloPorRevisarDesdeApi, type RolloPorRevisar } from "./AvisosMerma";
import { productoSinCodigoDesdeApi, type ProductoSinCodigo } from "./AvisosProductosSinCodigo";
import type { Bodega, Envio, EnvioApi, Sesion, Solicitud, SolicitudApi } from "../types/dominio";

// Notificaciones de solicitudes/envíos entre bodegas: no hay push del
// servidor, así que se refrescan solas (useActualizacionAutomatica) mientras
// haya sesión, para que el badge de BarraLateral se entere sin recargar.

// Mismos estados que usa Produccion.ts para filtrar qué apartados cuentan
// como "pendientes de producción".
const ESTADOS_PRODUCCION_PENDIENTE = ["enviado_a_produccion", "en_produccion"];

export function useAlmacenGlobal(sesion: Sesion | null | undefined) {
  const [bodegas, setBodegas] = useState<Bodega[]>([]);
  const [solicitudes, setSolicitudes] = useState<Solicitud[]>([]);
  const [envios, setEnvios] = useState<Envio[]>([]);
  const { unidadesFamilia, unidadPorFamilia, decimalesPorFamilia, cargarUnidadesFamilia, guardarUnidadFamilia } = useUnidadesFamilia();

  const cargarBodegas = useCallback(async () => {
    if (!sesion?.correo) return setBodegas([]);
    // Admin Inventario (bodegaId null) no tiene "su propia bodega" que
    // anteponer — ve la lista real completa, la necesita para elegir
    // destino de un envío.
    if (!sesion.bodegaId) {
      try {
        setBodegas(await api.get<Bodega[]>("/bodegas") || []);
      } catch {
        setBodegas([]);
      }
      return;
    }
    const bodegaActual = { id: sesion.bodegaId, nombre: sesion.bodegaNombre || "Mi bodega" };
    try {
      const otrasBodegas = await api.get<Bodega[]>("/bodegas") || [];
      setBodegas([bodegaActual, ...otrasBodegas.filter((bodega) => bodega.id !== bodegaActual.id)]);
    } catch {
      setBodegas([bodegaActual]);
    }
  }, [sesion?.correo, sesion?.bodegaId, sesion?.bodegaNombre]);

  // ---------- Crear bodega (exclusivo SUPERADMIN, ver UsuariosPage.tsx) ----------
  const [mostrarFormularioBodega, setMostrarFormularioBodega] = useState(false);
  const [nombreBodegaNueva, setNombreBodegaNueva] = useState("");
  const [guardandoBodega, setGuardandoBodega] = useState(false);
  const [errorBodega, setErrorBodega] = useState("");

  async function crearBodega(evento: { preventDefault: () => void }) {
    evento.preventDefault();
    if (!nombreBodegaNueva.trim()) {
      setErrorBodega("El nombre de la bodega es obligatorio.");
      return;
    }
    setGuardandoBodega(true);
    setErrorBodega("");
    try {
      await api.post("/bodegas", { nombre: nombreBodegaNueva.trim() });
      await cargarBodegas();
      setNombreBodegaNueva("");
      setMostrarFormularioBodega(false);
    } catch (err) {
      setErrorBodega(err instanceof ErrorApi ? err.message : "No se pudo crear la bodega.");
    } finally {
      setGuardandoBodega(false);
    }
  }

  const [eliminandoBodega, setEliminandoBodega] = useState<number | null>(null);

  async function eliminarBodega(bodega: Bodega) {
    if (!window.confirm(`¿Eliminar la bodega ${bodega.nombre}? No se puede deshacer.`)) return;
    setEliminandoBodega(bodega.id);
    setErrorBodega("");
    try {
      await api.delete(`/bodegas/${bodega.id}`);
      await cargarBodegas();
    } catch (err) {
      setErrorBodega(err instanceof ErrorApi ? err.message : "No se pudo eliminar la bodega.");
    } finally {
      setEliminandoBodega(null);
    }
  }

  const refrescarSolicitudesPendientes = useCallback(async () => {
    if (!sesion?.correo) return setSolicitudes([]);
    try {
      const datos = await api.get<SolicitudApi[]>("/bodegas/solicitudes/recibidas") || [];
      setSolicitudes(
        datos.filter((solicitud) => solicitud.estado === "pendiente").map((solicitud) => solicitudDesdeApi(solicitud))
      );
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.correo]);

  const refrescarEnviosPendientes = useCallback(async () => {
    if (!sesion?.correo) return setEnvios([]);
    try {
      const datos = await api.get<EnvioApi[]>("/envios/recibidos") || [];
      // El backend ya solo devuelve los pendientes de MI bodega — no hace
      // falta filtrar de nuevo; esto es solo para contar la notificación en
      // cualquier módulo (el detalle completo vive en Bodegas.ts).
      setEnvios(datos.map((e) => envioDesdeApi(e)));
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.correo]);

  // Badge global de "Registrar Producción" para jefe_planta -- solo ellos
  // ven ese módulo, así que no hace falta consultar /apartados para nadie
  // más. Sobrevive la navegación entre Apartados y Producción (este hook
  // vive en App.tsx, no en cada página) porque se pidió que Planta se
  // entere sin importar en qué pantalla esté.
  const [produccionPendienteCount, setProduccionPendienteCount] = useState(0);

  const refrescarProduccionPendiente = useCallback(async () => {
    if (sesion?.rol !== "jefe_planta") return setProduccionPendienteCount(0);
    try {
      const datos = await api.get<Record<string, unknown>[]>(
        `/apartados?${ESTADOS_PRODUCCION_PENDIENTE.map((e) => `estados=${e}`).join("&")}`
      ) || [];
      const apartadosPendientes = datos.map(apartadoDesdeApi).filter((ap) => ESTADOS_PRODUCCION_PENDIENTE.includes(ap.estado));
      // Cuenta cotizaciones (no líneas), igual que el aviso de Registrar
      // Producción: también las que solo tienen stock por alistar.
      setProduccionPendienteCount(cotizacionesParaPlanta(apartadosPendientes).size);
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.rol]);

  // Cotizaciones aprobadas (las crea Admin Inventario) que la bodega todavía
  // no envía a producción -- badge de "Apartados" para administrativo.
  // Traslados entre sedes que esta bodega tiene por despachar (los aceptó) o
  // por recibir (ya vienen en camino): también avisan en la campanita.
  const [trasladosPendientes, setTrasladosPendientes] = useState<Solicitud[]>([]);
  const [enviosProduccionEnCamino, setEnviosProduccionEnCamino] = useState(0);

  const refrescarTrasladosPendientes = useCallback(async () => {
    if (sesion?.rol !== "administrativo") return setTrasladosPendientes([]);
    try {
      const [porDespachar, enCamino] = await Promise.all([
        api.get<SolicitudApi[]>("/bodegas/solicitudes/por-despachar"),
        api.get<SolicitudApi[]>("/bodegas/solicitudes/en-camino"),
      ]);
      setTrasladosPendientes([...(porDespachar || []), ...(enCamino || [])].map((s) => solicitudDesdeApi(s)));
      // Lo producido en otra bodega que viene en camino para entregarlo aquí.
      const produccionEnCamino = await api.get<unknown[]>("/apartados/envios-en-camino").catch(() => null);
      if (produccionEnCamino) setEnviosProduccionEnCamino(produccionEnCamino.length);
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.rol]);

  // Rollos pedidos entre bodegas que todavía no llegan: Admin Inventario los
  // ve en Inventario total y en el número del menú, desde cualquier pantalla.
  const [trasladosRollos, setTrasladosRollos] = useState<TrasladoRollo[]>([]);

  const refrescarTrasladosRollos = useCallback(async () => {
    if (sesion?.rol !== "admin_inventario") return setTrasladosRollos([]);
    try {
      const datos = await api.get<Record<string, unknown>[]>("/admin-inventario/traslados-rollos") || [];
      setTrasladosRollos(datos.map(trasladoRolloDesdeApi));
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.rol]);

  // Productos que Planta mandó al stock con código provisional: Admin
  // Inventario les pone el código real (aviso en el menú desde cualquier pantalla).
  const [productosSinCodigo, setProductosSinCodigo] = useState<ProductoSinCodigo[]>([]);

  const refrescarProductosSinCodigo = useCallback(async () => {
    if (sesion?.rol !== "admin_inventario") return setProductosSinCodigo([]);
    try {
      const datos = await api.get<Record<string, unknown>[]>("/admin-inventario/productos-sin-codigo") || [];
      setProductosSinCodigo(datos.map(productoSinCodigoDesdeApi));
    } catch {
      /* Sin conexión un momento: se conserva lo que había. */
    }
  }, [sesion?.rol]);

  // Rollos que terminaron con mucha merma: alerta en el menú hasta que Admin Inventario los revise.
  const [mermaPorRevisar, setMermaPorRevisar] = useState<RolloPorRevisar[]>([]);
  const refrescarMermaPorRevisar = useCallback(async () => {
    if (sesion?.rol !== "admin_inventario") return setMermaPorRevisar([]);
    try {
      const datos = await api.get<Record<string, unknown>[]>("/rollos/merma-por-revisar") || [];
      setMermaPorRevisar(datos.map(rolloPorRevisarDesdeApi));
    } catch {
      /* Sin conexión un momento: se conserva lo que había. */
    }
  }, [sesion?.rol]);

  const [avisosApartados, setAvisosApartados] = useState<AvisosApartados>(SIN_AVISOS_APARTADOS);

  // Cotizaciones que esperan la decisión de Admin Inventario: les falta
  // material y hay de una importación que solo se vende en rollo completo.
  const [alertasImportacion, setAlertasImportacion] = useState(0);
  const refrescarAlertasImportacion = useCallback(async () => {
    if (sesion?.rol !== "admin_inventario") return setAlertasImportacion(0);
    try {
      const datos = await api.get<unknown[]>("/importaciones-controladas/alertas/pendientes") || [];
      setAlertasImportacion(datos.length);
    } catch {
      /* Sin conexión un momento: se conserva lo que había. */
    }
  }, [sesion?.rol]);

  // Cotizaciones de la bodega a las que les falta material que nadie ha mandado:
  // la encargada tiene que pedirlo (alerta en el menú, desde cualquier pantalla).
  const [pedirMaterial, setPedirMaterial] = useState<CotizacionPorPedir[]>([]);

  const refrescarPedirMaterial = useCallback(async () => {
    // La encargada ve lo de su bodega; Admin Inventario, lo de todas (ella también pide traslados).
    if (sesion?.rol !== "administrativo" && sesion?.rol !== "admin_inventario") return setPedirMaterial([]);
    try {
      const datos = await api.get<Record<string, unknown>[]>("/apartados/esperando-material") || [];
      setPedirMaterial(datos.map(cotizacionPorPedirDesdeApi));
    } catch {
      /* Sin conexión un momento: se conserva lo que había. */
    }
  }, [sesion?.rol]);

  const refrescarApartadosPorEnviar = useCallback(async () => {
    if (sesion?.rol !== "administrativo") return setAvisosApartados(SIN_AVISOS_APARTADOS);
    try {
      const datos = (await api.get<Record<string, unknown>[]>(
        "/apartados?estados=apartado&estados=en_produccion&estados=produccion_terminada") || []).map(apartadoDesdeApi);
      // Ventas y maquilas necesitan aprobación (y autorización de despacho); OI y traslados no.
      const necesita = (ap: (typeof datos)[number]) => !ap.ordenInterna && !ap.trasladoA;
      const enApartado = datos.filter((ap) => ap.estado === "apartado");
      const numeros = (lista: typeof datos) => [...new Set(lista.map((ap) => ap.numeroCotizacion))];
      setAvisosApartados({
        // Un traslado a San Gil solo se envía a producción si lleva material por rollo (tejas por producir).
        porEnviar: enApartado.filter((ap) => ap.faltantes.length === 0 && (!necesita(ap) || ap.aprobadaPor)
          && (!ap.trasladoA || ap.items.some((it) => it.modalidad === "por_rollo" && !it.rolloId))).length,
        aprobadas: numeros(enApartado.filter((ap) => necesita(ap) && ap.aprobadaPor)),
        despachos: numeros(datos.filter((ap) => necesita(ap) && ap.despachoAutorizadoPor
          && (ap.estado === "produccion_terminada" || (ap.estado === "en_produccion" && ap.salidaPendiente)))),
      });
    } catch {
      /* Sin conexión un momento: se conserva lo que había (antes se vaciaba y los avisos desaparecían). */
    }
  }, [sesion?.rol]);

  useEffect(() => {
    cargarBodegas();
    refrescarSolicitudesPendientes();
    refrescarEnviosPendientes();
    refrescarProduccionPendiente();
    refrescarApartadosPorEnviar();
    refrescarTrasladosPendientes();
    refrescarTrasladosRollos();
    refrescarProductosSinCodigo();
    refrescarPedirMaterial();
    refrescarAlertasImportacion();
    refrescarMermaPorRevisar();
    if (sesion?.correo) cargarUnidadesFamilia();
  }, [cargarBodegas, refrescarSolicitudesPendientes, refrescarEnviosPendientes, refrescarProduccionPendiente, refrescarApartadosPorEnviar,
    refrescarTrasladosPendientes, refrescarTrasladosRollos, refrescarProductosSinCodigo, refrescarPedirMaterial, refrescarAlertasImportacion,
    refrescarMermaPorRevisar,
    cargarUnidadesFamilia, sesion?.correo]);

  useActualizacionAutomatica(
    () => Promise.all([refrescarSolicitudesPendientes(), refrescarEnviosPendientes(), refrescarProduccionPendiente(), refrescarApartadosPorEnviar(),
      refrescarTrasladosPendientes(), refrescarTrasladosRollos(), refrescarProductosSinCodigo(), refrescarPedirMaterial(),
      refrescarAlertasImportacion(), refrescarMermaPorRevisar()]),
    { activa: Boolean(sesion?.correo) },
  );

  return {
    bodegas, solicitudes, envios, cargarBodegas, refrescarSolicitudesPendientes, refrescarEnviosPendientes,
    trasladosPendientes, refrescarTrasladosPendientes, enviosProduccionEnCamino,
    trasladosRollos, refrescarTrasladosRollos,
    productosSinCodigo, refrescarProductosSinCodigo,
    produccionPendienteCount, refrescarProduccionPendiente,
    avisosApartados, refrescarApartadosPorEnviar,
    pedirMaterial, refrescarPedirMaterial,
    alertasImportacion, refrescarAlertasImportacion,
    mermaPorRevisar, refrescarMermaPorRevisar,
    unidadesFamilia, unidadPorFamilia, decimalesPorFamilia, cargarUnidadesFamilia, guardarUnidadFamilia,
    mostrarFormularioBodega, setMostrarFormularioBodega, nombreBodegaNueva, setNombreBodegaNueva,
    guardandoBodega, errorBodega, crearBodega, eliminarBodega, eliminandoBodega,
  };
}
