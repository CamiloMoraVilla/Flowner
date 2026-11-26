<#
.SYNOPSIS
    Crea (o quita) la regla de entrada del cortafuegos de Windows para el servidor de Flowner.

.DESCRIPTION
    Abre SOLO el puerto TCP del servidor (8443 por omisión) y SOLO para la subred de la VPN
    WireGuard (10.8.0.0/24 por omisión). El puerto NO se abre a ninguna otra red: ni a la red de
    la oficina ni a internet, y en el router no se abre ningún puerto.

    Controles:
      - La subred debe ser privada (RFC 1918: 10.0.0.0/8, 172.16.0.0/12 o 192.168.0.0/16) con
        prefijo de /16 a /32. Se rechaza cualquier red pública, la subred «todo internet» y las redes demasiado amplias.
      - La regla lleva -LocalAddress con la IP donde escucha el servidor (-BindHost o, si falta, el
        BIND_HOST de backend\.env): solo atiende esa dirección local. -InterfaceAlias (opcional,
        por ejemplo WireGuard) la limita además a esa interfaz de red.
      - Se revisan los TRES perfiles del cortafuegos (Dominio, Privado y Público): si alguno está
        apagado lo avisa con claridad (no falla ni lo enciende: eso es decisión del administrador).
      - Se revisan las demás reglas de entrada habilitadas: avisa de las que abren este puerto a
        cualquier origen y de las de python.exe con todos los puertos u orígenes (por ejemplo la que
        crea Windows al pulsar «Permitir acceso»). No las toca.
      - Con -Remove informa con exactitud si la regla existía, se quitó o falló.
    El script solo es el cortafuegos del equipo: el router no se toca.
    Con -WhatIf no cambia nada: solo dice qué haría (las revisiones sí se ejecutan, son de lectura).
    Necesita una consola de administrador.

.PARAMETER AllowedSubnet
    Subred de origen permitida, en notación CIDR. Por omisión 10.8.0.0/24 (WireGuard).
.PARAMETER Port
    Puerto TCP del servidor (el PORT de backend\.env). Por omisión 8443.
.PARAMETER BindHost
    IP local donde escucha el servidor (BIND_HOST). Si no se da, se lee de backend\.env.
.PARAMETER InterfaceAlias
    Alias de la interfaz de red a la que se limita la regla (opcional), por ejemplo WireGuard.
.PARAMETER Remove
    Quita la regla en lugar de crearla.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\firewall.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\firewall.ps1 -AllowedSubnet 10.8.0.0/24 -Port 8443 -BindHost 10.8.0.1
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [ValidatePattern('^\d{1,3}(\.\d{1,3}){3}/([1-9]|[12]\d|3[0-2])$')]
    [string] $AllowedSubnet = '10.8.0.0/24',

    [ValidateRange(1, 65535)]
    [int] $Port = 8443,

    [ValidatePattern('^\d{1,3}(\.\d{1,3}){3}$')]
    [string] $BindHost,

    [ValidateNotNullOrEmpty()]
    [string] $InterfaceAlias,

    [switch] $Remove
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$nombreRegla = "Flowner HTTPS (VPN) $Port"

