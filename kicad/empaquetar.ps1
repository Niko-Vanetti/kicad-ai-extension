# Completa la carpeta instalada por CMake para que KiCad AI funcione en un
# Windows sin nada más: DLL, Python, ngspice, plantillas y el índice de las
# bibliotecas (los símbolos, huellas y modelos 3D se bajan al usarlos). Sigue los pasos de kicad-win-builder, el empaquetador oficial.
#
# Uso: kicad\empaquetar.ps1 -Arbol "C:\k\KiCad AI" -Vcpkg C:\k\build\vcpkg_installed\x64-windows
#
# SPDX-License-Identifier: GPL-3.0-or-later
param(
    [Parameter(Mandatory)][string]$Arbol,
    [Parameter(Mandatory)][string]$Vcpkg,
    [string]$Trabajo = "C:\k\paquete",
    [string]$Etiqueta = (Get-Content (Join-Path $PSScriptRoot "BASE_TAG") -Raw).Trim()
)
$ErrorActionPreference = "Stop"
$Empaquetador = "f8a086c150f104b1332c3c4b766fe18863371ddf"    # kicad-win-builder
$bin = Join-Path $Arbol "bin"
$share = Join-Path $Arbol "share"

function Invoke-Paso([string]$Que, [scriptblock]$Orden) {
    Write-Host "== $Que"
    & $Orden
    if ($LASTEXITCODE -ne 0) { throw "$Que falló ($LASTEXITCODE)" }
}

# robocopy usa los códigos 0 a 7 para «bien».
function Copy-Arbol([string]$De, [string]$A, [string[]]$Mas = @()) {
    if (-not (Test-Path $De)) { throw "No existe $De" }
    & robocopy.exe $De $A /E /NFL /NDL /NJH /NJS /NP @Mas | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "No se pudo copiar $De" }
    $global:LASTEXITCODE = 0
}

New-Item -ItemType Directory -Force $Trabajo | Out-Null

Write-Host "== Bibliotecas de vcpkg"
Get-ChildItem (Join-Path $Vcpkg "bin\*.dll") |
    Where-Object { $_.Name -notin "SPIRV-Tools-shared.dll", "vulkan-1.dll" } |
    Copy-Item -Destination $bin -Force
Copy-Arbol (Join-Path $Vcpkg "etc") (Join-Path $Arbol "etc")
Copy-Arbol (Join-Path $Vcpkg "lib\ngspice") (Join-Path $Arbol "lib\ngspice")
if (Test-Path (Join-Path $Vcpkg "share\locale")) {
    Copy-Arbol (Join-Path $Vcpkg "share\locale") (Join-Path $share "locale")
}
# ngspice busca los modelos sin el «64» que añade su compilación.
Get-ChildItem (Join-Path $Arbol "lib\ngspice\*64.cm") |
    ForEach-Object { Move-Item $_.FullName ($_.FullName -replace "64\.cm$", ".cm") -Force }

Write-Host "== Python"
Copy-Arbol (Join-Path $Vcpkg "tools\python3") $bin @("/XD", "Scripts", "__pycache__")
$apoyo = Join-Path $Trabajo "win-builder"
if (-not (Test-Path $apoyo)) {
    Invoke-Paso "Archivos de apoyo oficiales" {
        git clone --quiet https://gitlab.com/kicad/packaging/kicad-win-builder.git $apoyo
        if ($LASTEXITCODE -eq 0) { git -C $apoyo checkout --quiet $Empaquetador }
    }
}
$apoyo = Join-Path $apoyo "support"
Copy-Item (Join-Path $apoyo "sitecustomize.py") (Join-Path $bin "Lib\site-packages") -Force
Copy-Item (Join-Path $apoyo "kicad-cmd.bat") $bin -Force
$python = Join-Path $bin "python.exe"
Invoke-Paso "pip" { & $python -m ensurepip --upgrade }
Invoke-Paso "Paquetes de wxPython" { & $python -m pip install --no-warn-script-location -r (Join-Path $apoyo "wxrequirements.txt") }
Invoke-Paso "Paquetes extra" { & $python -m pip install --no-warn-script-location -r (Join-Path $apoyo "extrarequirements.txt") }
Invoke-Paso "Manifiesto UTF-8 de Python" { mt.exe -nologo -manifest (Join-Path $apoyo "python.manifest") "-outputresource:$python;#1" }

