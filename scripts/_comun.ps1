<#
.SYNOPSIS
    Funciones comunes de los scripts de Windows de Flowner (se cargan con "punto y espacio").

.DESCRIPTION
    No se ejecuta solo: los demás scripts lo cargan con
        . (Join-Path $PSScriptRoot '_comun.ps1')
    después de `Set-StrictMode -Version Latest`. No cambia nada en el sistema: solo define funciones
    (las que escriben permisos o derechos viven en cada script, con -WhatIf).

    Punto de entrada documentado:

      Assert-ArbolProtegido -Raiz <carpeta del proyecto> [-SoloAvisar]
          Se niega (lanza un error en español) si Authenticated Users (S-1-5-11), Users
          (S-1-5-32-545), Everyone (S-1-1-0) o INTERACTIVE (S-1-5-4) tienen permiso de escritura
          (Write, Modify, FullControl, Delete, cambiar permisos o tomar posesión) sobre la raíz,
          scripts\, backend\app, backend\alembic, backend\sql, backend\.venv\Scripts,
          backend\.venv\Lib\site-packages, frontend\dist, backend\.env (y los .env de copias, .env.owner y .env.bak-*), o si la
          raíz tiene un propietario que no es Administradores ni SYSTEM, o si su carpeta superior deja
          borrar o reemplazar la raíz. Quien pueda escribir ahí puede cambiar el código que corre
          `flowner-svc`, que lee la clave TLS y la base de datos: sería una escalada de privilegios.
          Con -SoloAvisar (los -WhatIf) escribe una advertencia en lugar de fallar.
          Se compara por SID, así que funciona en Windows en cualquier idioma.

    Otras: Get-ProblemasAcl, Get-ValorEnv, Read-ArchivoEnv, Import-ArchivoEnv, Get-DestinoBaseDatos,
    Get-UrlEnmascarada, Test-PuertoAbierto, Get-RutaPowerShell, Resolve-Herramienta,
    Assert-HerramientaSegura, Get-ReferenciaCuenta, Test-CuentaEsAdministradora, Read-UrlBaseDatos, Get-LectoresAjenos,
    Get-UrlDuenoDeArchivo.
#>

# SID de las identidades que NUNCA deben poder escribir en el árbol del servidor.
$script:SidsAmplios = @{
    'S-1-5-11'     = 'Authenticated Users (Usuarios autenticados)'
    'S-1-5-32-545' = 'Users (Usuarios)'
    'S-1-1-0'      = 'Everyone (Todos)'
    'S-1-5-4'      = 'INTERACTIVE (Interactivo)'
}
# SID que sí pueden ser dueños de la raíz: Administradores, SYSTEM y TrustedInstaller.
$script:SidsDuenoValido = @(
    'S-1-5-32-544',
    'S-1-5-18',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
)
# Derechos que permiten modificar: WriteData/CreateFiles, AppendData/CreateDirectories,
# DeleteSubdirectoriesAndFiles, WriteAttributes, Delete, ChangePermissions, TakeOwnership,
# GenericAll y GenericWrite (por si aparecen sin traducir).
$script:DerechosDeEscritura = 0x2 -bor 0x4 -bor 0x40 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x10000000 -bor 0x40000000

