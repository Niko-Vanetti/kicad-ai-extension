# Prepara el código de KiCad AI en Windows: descarga KiCad en la etiqueta de
# BASE_TAG, copia los paneles (ai_dock) con el motor de IA y aplica los
# parches de kicad/patches.
#
# Uso: kicad\preparar.ps1 [-Destino build\kicad-src] [-Etiqueta 10.0.9]
#
# SPDX-License-Identifier: GPL-3.0-or-later
param(
    [string]$Destino = (Join-Path $PSScriptRoot "..\build\kicad-src"),
    [string]$Etiqueta = (Get-Content (Join-Path $PSScriptRoot "BASE_TAG") -Raw).Trim()
)
$ErrorActionPreference = "Stop"
$Repo = if ($env:KICAD_REPO) { $env:KICAD_REPO } else { "https://gitlab.com/kicad/code/kicad.git" }

# PowerShell no distingue mayúsculas: una función llamada "Git" se llamaría a sí
# misma al ejecutar "git". Por eso se llama Invoke-Git y usa git.exe.
# core.autocrlf=false deja el código de KiCad con saltos de línea LF, como los
# parches; con CRLF, git apply no encontraría el contexto.
function Invoke-Git { & git.exe -c core.autocrlf=false @args; if ($LASTEXITCODE -ne 0) { throw "git $args falló" } }

if (Test-Path (Join-Path $Destino ".git")) {
    Write-Host "Usando el código ya descargado en $Destino"
    Invoke-Git -C $Destino fetch --depth 1 origin "refs/tags/${Etiqueta}:refs/tags/${Etiqueta}"
    Invoke-Git -C $Destino checkout --force $Etiqueta
    Invoke-Git -C $Destino clean -fdq
} else {
    Write-Host "Descargando KiCad $Etiqueta en $Destino"
    Invoke-Git clone --config core.autocrlf=false --depth 1 --branch $Etiqueta $Repo $Destino
}

$panelesDestino = Join-Path $Destino "ai_dock"
if (Test-Path $panelesDestino) { Remove-Item -Recurse -Force $panelesDestino }
Copy-Item -Recurse (Join-Path $PSScriptRoot "ai_dock") $panelesDestino

# El motor de IA en Python va dentro de ai_dock/motor (ver motor.txt).
$motorDestino = Join-Path $panelesDestino "motor"
if (Test-Path $motorDestino) { Remove-Item -Recurse -Force $motorDestino }
New-Item -ItemType Directory -Force $motorDestino | Out-Null
Get-Content (Join-Path $PSScriptRoot "motor.txt") | Where-Object { $_ -and -not $_.StartsWith("#") } | ForEach-Object {
    Copy-Item -Recurse (Join-Path $PSScriptRoot "..\$_") $motorDestino
}
Get-ChildItem -Path $motorDestino -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

Get-ChildItem (Join-Path $PSScriptRoot "patches\*.patch") | Sort-Object Name | ForEach-Object {
    Write-Host "Aplicando $($_.Name)"
    Invoke-Git -C $Destino apply --whitespace=nowarn $_.FullName
}

Write-Host "Listo: $Destino tiene KiCad $Etiqueta con los paneles de KiCad AI."
