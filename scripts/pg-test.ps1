<#
.SYNOPSIS
    Maneja el PostgreSQL portátil de pruebas (carpeta tools\) y corre la suite del backend contra él.

.DESCRIPTION
    - Sin parámetros o con -Status: muestra si el clúster está corriendo.
    - -Start: arranca el clúster en segundo plano (pg_ctl sin -w) y espera a que acepte conexiones.
    - -Stop: lo detiene (modo fast).
    - -Clean: borra las bases flowner_test_* y flowner_h7_* que hayan quedado de ejecuciones rotas.
    - -Run: arranca el clúster si hace falta, exporta FLOWNER_TEST_DATABASE_URL solo para este
      proceso y corre pytest desde backend\ (los argumentos extra de pytest van en -PytestArgs).
    - -ExportEnv: exporta FLOWNER_TEST_DATABASE_URL en la sesión actual. Para que la variable
      sobreviva hay que llamar al script con "punto y espacio" (dot-sourcing):
          . .\scripts\pg-test.ps1 -ExportEnv

    La contraseña del superusuario se lee de tools\pg-superuser.pw; nunca se imprime ni se copia.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\pg-test.ps1 -Run
    # Con argumentos de pytest (varios): desde una sesión de PowerShell abierta, no con -File
    & .\scripts\pg-test.ps1 -Run -PytestArgs '-k','not h7','-x'
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$Start,
    [switch]$Stop,
    [switch]$Status,
    [switch]$Clean,
    [switch]$Run,
    [switch]$ExportEnv,
    [string[]]$PytestArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $root 'tools'
$bin = Join-Path $tools 'postgres\bin'
$data = Join-Path $tools 'pgdata'
$log = Join-Path $tools 'postgres.log'
$pwFile = Join-Path $tools 'pg-superuser.pw'
$pgHost = '127.0.0.1'
$pgPort = 54329
$pgUser = 'flowner_pg'

foreach ($p in @($bin, $data)) {
    if (-not (Test-Path -LiteralPath $p)) {
        throw "No existe '$p'. El PostgreSQL portátil no está instalado en tools\."
    }
}

function Test-PgReady {
    & (Join-Path $bin 'pg_isready.exe') -h $pgHost -p $pgPort -q
    return ($LASTEXITCODE -eq 0)
}

function Start-Cluster {
    if (Test-PgReady) {
        Write-Host "PostgreSQL ya está corriendo en ${pgHost}:$pgPort."
        return
    }
    if ($PSCmdlet.ShouldProcess("clúster en $data", 'Arrancar PostgreSQL')) {
        # Sin -w y en una ventana oculta: con -w en primer plano la terminal se cuelga.
        Start-Process -FilePath (Join-Path $bin 'pg_ctl.exe') `
            -ArgumentList @('start', '-D', "`"$data`"", '-l', "`"$log`"") `
            -WindowStyle Hidden | Out-Null
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-PgReady) {
                Write-Host "PostgreSQL arrancó en ${pgHost}:$pgPort."
                return
            }
        }
        throw "PostgreSQL no aceptó conexiones en 30 s; revisa '$log'."
    }
}

function Stop-Cluster {
    if (-not (Test-PgReady)) {
        Write-Host 'PostgreSQL ya estaba detenido.'
        return
    }
    if ($PSCmdlet.ShouldProcess("clúster en $data", 'Detener PostgreSQL')) {
        Start-Process -FilePath (Join-Path $bin 'pg_ctl.exe') `
            -ArgumentList @('stop', '-D', "`"$data`"", '-m', 'fast') `
            -WindowStyle Hidden | Out-Null
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 500
            if (-not (Test-PgReady)) {
                Write-Host 'PostgreSQL detenido.'
                return
            }
        }
        throw 'PostgreSQL no se detuvo en 30 s.'
    }
}

function Set-TestEnvironment {
    if (-not (Test-Path -LiteralPath $pwFile)) {
        throw "Falta '$pwFile' (contraseña del superusuario de pruebas)."
    }
    $secret = (Get-Content -LiteralPath $pwFile -Raw).Trim()
    $encoded = [System.Uri]::EscapeDataString($secret)
    $env:FLOWNER_TEST_DATABASE_URL = "postgresql+psycopg://${pgUser}:$encoded@${pgHost}:$pgPort/postgres"
    Write-Host 'FLOWNER_TEST_DATABASE_URL exportada para esta sesión (contraseña oculta).'
}

function Clear-TestDatabases {
    if (-not (Test-PgReady)) { throw 'PostgreSQL no está corriendo.' }
    $secret = (Get-Content -LiteralPath $pwFile -Raw).Trim()
    $env:PGPASSWORD = $secret
    try {
        $psql = Join-Path $bin 'psql.exe'
        $names = & $psql -h $pgHost -p $pgPort -U $pgUser -d postgres -At -c `
            "SELECT datname FROM pg_database WHERE datname LIKE 'flowner\_test\_%' OR datname LIKE 'flowner\_h7\_%'"
        foreach ($name in @($names | Where-Object { $_ })) {
            # Solo nombres de base de pruebas con forma segura: nada que se pueda colar en el SQL.
            if ($name -cnotmatch '^flowner_[a-z0-9_]+$') {
                Write-Warning "Se omite la base '$name': su nombre no cumple ^flowner_[a-z0-9_]+$."
                continue
            }
            if ($PSCmdlet.ShouldProcess($name, 'Borrar base de pruebas')) {
                & $psql -h $pgHost -p $pgPort -U $pgUser -d postgres -q -c "DROP DATABASE `"$name`" WITH (FORCE)"
                Write-Host "Borrada: $name"
            }
        }
    }
    finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
}

if ($Start) { Start-Cluster }
if ($Stop) { Stop-Cluster }
if ($Clean) { Clear-TestDatabases }
if ($ExportEnv) { Set-TestEnvironment }

if ($Run) {
    Start-Cluster
    Set-TestEnvironment
    $python = Join-Path $root 'backend\.venv\Scripts\python.exe'
    Push-Location (Join-Path $root 'backend')
    try {
        & $python -m pytest @PytestArgs
        exit $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
}

if ($Status -or -not ($Start -or $Stop -or $Clean -or $ExportEnv -or $Run)) {
    if (Test-PgReady) {
        Write-Host "PostgreSQL corriendo en ${pgHost}:$pgPort."
    }
    else {
        Write-Host 'PostgreSQL detenido.'
    }
}