function Get-ProblemasAcl {
    <# Devuelve una lista (posiblemente vacía) de textos: quién tiene escritura sobre -Ruta. #>
    param(
        [Parameter(Mandatory)] [string] $Ruta,
        [switch] $SoloBorrarHijos,
        [switch] $ComprobarDueno
    )
    $problemas = New-Object System.Collections.Generic.List[string]
    if (-not (Test-Path -LiteralPath $Ruta)) { return @() }
    try {
        $acl = Get-Acl -LiteralPath $Ruta
    } catch {
        $problemas.Add("No se pudieron leer los permisos de '$Ruta': $($_.Exception.Message)")
        return @($problemas)
    }
    if ($ComprobarDueno) {
        try {
            $sidDueno = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
            if ($script:SidsDuenoValido -notcontains $sidDueno) {
                $problemas.Add("'$Ruta': su propietario ($sidDueno) no es Administradores ni SYSTEM; el propietario puede cambiar los permisos.")
            }
        } catch {
            $problemas.Add("No se pudo leer el propietario de '$Ruta': $($_.Exception.Message)")
        }
    }
    $porIdentidad = @{}
    foreach ($regla in $acl.Access) {
        if ($regla.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) { continue }
        try {
            $sid = $regla.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            continue
        }
        if (-not $script:SidsAmplios.ContainsKey($sid)) { continue }
        $derechos = [int] $regla.FileSystemRights
        $soloHijos = ($regla.PropagationFlags -band [System.Security.AccessControl.PropagationFlags]::InheritOnly) -ne 0
        if ($SoloBorrarHijos) {
            # Carpeta superior: solo importa lo que se aplica a ella misma y permite borrar o reemplazar la raíz.
            if ($soloHijos) { continue }
            if (($derechos -band (0x40 -bor 0x10000000)) -eq 0) { continue }
        } elseif (($derechos -band $script:DerechosDeEscritura) -eq 0) {
            continue
        }
        $texto = "$($regla.FileSystemRights)"
        if ($texto -match '^-?\d+$') { $texto = ('0x{0:X}' -f $derechos) }  # derechos genéricos sin nombre
        if ($soloHijos) { $texto += ' (heredable por los hijos)' }
        if (-not $porIdentidad.ContainsKey($sid)) { $porIdentidad[$sid] = New-Object System.Collections.Generic.List[string] }
        if (-not $porIdentidad[$sid].Contains($texto)) { $porIdentidad[$sid].Add($texto) }
    }
    foreach ($sid in $porIdentidad.Keys) {
        $problemas.Add("'$Ruta': $($script:SidsAmplios[$sid]) tiene $($porIdentidad[$sid] -join ' + ').")
    }
    return @($problemas)
}

