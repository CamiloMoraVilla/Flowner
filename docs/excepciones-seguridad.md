# Excepciones de seguridad aceptadas

Cada excepción la acepta Camilo de forma explícita, queda aquí con su motivo y se vuelve a revisar
en cada hito (`scripts\check.ps1` las muestra cada vez que corre). Cuando exista un parche, se
actualiza la dependencia, se borra la excepción de aquí y de `scripts\check.ps1`, y la auditoría
vuelve a exigirse limpia.

## GHSA-fc5q-39xc-vjpf: `picomatch` (ReDoS por extglobs repetidos)

- **Aceptada el:** 2026-11-17 (hito H5).
- **Gravedad publicada:** alta (CVSS 7.5). Rango afectado: todas las versiones hasta la 4.0.7, que es
  la última publicada. El aviso no indica ninguna versión corregida.
- **Dónde está:** `picomatch` lo usan `tinyglobby` y `fdir`, que a su vez usan `vite` y `vitest`.
  Es decir, solo herramientas de desarrollo y de construcción.
- **Por qué se acepta:**
  - No forma parte de lo que se entrega al navegador: `npm audit --omit=dev` (react y react-dom)
    da 0 vulnerabilidades y esa auditoría sigue bloqueando.
  - El fallo exige que un atacante controle el patrón de búsqueda de archivos. Aquí los patrones los
    escribimos nosotros en la configuración, nunca vienen de entradas externas.
  - El servidor de desarrollo de Vite solo escucha en `127.0.0.1` y en producción no se usa.
- **Lo que no sirve:** `npm audit fix --force` propone bajar `vite` a la 6.2.7, una versión antigua
  que rompe el proyecto y no arregla el aviso.
- **Cómo se cierra:** cuando salga una versión corregida de `picomatch`, ejecutar `npm update` en
  `frontend/`, comprobar que `npm audit` queda limpio y borrar esta entrada.
