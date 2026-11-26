<#
.SYNOPSIS
    Restaura una copia de seguridad de Flowner en una base NUEVA o vacía.

.DESCRIPTION
    Pide confirmación, comprueba la suma SHA-256 de la copia y la restaura con
    `python -m app.ops.restore`. Se niega si la base destino ya tiene tablas (salvo
    -ReplaceEmptySchema, que solo acepta una base con tablas sin datos).

    La contraseña de PostgreSQL no va en la URL ni en la línea de comandos: la URL destino se pasa
    por una variable de entorno del proceso y la contraseña se pide con -PromptPassword (se guarda
    solo en el entorno de este proceso y se borra al terminar).

    En PostgreSQL la copia no lleva dueños ni permisos: se restaura con el rol de la URL (o -Role)
    y después hay que volver a aplicar backend\sql\roles.sql para los permisos del rol de la app.
    Con -WhatIf no hace nada; -Confirm:$false salta la pregunta de confirmación.

.PARAMETER File
    Copia a restaurar: ruta completa o nombre de un archivo de BACKUP_DIR (.dump o .sqlite).
.PARAMETER TargetUrl
    URL de la base destino, SIN contraseña. Ejemplos:
      postgresql+psycopg://flowner_owner@127.0.0.1:5432/flowner_restaurada
      sqlite:///C:/datos/flowner-restaurada.db
.PARAMETER Role
    Rol que queda como dueño de lo restaurado (PostgreSQL), por ejemplo flowner_owner.
.PARAMETER ReplaceEmptySchema
    Acepta una base destino con tablas pero sin datos y la reemplaza.
.PARAMETER PromptPassword
    Pide la contraseña de PostgreSQL por la terminal, sin mostrarla.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\restore.ps1 -File flowner-20261119-020000.dump `
        -TargetUrl postgresql+psycopg://flowner_owner@127.0.0.1:5432/flowner_nueva -PromptPassword
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('\.(dump|sqlite)$')]
    [string] $File,

    [Parameter(Mandatory)]
    # Sin ValidatePattern: su mensaje de error repetiría la URL (y su contraseña, si la llevara).
    [ValidateNotNullOrEmpty()]
    [string] $TargetUrl,

    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]{0,62}$')]
    [string] $Role,

    [switch] $ReplaceEmptySchema,

    [switch] $PromptPassword
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz 'backend\.venv\Scripts\python.exe'
$backend = Join-Path $raiz 'backend'
$variableUrl = 'FLOWNER_RESTORE_TARGET'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Error "No se encontró el entorno de Python en '$python'. Crea el entorno virtual primero."
    exit 1
}
if ($TargetUrl -notmatch '^(postgresql(\+psycopg)?|sqlite):///?\S+$') {
    Write-Error 'La URL destino no es válida (debe empezar por postgresql://, postgresql+psycopg:// o sqlite:///).'
    exit 1
}
# Nunca se imprime la URL tal cual: se enmascara todo entre el primer ':' tras el usuario y la última '@'.
$urlVisible = Get-UrlEnmascarada $TargetUrl
if ($urlVisible -ne $TargetUrl) {
    Write-Error "La URL destino no debe llevar contraseña ('$urlVisible'). Quítala y usa -PromptPassword."
    exit 1
}

$argumentos = @('-m', 'app.ops.restore', '--file', $File, '--target-url-env', $variableUrl)
if ($Role) { $argumentos += @('--role', $Role) }
if ($ReplaceEmptySchema) { $argumentos += '--replace-empty-schema' }

$descripcion = "Restaurar '$File' en '$urlVisible' (debe estar vacía o ser nueva)"
if ($PSCmdlet.ShouldProcess($urlVisible, $descripcion)) {
    $contrasenaAnterior = [Environment]::GetEnvironmentVariable('PGPASSWORD')
    $urlAnterior = [Environment]::GetEnvironmentVariable($variableUrl)
    $codigo = 1
    Push-Location -LiteralPath $backend
    try {
        if ($PromptPassword) {
            $segura = Read-Host 'Contraseña de PostgreSQL' -AsSecureString
            [Environment]::SetEnvironmentVariable('PGPASSWORD', [System.Net.NetworkCredential]::new('', $segura).Password)
        }
        [Environment]::SetEnvironmentVariable($variableUrl, $TargetUrl)
        & $python @argumentos
        $codigo = $LASTEXITCODE
    } finally {
        Pop-Location
        [Environment]::SetEnvironmentVariable('PGPASSWORD', $contrasenaAnterior)
        [Environment]::SetEnvironmentVariable($variableUrl, $urlAnterior)
    }
    if ($codigo -eq 0 -and $TargetUrl -like 'postgresql*') {
        Write-Host 'Recuerda volver a aplicar backend\sql\roles.sql: la copia no incluye los permisos.'
    }
    exit $codigo
}