function Assert-ArbolProtegido {
    param(
        [Parameter(Mandatory)] [string] $Raiz,
        [switch] $SoloAvisar
    )
    $raizCompleta = [System.IO.Path]::GetFullPath($Raiz).TrimEnd('\')
    $rutas = @(
        $raizCompleta,
        (Join-Path $raizCompleta 'scripts'),
        (Join-Path $raizCompleta 'backend\app'),
        (Join-Path $raizCompleta 'backend\alembic'),
        (Join-Path $raizCompleta 'backend\sql'),
        (Join-Path $raizCompleta 'backend\.venv\Scripts'),
        (Join-Path $raizCompleta 'backend\.venv\Lib\site-packages'),
        (Join-Path $raizCompleta 'frontend\dist'),
        (Join-Path $raizCompleta 'backend\.env'),
        (Join-Path $raizCompleta 'backend\.env.backup'),
        (Join-Path $raizCompleta 'backend\.env.restore'),
        (Join-Path $raizCompleta 'backend\.env.owner')
    )
    # Las copias .env.bak-AAAAMMDD-HHMMSS que deja scripts\setup-db.ps1 también guardan contraseñas.
    $carpetaBackend = Join-Path $raizCompleta 'backend'
    if (Test-Path -LiteralPath $carpetaBackend -PathType Container) {
        foreach ($copia in @(Get-ChildItem -LiteralPath $carpetaBackend -Force -File -Filter '.env.bak-*')) { $rutas += $copia.FullName }
    }
    $problemas = New-Object System.Collections.Generic.List[string]
    foreach ($ruta in $rutas) {
        $esRaiz = ($ruta -eq $raizCompleta)
        foreach ($problema in @(Get-ProblemasAcl -Ruta $ruta -ComprobarDueno:$esRaiz)) { $problemas.Add($problema) }
    }
    $superior = Split-Path -Parent $raizCompleta
    if ($superior) {
        foreach ($problema in @(Get-ProblemasAcl -Ruta $superior -SoloBorrarHijos)) {
            $problemas.Add("$problema (puede borrar o reemplazar la carpeta del proyecto)")
        }
    }
    if ($problemas.Count -eq 0) {
        Write-Host "Árbol del proyecto protegido: ningún usuario común puede escribir en '$raizCompleta'."
        return
    }
    $texto = @(
        "El árbol del proyecto NO está protegido: usuarios comunes de este equipo pueden modificar el código y los scripts que corre la cuenta de servicio.",
        'Eso permitiría a cualquier usuario local ejecutar código como esa cuenta (leer la clave TLS y la base de datos).'
    ) + @($problemas | ForEach-Object { "  - $_" }) + @(
        'Cómo arreglarlo:',
        '  1. Instala la aplicación en una carpeta dedicada (por ejemplo C:\Flowner), no en una carpeta de usuario ni en una que herede permisos de Users, Authenticated Users o Everyone.',
        '  2. Como administrador, corre: scripts\create-service-user.ps1 -AplicarPermisosArbol (con -WhatIf primero). Deja Administradores y SYSTEM con control total, flowner-svc con lectura y ejecución, y modificación solo en logs\.',
        '  3. Vuelve a correr este script.'
    )
    if ($SoloAvisar) {
        foreach ($linea in $texto) { Write-Warning $linea }
        return
    }
    throw ($texto -join [Environment]::NewLine)
}

# --- Lectura de .env (sin imprimir valores) --------------------------------------------------------

function Read-ArchivoEnv {
    <# Devuelve un hashtable NOMBRE -> valor con las líneas CLAVE=valor de un .env (gana la última). #>
    param([Parameter(Mandatory)] [string] $Archivo)
    $valores = @{}
    if (-not (Test-Path -LiteralPath $Archivo -PathType Leaf)) { return $valores }
    foreach ($linea in Get-Content -LiteralPath $Archivo -Encoding UTF8) {
        if ($linea -notmatch '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') { continue }
        $nombre = $Matches[1]
        $valor = $Matches[2].Trim()
        if ($valor.Length -ge 2 -and ($valor[0] -eq '"' -or $valor[0] -eq "'")) {
            $cierre = $valor.IndexOf($valor[0], 1)
            if ($cierre -gt 0) { $valor = $valor.Substring(1, $cierre - 1) } else { $valor = $valor.Substring(1) }
        } else {
            $valor = ($valor -replace '\s+#.*$', '').Trim()
        }
        $valores[$nombre] = $valor
    }
    return $valores
}

function Get-ValorEnv {
    <# Variable de entorno del proceso o, si falta, valor del .env. $null si no existe. #>
    param([Parameter(Mandatory)] [string] $Nombre, [string] $ArchivoEnv)
    $valor = [Environment]::GetEnvironmentVariable($Nombre)
    if ($valor) { return $valor }
    if (-not $ArchivoEnv) { return $null }
    $valores = Read-ArchivoEnv -Archivo $ArchivoEnv
    foreach ($clave in $valores.Keys) {
        if ($clave -ieq $Nombre -and $valores[$clave]) { return $valores[$clave] }
    }
    return $null
}

function Import-ArchivoEnv {
    <# Carga en el entorno de ESTE proceso solo las variables permitidas de un .env propio de la tarea. #>
    param(
        [Parameter(Mandatory)] [string] $Archivo,
        [string[]] $Permitidas = @('BACKUP_DIR', 'BACKUP_PG_URL', 'RESTORE_PG_URL', 'PG_BIN_DIR', 'STATUS_FILE')
    )
    if (-not (Test-Path -LiteralPath $Archivo -PathType Leaf)) { return @() }
    $cargadas = New-Object System.Collections.Generic.List[string]
    $valores = Read-ArchivoEnv -Archivo $Archivo
    foreach ($clave in $valores.Keys) {
        if ($Permitidas -contains $clave.ToUpperInvariant()) {
            [Environment]::SetEnvironmentVariable($clave.ToUpperInvariant(), $valores[$clave])
            $cargadas.Add($clave.ToUpperInvariant())
        }
    }
    return @($cargadas)
}

# --- URL de base de datos sin exponer la contraseña -------------------------------------------------

function Get-UrlEnmascarada {
    <# Reemplaza todo entre el primer ':' tras el usuario y la última '@' por '***'. #>
    param([Parameter(Mandatory)] [AllowEmptyString()] [string] $Url)
    $m = [regex]::Match($Url, '^(?<pre>[A-Za-z][A-Za-z0-9+.-]*://[^:/@]*):(?<clave>.*)@(?<post>[^@]*)$')
    if (-not $m.Success) { return $Url }
    return ($m.Groups['pre'].Value + ':***@' + $m.Groups['post'].Value)
}

function Get-DestinoBaseDatos {
    <# De una URL de SQLAlchemy devuelve @{ Esquema; Host; Puerto } (nunca la contraseña). #>
    param([Parameter(Mandatory)] [string] $Url)
    $m = [regex]::Match($Url, '^(?<esq>[A-Za-z][A-Za-z0-9+.-]*)://(?<resto>.*)$')
    if (-not $m.Success) { return $null }
    $esquema = $m.Groups['esq'].Value.ToLowerInvariant()
    if ($esquema.StartsWith('sqlite')) { return @{ Esquema = 'sqlite'; Host = $null; Puerto = 0 } }
    $resto = $m.Groups['resto'].Value
    $arroba = $resto.LastIndexOf('@')
    if ($arroba -ge 0) { $resto = $resto.Substring($arroba + 1) }
    $autoridad = ($resto -split '[/?#]', 2)[0]
    $hostDestino = $autoridad
    $puerto = 5432
    if ($autoridad -match '^\[(?<h>[^\]]+)\](?::(?<p>\d+))?$') {
        $hostDestino = $Matches['h']
        if ($Matches['p']) { $puerto = [int] $Matches['p'] }
    } elseif ($autoridad -match '^(?<h>[^:]*)(?::(?<p>\d+))?$') {
        $hostDestino = $Matches['h']
        if ($Matches['p']) { $puerto = [int] $Matches['p'] }
    }
    if (-not $hostDestino) { $hostDestino = 'localhost' }
    return @{ Esquema = 'postgresql'; Host = $hostDestino; Puerto = $puerto }
}

function Test-PuertoAbierto {
    param([Parameter(Mandatory)] [string] $Servidor, [Parameter(Mandatory)] [int] $Puerto, [int] $EsperaMs = 2000)
    $cliente = New-Object System.Net.Sockets.TcpClient
    try {
        $tarea = $cliente.ConnectAsync($Servidor, $Puerto)
        if (-not $tarea.Wait($EsperaMs)) { return $false }
        return $cliente.Connected
    } catch {
        return $false
    } finally {
        $cliente.Close()
    }
}

# --- Herramientas y cuentas ---------------------------------------------------------------------------

function Get-RutaPowerShell {
    <# Ruta completa de Windows PowerShell 5.1 (nunca se busca en el PATH). #>
    $ruta = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $ruta -PathType Leaf)) { throw "No se encontró '$ruta'." }
    return $ruta
}