function Test-EsAdministrador {
    $principal = [System.Security.Principal.WindowsPrincipal]::new([System.Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
}

function ConvertTo-Entero([System.Net.IPAddress] $direccion) {
    $bytes = $direccion.GetAddressBytes()
    return ([uint64] $bytes[0] * 16777216) + ([uint64] $bytes[1] * 65536) + ([uint64] $bytes[2] * 256) + [uint64] $bytes[3]
}

function Test-EsRedPrivada([string] $cidr) {
    # RFC 1918 con prefijo de /16 a /32: la red entera cabe dentro de un bloque privado.
    $partes = $cidr.Split('/')
    $direccion = $null
    if (-not [System.Net.IPAddress]::TryParse($partes[0], [ref] $direccion)) { return $false }
    if ($direccion.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
    $prefijo = [int] $partes[1]
    if ($prefijo -lt 16 -or $prefijo -gt 32) { return $false }
    $valor = ConvertTo-Entero $direccion
    $bloques = @(
        @{ Base = '10.0.0.0'; Prefijo = 8 },
        @{ Base = '172.16.0.0'; Prefijo = 12 },
        @{ Base = '192.168.0.0'; Prefijo = 16 }
    )
    foreach ($bloque in $bloques) {
        $mascara = ([uint64] 4294967295 -shl (32 - $bloque.Prefijo)) -band [uint64] 4294967295
        $base = ConvertTo-Entero ([System.Net.IPAddress]::Parse($bloque.Base))
        if (($valor -band $mascara) -eq $base -and $prefijo -ge $bloque.Prefijo) { return $true }
    }
    return $false
}

function Test-EsIpPrivadaOLoopback([string] $ip) {
    $direccion = $null
    if (-not [System.Net.IPAddress]::TryParse($ip, [ref] $direccion)) { return $false }
    if ($direccion.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
    if ($direccion.ToString() -eq '0.0.0.0') { return $false }
    if ($direccion.GetAddressBytes()[0] -eq 127) { return $true }
    return (Test-EsRedPrivada "$ip/32")
}

# La red debe ser una IPv4 válida, privada y con prefijo de /16 a /32 (el patrón ya excluye /0).
$partes = $AllowedSubnet.Split('/')
$direccion = $null
if (-not [System.Net.IPAddress]::TryParse($partes[0], [ref] $direccion) -or
    $direccion.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
    throw "La subred '$AllowedSubnet' no es válida."
}
if (-not (Test-EsRedPrivada $AllowedSubnet)) {
    throw "La subred '$AllowedSubnet' no se acepta: debe ser privada (10.0.0.0/8, 172.16.0.0/12 o 192.168.0.0/16) y con prefijo de /16 a /32. Las redes públicas o demasiado amplias abrirían el puerto a internet."
}

$ipLocal = $BindHost
if (-not $ipLocal) {
    $ipLocal = Get-ValorEnv 'BIND_HOST' (Join-Path $raiz 'backend\.env')
}
if ($ipLocal -and -not (Test-EsIpPrivadaOLoopback $ipLocal)) {
    throw "BIND_HOST '$ipLocal' no es una IP privada ni de loopback: la regla no se crea."
}

if (-not $WhatIfPreference -and -not (Test-EsAdministrador)) {
    throw 'Este script necesita una consola de administrador (o usa -WhatIf para ver qué haría).'
}

# --- Quitar ----------------------------------------------------------------------------------------
if ($Remove) {
    $existentes = @(Get-NetFirewallRule | Where-Object { $_.DisplayName -eq $nombreRegla })
    if ($existentes.Count -eq 0) {
        Write-Host "La regla '$nombreRegla' no existe: no hay nada que quitar."
    } elseif ($PSCmdlet.ShouldProcess($nombreRegla, 'Quitar la regla de entrada')) {
        try {
            $existentes | Remove-NetFirewallRule
            Write-Host "Regla '$nombreRegla' quitada ($($existentes.Count))."
        } catch {
            Write-Error "No se pudo quitar la regla '$nombreRegla': $($_.Exception.Message)"
            exit 1
        }
    }
    return
}

# --- 1. Perfiles del cortafuegos (solo lectura) -----------------------------------------------------
try {
    $perfiles = @(Get-NetFirewallProfile -All)
    foreach ($perfil in $perfiles) {
        if ("$($perfil.Enabled)" -ne 'True') {
            Write-Warning "El perfil de cortafuegos '$($perfil.Name)' está APAGADO: la regla no protegerá nada en ese perfil. Enciéndelo (Set-NetFirewallProfile -Profile $($perfil.Name) -Enabled True)."
        }
    }
} catch {
    Write-Warning "No se pudieron revisar los perfiles del cortafuegos: $($_.Exception.Message)"
}

# --- 2. Otras reglas de entrada que abran el puerto o python.exe (solo lectura) --------------------------
try {
    $puertos = @{}; foreach ($f in @(Get-NetFirewallPortFilter -All)) { $puertos[$f.InstanceID] = $f }
    $direcciones = @{}; foreach ($f in @(Get-NetFirewallAddressFilter -All)) { $direcciones[$f.InstanceID] = $f }
    $programas = @{}; foreach ($f in @(Get-NetFirewallApplicationFilter -All)) { $programas[$f.InstanceID] = $f }
    $reglas = @(Get-NetFirewallRule -Direction Inbound -Action Allow -Enabled True |
        Where-Object { $_.DisplayName -ne $nombreRegla })
    foreach ($regla in $reglas) {
        $id = $regla.InstanceID
        if (-not ($puertos.ContainsKey($id) -and $direcciones.ContainsKey($id) -and $programas.ContainsKey($id))) { continue }
        $puerto = $puertos[$id]; $origen = $direcciones[$id]; $programa = "$($programas[$id].Program)"
        $cualquierOrigen = (@($origen.RemoteAddress) -contains 'Any') -or (@($origen.RemoteAddress) -contains '*')
        $protocoloTcp = (@("$($puerto.Protocol)") -contains 'TCP') -or ("$($puerto.Protocol)" -eq 'Any')
        $abrePuerto = $protocoloTcp -and ((@($puerto.LocalPort) -contains 'Any') -or (@($puerto.LocalPort) -contains "$Port"))
        $esPython = $programa -match '(?i)python[0-9.]*w?\.exe$'
        $todosLosPuertos = (@($puerto.LocalPort) -contains 'Any')
        if ($abrePuerto -and $cualquierOrigen -and ($programa -eq 'Any' -or $esPython)) {
            Write-Warning "Otra regla permite TCP $Port desde cualquier origen: '$($regla.DisplayName)'. Revísala o desactívala."
        } elseif ($esPython -and $cualquierOrigen -and $todosLosPuertos) {
            Write-Warning "Una regla de python.exe permite todos los puertos desde cualquier origen: '$($regla.DisplayName)' ($programa). Revísala o desactívala."
        }
    }
} catch {
    Write-Warning "No se pudieron revisar las otras reglas de entrada: $($_.Exception.Message)"
}

# --- 3. La regla ---------------------------------------------------------------------------------
$parametros = @{
    DisplayName   = $nombreRegla
    Direction     = 'Inbound'
    Action        = 'Allow'
    Protocol      = 'TCP'
    LocalPort     = $Port
    RemoteAddress = $AllowedSubnet
    Profile       = 'Any'
    Enabled       = 'True'
    Description   = "Flowner: HTTPS solo para la subred de la VPN ($AllowedSubnet)."
}
if ($ipLocal) {
    $parametros['LocalAddress'] = $ipLocal
} else {
    Write-Warning 'No se conoce BIND_HOST (usa -BindHost o ponlo en backend\.env): la regla atenderá cualquier dirección local del equipo.'
}
if ($InterfaceAlias) {
    $interfaces = @(Get-NetAdapter | Where-Object { $_.Name -eq $InterfaceAlias })
    if ($interfaces.Count -eq 0) {
        $mensaje = "No existe la interfaz de red '$InterfaceAlias'."
        if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
    }
    $parametros['InterfaceAlias'] = $InterfaceAlias
}

$destinoLocal = if ($ipLocal) { " en $ipLocal" } else { '' }
$descripcion = "Permitir TCP $Port de entrada${destinoLocal} solo desde $AllowedSubnet (el puerto no se abre a otras redes)"
if ($PSCmdlet.ShouldProcess($nombreRegla, $descripcion)) {
    $previas = @(Get-NetFirewallRule | Where-Object { $_.DisplayName -eq $nombreRegla })
    if ($previas.Count -gt 0) { $previas | Remove-NetFirewallRule }
    New-NetFirewallRule @parametros | Out-Null
    Write-Host "Regla '$nombreRegla' creada: TCP $Port${destinoLocal} solo desde $AllowedSubnet."
    Write-Host 'El puerto no se abre a ninguna otra red. No abras puertos en el router.'
}