# Empaquetar los símbolos usa el kicad-cli recién armado: si faltara una DLL, falla aquí.
Invoke-Paso "kicad-cli" { & (Join-Path $bin "kicad-cli.exe") version }
$ruta = $env:Path
$env:Path = "$env:Path;$bin"
$env:PYTHONUTF8 = "1"
foreach ($nombre in "kicad-symbols", "kicad-footprints", "kicad-templates", "kicad-packages3D") {
    $fuente = Join-Path $Trabajo $nombre
    Invoke-Paso "Descargar $nombre $Etiqueta" {
        git -c advice.detachedHead=false clone --quiet --depth 1 --branch $Etiqueta "https://gitlab.com/kicad/libraries/$nombre.git" $fuente
    }
    Invoke-Paso "Configurar $nombre" {
        cmake -G Ninja -S $fuente -B "$fuente\build" "-DCMAKE_INSTALL_PREFIX=$Arbol" -DKICAD_PACK_SYM_LIBRARIES=ON
    }
    Invoke-Paso "Preparar $nombre" { cmake --build "$fuente\build" --parallel 4 | Select-Object -Last 3 }
    Invoke-Paso "Instalar $nombre" { cmake --install "$fuente\build" | Out-Null }
    Remove-Item -Recurse -Force $fuente
}
$env:Path = $ruta

# KiCad AI simula en su propio panel: lo que solo servía al simulador de KiCad no se incluye.
foreach ($sobra in "symbols\Simulation_SPICE.kicad_sym", "symbols\Simulation_SPICE.sp", "demos\simulation") {
    $ruta_sobra = Join-Path $share "kicad\$sobra"
    if (Test-Path $ruta_sobra) { Remove-Item -Recurse -Force $ruta_sobra }
}
$tabla = Join-Path $share "kicad\template\sym-lib-table"
$filas = [IO.File]::ReadAllLines($tabla) | Where-Object { $_ -notmatch '\(name "Simulation_SPICE"\)' }
[IO.File]::WriteAllLines($tabla, $filas)        # sin BOM

# Las bibliotecas pesan 4 GB: se instala lo que hay en cada una, y cada cual se baja la primera vez que se usa.
Invoke-Paso "Índice de las bibliotecas" {
    & $python (Join-Path $PSScriptRoot "indice_bibliotecas.py") (Join-Path $share "kicad") (Join-Path $share "kicad\bibliotecas") $Etiqueta
}
foreach ($grande in "symbols", "footprints", "3dmodels", "demos") {
    $carpeta = Join-Path $share "kicad\$grande"
    if (Test-Path $carpeta) { Remove-Item -Recurse -Force $carpeta }
}

# El compilador del simulador, el enrutador y el visor de PDF van dentro: nadie tiene que bajar nada.
Push-Location (Join-Path $bin "scripting\plugins\org.niko.kicad-ai")
try { Invoke-Paso "Herramientas incluidas" { & $python -m kicad_ai.incluir (Join-Path $Arbol "herramientas") } }
finally { Pop-Location }

foreach ($necesario in "bin\python311.dll", "bin\ngspice.dll", "bin\Lib\site-packages\wx",
                       "lib\ngspice\analog.cm", "share\kicad\template\sym-lib-table",
                       "share\kicad\bibliotecas\simbolos.txt", "share\kicad\bibliotecas\huellas.txt",
                       "share\kicad\bibliotecas\modelos.txt", "share\kicad\bibliotecas\version", "share\kicad\internat\es",
                       "bin\scripting\plugins\org.niko.kicad-ai\main.py",
                       "herramientas\fastroute", "herramientas\pypdfium2", "herramientas\ziglang-0.17.1", "herramientas\arduino") {
    if (-not (Test-Path (Join-Path $Arbol $necesario))) { throw "Falta $necesario en el paquete" }
}
Write-Host "Paquete completo en $Arbol"
