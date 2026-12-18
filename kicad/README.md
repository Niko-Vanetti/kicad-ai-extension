# KiCad AI: los paneles dentro de KiCad

Esta carpeta convierte el KiCad oficial en **KiCad AI**: la misma versión
estable, compilada desde su etiqueta, con dos paneles nativos más. No hay
HTML ni ventanas aparte; los paneles se acoplan como el de Propiedades.

- **Asistente de diseño** (izquierda): el chat con la IA.
- **Herramientas** (abajo): Simulación, Componentes, Fabricación, Firmware y
  Módulos.
- **Ver > Paneles** tiene una casilla para cada uno. KiCad AI recuerda si los
  dejaste abiertos en `kicad_ai_paneles.txt`, junto a tu configuración.
- La primera vez se muestran el asistente, las herramientas y Propiedades, para
  que Propiedades no quede escondida.

El aspecto final está en `docs/DISENO_INTERFAZ.md`.

## Qué hay aquí

| Ruta | Qué es |
| --- | --- |
| `BASE_TAG` | Versión de KiCad sobre la que se compila (siempre la última estable). |
| `ai_dock/` | Código C++ de los paneles. `ai_dock_logic.h` es lógica sin interfaz y tiene pruebas. |
| `patches/` | Los cambios mínimos a KiCad: enlazar `ai_dock`, crear los paneles y añadirlos al menú Ver. |
| `preparar.sh` / `preparar.ps1` | Descargan KiCad en `BASE_TAG`, copian `ai_dock` y aplican los parches. |
| `dependencias-ubuntu.txt` | Paquetes para compilar en Ubuntu 24.04. |
| `prueba_humo.sh` | Abre los dos editores en una pantalla virtual y saca capturas. |
| `ai_dock/vista_previa/` | Ventana de prueba con los paneles, sin compilar KiCad (solo hace falta wxWidgets). |

## Compilar en Linux

```bash
sudo apt-get install -y $(grep -v '^#' kicad/dependencias-ubuntu.txt)
kicad/preparar.sh build/kicad-src
cmake -G Ninja -S build/kicad-src -B build/kicad -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="$HOME/kicad-ai" -DKICAD_BUILD_QA_TESTS=OFF
cmake --build build/kicad && cmake --install build/kicad
```

## Compilar en Windows

KiCad AI usa la misma receta que el KiCad oficial: Visual Studio 2022 y vcpkg.
El flujo `.github/workflows/kicad-ai-windows.yml` hace todo el proceso y deja
una carpeta portátil **KiCad AI** como artefacto; para compilar a mano, sigue
los mismos pasos en una consola de Visual Studio:

```powershell
kicad\preparar.ps1 -Destino C:\k\src
cmake -G Ninja -S C:/k/src -B C:/k/build -DCMAKE_BUILD_TYPE=Release `
      -DCMAKE_TOOLCHAIN_FILE="$env:VCPKG_ROOT/scripts/buildsystems/vcpkg.cmake" `
      -DCMAKE_INSTALL_PREFIX="C:/k/KiCad AI"
cmake --build C:/k/build
cmake --install C:/k/build
```

KiCad AI se instala aparte del KiCad oficial y usa su misma configuración y
bibliotecas.

## Versión nueva de KiCad

Cada lunes, `version-kicad.yml` mira si salió una versión estable nueva. Si
los parches se aplican, abre un PR que cambia `BASE_TAG`; si no, abre un aviso
para rehacer el parche.

## Cambiar los parches

Edita la copia preparada en `build/kicad-src` y vuelve a generar el parche:

```bash
git -C build/kicad-src diff -- . ':!ai_dock' > kicad/patches/0001-paneles-kicad-ai.patch
```