function Resolve-Herramienta {
    <# Ruta absoluta de un ejecutable (la indicada o la que resuelve Get-Command); $null si no existe. #>
    param([Parameter(Mandatory)] [string] $Nombre, [string] $RutaIndicada)
    $ruta = $RutaIndicada
    if (-not $ruta) {
        $comando = Get-Command $Nombre -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($comando) { $ruta = $comando.Source }
    }
    if (-not $ruta) { return $null }
    if (-not [System.IO.Path]::IsPathRooted($ruta)) { return $null }
    if (-not (Test-Path -LiteralPath $ruta -PathType Leaf)) { return $null }
    return (Resolve-Path -LiteralPath $ruta).ProviderPath
}

function Assert-HerramientaSegura {
    <# Falla (o avisa con -SoloAvisar) si el ejecutable o su carpeta los puede modificar cualquier usuario. #>
    param([Parameter(Mandatory)] [string] $Ruta, [switch] $SoloAvisar)
    $problemas = @(Get-ProblemasAcl -Ruta $Ruta) + @(Get-ProblemasAcl -Ruta (Split-Path -Parent $Ruta))
    if ($problemas.Count -eq 0) { return }
    $texto = "No se usa '$Ruta': cualquier usuario del equipo podría reemplazarlo y ejecutar código con privilegios. " +
        (($problemas | ForEach-Object { $_ }) -join ' ') +
        ' Instala la herramienta en una carpeta que solo modifiquen los administradores (por ejemplo Program Files).'
    if ($SoloAvisar) { Write-Warning $texto; return }
    throw $texto
}

function Get-ReferenciaCuenta {
    <# '*S-1-5-21-...' si la cuenta local existe (sirve para icacls en cualquier idioma); si no, EQUIPO\nombre. #>
    param([Parameter(Mandatory)] [string] $Nombre)
    $usuario = @(Get-LocalUser | Where-Object { $_.Name -eq $Nombre }) | Select-Object -First 1
    if ($usuario) { return '*' + $usuario.SID.Value }
    return "$($env:COMPUTERNAME)\$Nombre"
}

function Test-CuentaEsAdministradora {
    <# $true si la cuenta local existe y es miembro de Administradores (S-1-5-32-544) o es la cuenta RID 500. #>
    param([Parameter(Mandatory)] [string] $Nombre)
    $usuario = @(Get-LocalUser | Where-Object { $_.Name -eq $Nombre }) | Select-Object -First 1
    if (-not $usuario) { return $false }
    if ($usuario.SID.Value -match '-500$') { return $true }
    foreach ($miembro in @(Get-LocalGroupMember -SID 'S-1-5-32-544')) {
        if ($miembro.SID.Value -eq $usuario.SID.Value) { return $true }
    }
    return $false
}

# --- URL del rol dueño (.env.owner) y quién puede leerla (setup-db.ps1, db-update.ps1, update.ps1) -------

# SID de las cuentas que conservan acceso a los archivos con contraseñas.
$script:SidSistema = 'S-1-5-18'
$script:SidAdministradores = 'S-1-5-32-544'

