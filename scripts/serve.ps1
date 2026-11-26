<#
.SYNOPSIS
    Arranca el servidor de producción de Flowner (HTTPS directo con uvicorn).

.DESCRIPTION
    Entra en backend\ (de ahí lee su configuración: variables de entorno y backend\.env), exige
    que exista el entorno de Python y el archivo .env y, ANTES de arrancar, espera (hasta 5 minutos,
    con mensajes en logs\serve-arranque.log) a que:
      - la IP de BIND_HOST exista en una interfaz de red (la de la VPN tarda en levantar al
        encender el equipo), y
      - PostgreSQL acepte conexiones en el servidor y puerto de DATABASE_URL (si es PostgreSQL).
    Si pasa el tiempo sin que estén, sale con código 1 (la tarea programada reintenta).
    Después lanza `python -m app.ops.serve`, que corre las comprobaciones previas (preflight) y se
    niega a arrancar si algo falla.
    La salida del servidor va a logs\serve-out.log y logs\serve-err.log (el registro de accesos es
    aparte: logs\access.log, rotativo). En cada arranque los archivos anteriores se conservan con
    fecha (serve-out-AAAAMMDD-HHMMSS.log, serve-err-...) y se guardan solo los últimos 5 de cada
    uno. El código de salida es el del servidor. Los registros no llevan contraseñas.
    Es lo que ejecuta la tarea programada «Flowner» (install-service.ps1).
    Con -WhatIf no arranca nada: solo dice qué haría.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\serve.ps1
    powershell -ExecutionPolicy Bypass -File scripts\serve.ps1 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess)]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $raiz 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$envFile = Join-Path $backend '.env'
$logs = Join-Path $raiz 'logs'
$salida = Join-Path $logs 'serve-out.log'
$errores = Join-Path $logs 'serve-err.log'
$arranque = Join-Path $logs 'serve-arranque.log'
$esperaMaximaSegundos = 300
$registrosAConservar = 5

function Write-Arranque([string] $mensaje) {
    $linea = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $mensaje
    Write-Host $linea
    if (Test-Path -LiteralPath $logs) { Add-Content -LiteralPath $arranque -Value $linea -Encoding UTF8 }
}

function Test-IpEnInterfaz([string] $ip) {
    foreach ($interfaz in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($interfaz.OperationalStatus -ne [System.Net.NetworkInformation.OperationalStatus]::Up) { continue }
        foreach ($direccion in $interfaz.GetIPProperties().UnicastAddresses) {
            if ($direccion.Address.ToString() -eq $ip) { return $true }
        }
    }
    return $false
}

function Move-RegistroConFecha([string] $archivo, [string] $prefijo) {
    # serve-out.log -> serve-out-AAAAMMDD-HHMMSS.log; se conservan los últimos N.
    if (Test-Path -LiteralPath $archivo) {
        $sello = (Get-Item -LiteralPath $archivo).LastWriteTime.ToString('yyyyMMdd-HHmmss')
        $destino = Join-Path $logs "$prefijo-$sello.log"
        $contador = 1
        while (Test-Path -LiteralPath $destino) {
            $destino = Join-Path $logs "$prefijo-$sello-$contador.log"
            $contador++
        }
        Move-Item -LiteralPath $archivo -Destination $destino
    }
    $anteriores = @(Get-ChildItem -LiteralPath $logs -Filter "$prefijo-*.log" -File | Sort-Object Name -Descending)
    if ($anteriores.Count -gt $registrosAConservar) {
        $anteriores | Select-Object -Skip $registrosAConservar | Remove-Item -Force
    }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "No se encontró el entorno de Python en '$python'. Crea el entorno virtual primero."
    exit 1
}
if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
    Write-Error "Falta '$envFile'. Copia backend\.env.example como backend\.env y ajústalo (APP_ENV=production)."
    exit 1
}

if ($PSCmdlet.ShouldProcess('Flowner', 'Esperar la IP de BIND_HOST y PostgreSQL, y arrancar el servidor de producción (python -m app.ops.serve)')) {
    if (-not (Test-Path -LiteralPath $logs)) { New-Item -ItemType Directory -Path $logs | Out-Null }
    if (Test-Path -LiteralPath $arranque) { Remove-Item -LiteralPath $arranque -Force }

    # --- Espera de la red y de la base de datos (solo con datos del entorno o del .env; nunca se imprime la URL) ---
    $bindHost = Get-ValorEnv 'BIND_HOST' $envFile
    $urlBase = Get-ValorEnv 'DATABASE_URL' $envFile
    $destinoBase = $null
    if ($urlBase) { $destinoBase = Get-DestinoBaseDatos $urlBase }
    $parsed = $null
    $hayIp = [System.Net.IPAddress]::TryParse([string] $bindHost, [ref] $parsed)
    $limite = (Get-Date).AddSeconds($esperaMaximaSegundos)
    $esperarIp = $hayIp
    $esperarBase = ($null -ne $destinoBase -and $destinoBase.Esquema -eq 'postgresql')
    $ultimoAviso = [datetime]::MinValue
    while ($esperarIp -or $esperarBase) {
        if ($esperarIp -and (Test-IpEnInterfaz $bindHost)) {
            Write-Arranque "La dirección $bindHost ya existe en una interfaz de red."
            $esperarIp = $false
        }
        if ($esperarBase -and (Test-PuertoAbierto $destinoBase.Host $destinoBase.Puerto)) {
            Write-Arranque "PostgreSQL responde en $($destinoBase.Host):$($destinoBase.Puerto)."
            $esperarBase = $false
        }
        if (-not ($esperarIp -or $esperarBase)) { break }
        if ((Get-Date) -ge $limite) {
            if ($esperarIp) { Write-Arranque "Pasaron $esperaMaximaSegundos s y la dirección $bindHost no existe en ninguna interfaz (¿está activo el túnel de WireGuard?)." }
            if ($esperarBase) { Write-Arranque "Pasaron $esperaMaximaSegundos s y PostgreSQL no responde en $($destinoBase.Host):$($destinoBase.Puerto)." }
            exit 1
        }
        if (((Get-Date) - $ultimoAviso).TotalSeconds -ge 30) {
            $faltan = @()
            if ($esperarIp) { $faltan += "la dirección $bindHost" }
            if ($esperarBase) { $faltan += "PostgreSQL ($($destinoBase.Host):$($destinoBase.Puerto))" }
            Write-Arranque ('Esperando: ' + ($faltan -join ' y ') + '...')
            $ultimoAviso = Get-Date
        }
        Start-Sleep -Seconds 5
    }

    # Se conserva la salida de las ejecuciones anteriores (con fecha, las últimas 5) para ver por qué cayó.
    Move-RegistroConFecha $salida 'serve-out'
    Move-RegistroConFecha $errores 'serve-err'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'   # la cuenta de servicio no escribe en el árbol del código
    $proceso = Start-Process -FilePath $python -ArgumentList @('-m', 'app.ops.serve') `
        -WorkingDirectory $backend -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $salida -RedirectStandardError $errores
    exit $proceso.ExitCode
}
