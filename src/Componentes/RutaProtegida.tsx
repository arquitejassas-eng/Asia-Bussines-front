import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";

type Sesion = { rol: string; permisos?: string[] } | null | undefined;

type Props = {
  sesion: Sesion;
  roles?: string[];
  // Permiso que da el superadmin a una cuenta, sin importar el rol (ej. "precios").
  permiso?: string;
  rutaInicio: string;
  children: ReactNode;
};

/** Centraliza la protección de la navegación; la API mantiene la autorización. */
export default function RutaProtegida({ sesion, roles, permiso, rutaInicio, children }: Props) {
  if (!sesion) return <Navigate to="/" replace />;
  if (roles && !roles.includes(sesion.rol)) return <Navigate to={rutaInicio} replace />;
  if (permiso && !(sesion.permisos || []).includes(permiso)) return <Navigate to={rutaInicio} replace />;
  return children;
}
