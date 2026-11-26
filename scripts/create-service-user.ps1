<#
.SYNOPSIS
    Crea la cuenta local `flowner-svc` (sin administrador) con la que corre el servidor de Flowner.

.DESCRIPTION
    Todo se hace por SID (Administradores S-1-5-32-544, SYSTEM S-1-5-18, Users S-1-5-32-545), así que
    funciona igual en Windows en español que en cualquier otro idioma. Se puede correr varias veces:
    cada paso dice si ya estaba hecho.

    - Crea el usuario local con una contraseña aleatoria de 32 caracteres. La contraseña se muestra
      UNA sola vez en la consola; si se pasa -ProtectedPasswordFile, se guarda además cifrada con
      DPAPI (solo la puede leer quien corre este script, en este equipo) para que
      install-service.ps1 la use sin que nadie la teclee. Ese archivo debe quedar FUERA del
      repositorio; el script se niega a escribirlo dentro.
    - Lo agrega al grupo Users (por SID). Si la cuenta ya fuera administradora, la saca de
      Administradores; si es la cuenta Administrador integrada, se niega.
    - Derechos de inicio de sesión (con secedit, por SID): concede «Iniciar sesión como trabajo por
      lotes» (SeBatchLogonRight, lo que usa el Programador de tareas) y DENIEGA el inicio de sesión
      interactivo (SeDenyInteractiveLogonRight), por red (SeDenyNetworkLogonRight) y por Escritorio
      remoto (SeDenyRemoteInteractiveLogonRight). Si secedit fallara, el script lo dice y explica el
      paso manual: secpol.msc > Directivas locales > Asignación de derechos de usuario.
    - Con -AplicarPermisosArbol protege el árbol del proyecto (la carpeta dedicada, por ejemplo
      C:\Flowner): quita la herencia en la raíz y deja Administradores y SYSTEM con control total
      (OI)(CI)F, `flowner-svc` con lectura y ejecución (OI)(CI)RX y retira cualquier permiso de
      Users, Authenticated Users, Everyone e INTERACTIVE; restablece la herencia en scripts\,
      backend\app, backend\alembic, backend\sql, backend\.venv y frontend\dist. Sin ese paso (o sin
      una carpeta ya protegida) los demás scripts se niegan a instalar el servicio.
    - Después deja permisos propios (siempre Administradores y SYSTEM control total y la cuenta de
      servicio, nadie más):
        logs\    modificar SOLO para flowner-svc (se crea si falta)
        certs\   lectura   (la clave de la autoridad, ca-key.pem, NO se le concede: no la necesita)
        backend\.env, backend\.env.backup y backend\.env.restore  lectura
    - Comprueba al final el árbol con Assert-ArbolProtegido (con -WhatIf solo avisa).
    Con -WhatIf no cambia nada: solo dice qué haría. Necesita una consola de administrador.
    Aviso: el Python del entorno virtual debe estar instalado para todos los usuarios (por ejemplo en
    C:\Program Files\Python314), no en el perfil de quien lo instaló: `flowner-svc` no lo podría leer.

.PARAMETER UserName
    Nombre de la cuenta local. Por omisión flowner-svc.
.PARAMETER ProtectedPasswordFile
    Ruta (fuera del repositorio) donde guardar la contraseña cifrada con DPAPI.
.PARAMETER AplicarPermisosArbol
    Aplica los permisos del árbol del proyecto descritos arriba.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\create-service-user.ps1 -AplicarPermisosArbol -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\create-service-user.ps1 -AplicarPermisosArbol -ProtectedPasswordFile D:\secretos\flowner-svc.dpapi
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [ValidatePattern('^[A-Za-z][A-Za-z0-9._-]{0,19}$')]
    [string] $UserName = 'flowner-svc',

    [ValidateNotNullOrEmpty()]
    [string] $ProtectedPasswordFile,

    [switch] $AplicarPermisosArbol
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$certs = Join-Path $raiz 'certs'
$logs = Join-Path $raiz 'logs'
$envFile = Join-Path $raiz 'backend\.env'

