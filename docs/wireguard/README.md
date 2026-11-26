# WireGuard para Flowner

La app solo se alcanza por la VPN: el servidor escucha HTTPS en la IP de la VPN (`BIND_HOST`,
por ejemplo `10.8.0.1`, puerto 8443) y el cortafuegos (`scripts\firewall.ps1`) solo deja entrar
a la subred `10.8.0.0/24`. Aquí hay dos plantillas **sin claves**:

- `servidor.conf.plantilla`: túnel del servidor (10.8.0.1), con un `[Peer]` por persona.
- `cliente.conf.plantilla`: túnel de un PC (10.8.0.2, 10.8.0.3...).

**Las claves reales jamás van al repositorio.** Guarda las configuraciones ya rellenas fuera de
la carpeta del proyecto (o en el gestor de contraseñas) y no las pegues en chats ni correos.

## Generar las claves

En cada máquina (servidor y cada PC), con WireGuard instalado (`wg.exe` queda en
`C:\Program Files\WireGuard`). Cada máquina genera su par; la clave **privada** no sale de ella y
solo se comparte la **pública**:

```powershell
$wg = 'C:\Program Files\WireGuard\wg.exe'
$privada = & $wg genkey
$publica = $privada | & $wg pubkey
"Clave pública (esta sí se comparte): $publica"
# Pega $privada en el campo PrivateKey de la configuración de ESTA máquina y no la guardes más.
```

Clave compartida opcional por cliente (capa extra frente a ordenadores cuánticos y a un
descubrimiento de la clave pública): `& $wg genpsk`, la misma en el `[Peer]` del servidor y en el
del cliente.

La aplicación gráfica de WireGuard para Windows también genera el par al crear un túnel vacío
(«Añadir túnel» → «Añadir túnel vacío»).

## Puesta en marcha

1. En el servidor: importa `servidor.conf` en la aplicación de WireGuard y actívalo. Comprueba que
   existe la interfaz con la IP 10.8.0.1.
2. En cada PC: importa su `cliente.conf` y actívalo. Comprueba el túnel con
   `Test-NetConnection 10.8.0.1 -Port 8443` (cuando el servidor ya esté en marcha). **El `ping`
   no sirve de prueba**: la regla del cortafuegos solo abre TCP 8443 y no permite ICMP, así que
   `ping 10.8.0.1` no responde aunque el túnel funcione. Si quieres poder hacer ping, agrega a mano
   una regla de entrada de ICMPv4 echo solo para `10.8.0.0/24`.
3. En el servidor: `powershell -ExecutionPolicy Bypass -File scripts\firewall.ps1` (con `-WhatIf`
   primero) para abrir el puerto 8443 solo a `10.8.0.0/24` y solo en la IP `BIND_HOST` (por
   ejemplo `-BindHost 10.8.0.1 -InterfaceAlias <nombre del túnel>`). El script revisa los tres
   perfiles del cortafuegos y avisa si hay otras reglas que abran el puerto.
4. En cada PC: instala `certs\flowner-ca.crt` como autoridad raíz de confianza y abre
   `https://10.8.0.1:8443`.

## Nota sobre el router

La regla del proyecto (CLAUDE.md) es **no abrir puertos del router**. Dentro de la red local no
hace falta ninguno: los PC de la oficina llegan al servidor directamente y el túnel se arma con
el `Endpoint` del servidor en su IP local. El **UDP 51820** solo hay que reenviarlo en el router
si alguien accede desde fuera de la red local; esa es una decisión de Camilo (excepción a la
regla) que se toma antes de dar acceso remoto. Aun entonces es el único puerto que se publica y no
es el de la app (8443, que no se abre jamás al exterior).

## Cuando entra o sale alguien

- Alta: genera su par de claves, agrega un `[Peer]` en el servidor con su clave pública y su IP.
- Baja de un compañero (en este orden, el mismo día):
  1. Quita su `[Peer]` de la configuración del servidor y reactiva el túnel (o ejecuta
     `wg set <interfaz> peer <su clave pública> remove`). Con eso deja de llegar al servidor.
  2. Cierra sus sesiones de Flowner desactivando su usuario (el líder, con la API de usuarios:
     `PATCH /api/users/<id>` con `{"is_active": false}`, por ejemplo desde `/docs` en
     desarrollo): al desactivarlo se borran todas sus sesiones abiertas y no puede volver a entrar.
     Si solo se quita el `[Peer]`, una sesión abierta no sirve de nada sin túnel, pero sigue
     vigente hasta que caduque.
  3. Si tenía la clave privada de otro túnel o la clave compartida (`PresharedKey`) de alguien más,
     emite pares nuevos para ellos.
  4. Revisa `logs\access.log` por si hubo accesos inusuales antes de la baja.
- Sospecha de que se filtró una clave privada: borra ese `[Peer]` y emite un par nuevo.

## Dónde instalar el servidor

La carpeta del proyecto en el servidor debe ser **dedicada** (por ejemplo `C:\Flowner`) y no
heredar permisos de escritura de Users, Authenticated Users ni Everyone: quien pueda escribir
ahí ejecutaría código con la cuenta de servicio. `scripts\create-service-user.ps1
-AplicarPermisosArbol` deja Administradores y SYSTEM con control total, `flowner-svc` con lectura
y ejecución y modificación solo en `logs\`; `install-service.ps1`, `schedule-backups.ps1` y
`update.ps1` se niegan a seguir si el árbol no está protegido.