function Read-UrlBaseDatos {
    <# Descompone una URL postgresql[+driver]://usuario:clave@host[:puerto]/base. $null si no encaja. #>
    param([Parameter(Mandatory)] [string] $Url)
    # Sin '?' ni '#': una URL con parámetros (sslmode, options...) o fragmentos podría cambiar a qué
    # servidor o base se conecta el dueño; las URL de este proyecto no los llevan.
    $m = [regex]::Match($Url, '^postgresql(?:\+[A-Za-z0-9_]+)?://(?<u>[^:/@?#]+):(?<c>[^@?#]*)@(?<h>\[[^\]?#]+\]|[^:/@\[\]?#]+)(?::(?<p>\d+))?/(?<b>[^?#/]+)\z')
    if (-not $m.Success) { return $null }
    $puerto = 5432
    if ($m.Groups['p'].Success) { $puerto = [int] $m.Groups['p'].Value }
    return @{
        Usuario = [System.Uri]::UnescapeDataString($m.Groups['u'].Value)
        Clave   = [System.Uri]::UnescapeDataString($m.Groups['c'].Value)
        Host    = $m.Groups['h'].Value.Trim('[', ']')
        Puerto  = $puerto
        Base    = $m.Groups['b'].Value
    }
}

function Get-LectoresAjenos {
    <# Lista de SID con acceso a un archivo que no son SYSTEM, Administradores ni el usuario actual
       (vacía = solo ellos). Lo usa db-update.ps1 con .env.owner. #>
    param([Parameter(Mandatory)] [string] $Ruta)
    if (-not (Test-Path -LiteralPath $Ruta -PathType Leaf)) { return @() }
    $sidActual = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $permitidos = @($script:SidSistema, $script:SidAdministradores, $sidActual)
    $ajenos = New-Object System.Collections.Generic.List[string]
    try {
        foreach ($regla in (Get-Acl -LiteralPath $Ruta).Access) {
            if ($regla.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) { continue }
            try { $sid = $regla.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value } catch { $sid = "$($regla.IdentityReference)" }
            if ($permitidos -notcontains $sid -and -not $ajenos.Contains($sid)) { $ajenos.Add($sid) }
        }
    } catch {
        return @()
    }
    return @($ajenos)
}

function Get-UrlDuenoDeArchivo {
    <# Lee DATABASE_URL de un .env.owner y comprueba que apunta al servidor, puerto y base indicados (y,
       si se da -Rol, a ese rol dueño). Devuelve @{ Url; Problema }: Problema es $null si todo cuadra. #>
    param(
        [Parameter(Mandatory)] [string] $Archivo,
        [Parameter(Mandatory)] [string] $Servidor,
        [Parameter(Mandatory)] [int] $Puerto,
        [Parameter(Mandatory)] [string] $Base,
        [string] $Rol
    )
    $url = $null
    foreach ($par in (Read-ArchivoEnv -Archivo $Archivo).GetEnumerator()) {
        if ($par.Key -ieq 'DATABASE_URL') { $url = $par.Value }
    }
    if (-not $url) { return @{ Url = $null; Problema = "'$Archivo' no tiene la línea DATABASE_URL=... del rol dueño." } }
    if ($url -match '[?#]') {
        return @{ Url = $null; Problema = "La DATABASE_URL de '$Archivo' lleva '?' o '#': no se aceptan parámetros ni fragmentos en la URL del rol dueño." }
    }
    $datos = Read-UrlBaseDatos -Url $url
    if (-not $datos) {
        return @{ Url = $null; Problema = "La DATABASE_URL de '$Archivo' no tiene la forma postgresql+psycopg://rol:contraseña@host:puerto/base." }
    }
    $hostUrl = $datos.Host.ToLowerInvariant().Replace('localhost', '127.0.0.1')
    $hostPedido = $Servidor.ToLowerInvariant().Replace('localhost', '127.0.0.1')
    $rolDistinto = ($Rol -and $datos.Usuario -cne $Rol)
    if ($rolDistinto -or $datos.Base -cne $Base -or $datos.Puerto -ne $Puerto -or $hostUrl -ne $hostPedido) {
        $esperado = "en ${Servidor}:$Puerto/$Base"
        if ($Rol) { $esperado = "'$Rol' $esperado" }
        return @{ Url = $null; Problema = ("La URL de '$Archivo' apunta a '$($datos.Usuario)' en $($datos.Host):$($datos.Puerto)/$($datos.Base), pero se pide $esperado. " +
                'Corrige el archivo o los parámetros: no se migra una base distinta de la que recibe los permisos.') }
    }
    return @{ Url = $url; Problema = $null }
}