# SID bien conocidos (no dependen del idioma de Windows).
$sidAdministradores = 'S-1-5-32-544'
$sidSistema = 'S-1-5-18'
$sidUsuarios = 'S-1-5-32-545'

function Test-EsAdministrador {
    $principal = [System.Security.Principal.WindowsPrincipal]::new([System.Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
}

function New-ContrasenaAleatoria([int] $largo = 32) {
    # Letras, dígitos y algunos símbolos; con al menos uno de cada clase.
    $clases = @('abcdefghijkmnopqrstuvwxyz', 'ABCDEFGHJKLMNPQRSTUVWXYZ', '23456789', '!#%+-=?@_')
    $todos = -join $clases
    $generador = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    function Get-Indice([int] $max) {
        $bytes = New-Object byte[] 4
        do {
            $generador.GetBytes($bytes)
            $valor = [System.BitConverter]::ToUInt32($bytes, 0)
        } while ($valor -ge ([uint32]::MaxValue - ([uint32]::MaxValue % [uint32] $max)))
        return [int] ($valor % [uint32] $max)
    }
    $caracteres = New-Object System.Collections.Generic.List[char]
    foreach ($clase in $clases) { $caracteres.Add($clase[(Get-Indice $clase.Length)]) }
    while ($caracteres.Count -lt $largo) { $caracteres.Add($todos[(Get-Indice $todos.Length)]) }
    # Mezcla (Fisher-Yates) para que los obligatorios no queden siempre al principio.
    for ($i = $caracteres.Count - 1; $i -gt 0; $i--) {
        $j = Get-Indice ($i + 1)
        $tmp = $caracteres[$i]; $caracteres[$i] = $caracteres[$j]; $caracteres[$j] = $tmp
    }
    $generador.Dispose()
    return -join $caracteres
}

function Invoke-Icacls([string[]] $argumentos) {
    & icacls.exe @argumentos | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls falló en '$($argumentos[0])' (código $LASTEXITCODE)." }
}

function Set-Permisos([string] $ruta, [string] $permiso, [string] $cuenta, [switch] $Heredable) {
    # Quita la herencia y deja solo: la cuenta de servicio, SYSTEM y Administradores (todo por SID).
    $concesion = if ($Heredable) { "(OI)(CI)$permiso" } else { $permiso }
    $total = if ($Heredable) { '(OI)(CI)F' } else { 'F' }
    Invoke-Icacls @($ruta, '/inheritance:r',
        '/grant:r', "${cuenta}:$concesion",
        '/grant:r', "*${sidSistema}:$total",
        '/grant:r', "*${sidAdministradores}:$total")
}

function Get-UsuarioLocal([string] $nombre) {
    return (@(Get-LocalUser | Where-Object { $_.Name -eq $nombre }) | Select-Object -First 1)
}

function Test-MiembroDelGrupo([string] $sidGrupo, [string] $sidUsuario) {
    try {
        foreach ($miembro in @(Get-LocalGroupMember -SID $sidGrupo)) {
            if ($miembro.SID.Value -eq $sidUsuario) { return $true }
        }
    } catch {
        throw "No se pudo leer el grupo local ${sidGrupo}: $($_.Exception.Message)"
    }
    return $false
}

function ConvertTo-SidDeToken([string] $token) {
    $texto = $token.Trim()
    if ($texto.StartsWith('*')) { return $texto.Substring(1) }
    try {
        return ([System.Security.Principal.NTAccount]::new($texto)).Translate([System.Security.Principal.SecurityIdentifier]).Value
    } catch {
        return $null
    }
}

function Get-DerechosExportados([string] $archivo) {
    # secedit exporta en UTF-16; devuelve derecho -> lista de entradas (SID con '*' o nombres).
    $derechos = @{}
    foreach ($linea in Get-Content -LiteralPath $archivo -Encoding Unicode) {
        if ($linea -match '^\s*(Se[A-Za-z]+)\s*=\s*(.*)$') {
            $derechos[$Matches[1]] = @($Matches[2].Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        }
    }
    return $derechos
}

function Set-DerechosCuenta([string] $sid, [string[]] $derechos) {
    # Agrega $sid a cada derecho (si falta) con secedit. Devuelve la lista de derechos cambiados.
    $trabajo = Join-Path ([System.IO.Path]::GetTempPath()) ('flowner-secedit-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $trabajo | Out-Null
    try {
        $actual = Join-Path $trabajo 'actual.inf'
        & secedit.exe /export /cfg $actual /areas USER_RIGHTS /quiet | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "secedit /export falló (código $LASTEXITCODE)." }
        $vigentes = Get-DerechosExportados $actual
        $nuevos = [ordered]@{}
        foreach ($derecho in $derechos) {
            $entradas = @()
            if ($vigentes.ContainsKey($derecho)) { $entradas = @($vigentes[$derecho]) }
            $yaEsta = $false
            foreach ($entrada in $entradas) {
                if ((ConvertTo-SidDeToken $entrada) -eq $sid) { $yaEsta = $true }
            }
            if ($yaEsta) {
                Write-Host "  ${derecho}: ya estaba concedido o denegado a la cuenta."
            } else {
                $nuevos[$derecho] = (@($entradas) + @("*$sid")) -join ','
            }
        }
        if ($nuevos.Count -eq 0) { return @() }
        $plantilla = Join-Path $trabajo 'nuevo.inf'
        $contenido = @('[Unicode]', 'Unicode=yes', '[Version]', 'signature="$CHICAGO$"', 'Revision=1', '[Privilege Rights]')
        foreach ($derecho in $nuevos.Keys) { $contenido += "$derecho = $($nuevos[$derecho])" }
        Set-Content -LiteralPath $plantilla -Value $contenido -Encoding Unicode
        & secedit.exe /configure /db (Join-Path $trabajo 'flowner.sdb') /cfg $plantilla /areas USER_RIGHTS /quiet | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "secedit /configure falló (código $LASTEXITCODE)." }
        # Verificación: se vuelve a exportar y se comprueba que quedó.
        $comprobacion = Join-Path $trabajo 'despues.inf'
        & secedit.exe /export /cfg $comprobacion /areas USER_RIGHTS /quiet | Out-Null
        $despues = Get-DerechosExportados $comprobacion
        foreach ($derecho in $nuevos.Keys) {
            $quedo = $false
            if ($despues.ContainsKey($derecho)) {
                foreach ($entrada in $despues[$derecho]) { if ((ConvertTo-SidDeToken $entrada) -eq $sid) { $quedo = $true } }
            }
            if (-not $quedo) { throw "secedit no dejó el derecho $derecho a la cuenta." }
            Write-Host "  ${derecho}: aplicado."
        }
        return @($nuevos.Keys)
    } finally {
        Remove-Item -LiteralPath $trabajo -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if (-not $WhatIfPreference -and -not (Test-EsAdministrador)) {
    throw 'Este script necesita una consola de administrador (o usa -WhatIf para ver qué haría).'
}

# --- Archivo de contraseña protegido: nunca dentro del repositorio --------------------------------
if ($ProtectedPasswordFile) {
    $destino = [System.IO.Path]::GetFullPath($ProtectedPasswordFile)
    $raizCompleta = [System.IO.Path]::GetFullPath($raiz).TrimEnd('\') + '\'
    if ($destino.StartsWith($raizCompleta, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "El archivo de contraseña no puede estar dentro del repositorio ('$raizCompleta')."
    }
}

# --- 1. Usuario ----------------------------------------------------------------------------------
$usuario = Get-UsuarioLocal $UserName
if ($usuario) {
    Write-Host "La cuenta '$UserName' ya existe: no se cambia su contraseña."
} elseif ($PSCmdlet.ShouldProcess($UserName, 'Crear la cuenta local de servicio (sin administrador) con contraseña aleatoria')) {
    $clave = New-ContrasenaAleatoria
    $segura = ConvertTo-SecureString -String $clave -AsPlainText -Force
    New-LocalUser -Name $UserName -Password $segura -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description 'Cuenta de servicio de Flowner (sin administrador)' | Out-Null
    $usuario = Get-UsuarioLocal $UserName
    if ($ProtectedPasswordFile) {
        $carpeta = Split-Path -Parent $destino
        if ($carpeta -and -not (Test-Path -LiteralPath $carpeta)) { New-Item -ItemType Directory -Path $carpeta | Out-Null }
        ConvertFrom-SecureString -SecureString $segura | Set-Content -LiteralPath $destino -Encoding ASCII
        Write-Host "Contraseña guardada cifrada con DPAPI (solo la lee el usuario que corre este script, en este equipo): $destino"
    }
    Write-Host ''
    Write-Host "Cuenta '$UserName' creada. Contraseña (se muestra una sola vez; guárdala en el gestor de contraseñas):" -ForegroundColor Yellow
    Write-Host "    $clave"
    Write-Host ''
    $clave = $null
}

# --- 2. Grupos (por SID): Users sí, Administradores nunca ----------------------------------------
if ($usuario) {
    $sidCuenta = $usuario.SID.Value
    if (Test-MiembroDelGrupo $sidUsuarios $sidCuenta) {
        Write-Host "La cuenta ya está en el grupo Users ($sidUsuarios)."
    } elseif ($PSCmdlet.ShouldProcess($UserName, "Agregar al grupo Users ($sidUsuarios)")) {
        Add-LocalGroupMember -SID $sidUsuarios -Member $sidCuenta
    }
    if ($sidCuenta -match '-500$') {
        throw "'$UserName' es la cuenta Administrador integrada: usa otra cuenta."
    }
    if (Test-MiembroDelGrupo $sidAdministradores $sidCuenta) {
        if ($PSCmdlet.ShouldProcess($UserName, "Quitar del grupo Administradores ($sidAdministradores): la cuenta de servicio no debe ser administradora")) {
            Remove-LocalGroupMember -SID $sidAdministradores -Member $sidCuenta
            Write-Host "La cuenta '$UserName' era administradora: se quitó de Administradores."
        }
    } else {
        Write-Host 'La cuenta no es administradora.'
    }
}

# --- 3. Derechos de inicio de sesión ---------------------------------------------------------------
$derechosConceder = @('SeBatchLogonRight')
$derechosDenegar = @('SeDenyInteractiveLogonRight', 'SeDenyNetworkLogonRight', 'SeDenyRemoteInteractiveLogonRight')
$textoDerechos = "Conceder SeBatchLogonRight (trabajo por lotes) y denegar SeDenyInteractiveLogonRight, SeDenyNetworkLogonRight y SeDenyRemoteInteractiveLogonRight (secedit)"
if ($PSCmdlet.ShouldProcess($UserName, $textoDerechos)) {
    if ($usuario) {
        Write-Host 'Derechos de inicio de sesión:'
        try {
            [void] (Set-DerechosCuenta $usuario.SID.Value ($derechosConceder + $derechosDenegar))
        } catch {
            Write-Warning "No se pudieron aplicar los derechos con secedit: $($_.Exception.Message)"
            Write-Warning "Hazlo a mano: secpol.msc > Directivas locales > Asignación de derechos de usuario: agrega '$UserName' a «Iniciar sesión como trabajo por lotes» y a «Denegar el inicio de sesión local», «Denegar el acceso desde la red» y «Denegar el inicio de sesión a través de Servicios de Escritorio remoto»."
        }
    }
}

# --- 4. Permisos ----------------------------------------------------------------------------------
$cuentaIcacls = Get-ReferenciaCuenta $UserName

if ($AplicarPermisosArbol) {
    $descripcionArbol = "Proteger el árbol del proyecto: sin herencia; Administradores y SYSTEM (OI)(CI)F, '$UserName' (OI)(CI)RX; sin permisos para Users, Authenticated Users ni Everyone"
    if ($PSCmdlet.ShouldProcess($raiz, $descripcionArbol)) {
        Invoke-Icacls @($raiz, '/inheritance:r',
            '/grant:r', "*${sidAdministradores}:(OI)(CI)F",
            '/grant:r', "*${sidSistema}:(OI)(CI)F",
            '/grant:r', "${cuentaIcacls}:(OI)(CI)RX")
        Invoke-Icacls @($raiz, '/remove:g', '*S-1-5-11', '*S-1-5-32-545', '*S-1-1-0', '*S-1-5-4')
        # Las carpetas de código vuelven a heredar de la raíz (se descartan permisos propios sueltos).
        foreach ($carpeta in @('scripts', 'backend\app', 'backend\alembic', 'backend\sql', 'backend\.venv', 'frontend\dist')) {
            $ruta = Join-Path $raiz $carpeta
            if (Test-Path -LiteralPath $ruta) { Invoke-Icacls @($ruta, '/reset', '/T', '/C', '/Q') }
        }
        Write-Host "Árbol protegido: '$raiz' (Administradores y SYSTEM control total, '$UserName' lectura y ejecución)."
    }
}

if (-not (Test-Path -LiteralPath $logs)) {
    if ($PSCmdlet.ShouldProcess($logs, 'Crear la carpeta de registros')) {
        New-Item -ItemType Directory -Path $logs | Out-Null
    }
}

if (Test-Path -LiteralPath $logs) {
    if ($PSCmdlet.ShouldProcess($logs, "Permiso de modificación solo para '$UserName' (y SYSTEM y Administradores)")) {
        Set-Permisos $logs 'M' $cuentaIcacls -Heredable
    }
}

if (Test-Path -LiteralPath $certs) {
    if ($PSCmdlet.ShouldProcess($certs, "Permiso de lectura solo para '$UserName' (y SYSTEM y Administradores)")) {
        Set-Permisos $certs 'RX' $cuentaIcacls -Heredable
        # Los archivos que certs.py creó con permisos propios (herencia quitada) se ajustan uno a uno.
        foreach ($nombre in @('server.key', 'server.crt', 'flowner-ca.crt')) {
            $archivo = Join-Path $certs $nombre
            if (Test-Path -LiteralPath $archivo) { Set-Permisos $archivo 'R' $cuentaIcacls }
        }
        # La clave de la autoridad se queda sin acceso para la cuenta de servicio (y sigue para Administradores y SYSTEM).
        $claveCa = Join-Path $certs 'ca-key.pem'
        if (Test-Path -LiteralPath $claveCa) {
            Invoke-Icacls @($claveCa, '/inheritance:r',
                '/grant:r', "*${sidAdministradores}:F",
                '/grant:r', "*${sidSistema}:F")
            Invoke-Icacls @($claveCa, '/remove:g', $cuentaIcacls)
            Write-Host "ca-key.pem no se concede a '$UserName': sácala del servidor (por ejemplo con python -m app.ops.certs --ca-key-out) cuando termines de emitir certificados."
        }
    }
} else {
    Write-Warning "No existe '$certs': crea los certificados (python -m app.ops.certs) y vuelve a correr este script."
}

foreach ($archivoEnv in @($envFile, "$envFile.backup", "$envFile.restore")) {
    if (Test-Path -LiteralPath $archivoEnv) {
        if ($PSCmdlet.ShouldProcess($archivoEnv, "Permiso de lectura solo para '$UserName' (y SYSTEM y Administradores)")) {
            Set-Permisos $archivoEnv 'R' $cuentaIcacls
        }
    } elseif ($archivoEnv -eq $envFile) {
        Write-Warning "No existe '$envFile': crea backend\.env (modelo en backend\.env.example) y vuelve a correr este script."
    }
}

# --- 5. Avisos y comprobación final --------------------------------------------------------------
$pyvenv = Join-Path $raiz 'backend\.venv\pyvenv.cfg'
if (Test-Path -LiteralPath $pyvenv) {
    $linea = Get-Content -LiteralPath $pyvenv -Encoding UTF8 | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
    if ($linea -and $linea -match '(?i)=\s*[A-Z]:\\Users\\') {
        Write-Warning 'El Python del entorno virtual está en un perfil de usuario: flowner-svc no podrá leerlo. Instálalo para todos los usuarios (C:\Program Files\...) y recrea backend\.venv.'
    }
}
Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$WhatIfPreference

Write-Host "Listo. Siguiente paso: scripts\install-service.ps1 -UserName $UserName"
