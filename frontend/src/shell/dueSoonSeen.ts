// Marca de «el aviso de tareas por vencer ya salió en este ingreso». Vive en sessionStorage: recargar
// la pestaña no lo repite, pero cerrar sesión o entrar de nuevo (`AuthContext`) la borra para que el
// siguiente ingreso lo muestre. Todo el acceso va en try/catch: sin almacenamiento (modo privado,
// datos bloqueados) el aviso sale una vez por montaje de la carcasa.

export const DUE_SOON_SEEN_KEY = 'flowner.dueSoonSeen'

export function hasSeenDueSoon(): boolean {
  try {
    return window.sessionStorage.getItem(DUE_SOON_SEEN_KEY) !== null
  } catch {
    return false
  }
}

export function markDueSoonSeen(): void {
  try {
    window.sessionStorage.setItem(DUE_SOON_SEEN_KEY, '1')
  } catch {
    // Sin almacenamiento: no se puede recordar, se muestra una vez por montaje.
  }
}

export function clearDueSoonSeen(): void {
  try {
    window.sessionStorage.removeItem(DUE_SOON_SEEN_KEY)
  } catch {
    // Nada que borrar.
  }
}
