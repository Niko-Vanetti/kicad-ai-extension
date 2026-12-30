# KiCad AI: los paneles dentro de KiCad

Esta carpeta convierte el KiCad oficial en **KiCad AI**: la misma versión
estable, compilada desde su etiqueta, con dos paneles nativos más. No hay
HTML ni ventanas aparte; los paneles se acoplan como el de Propiedades.

- **Trace PCB** (izquierda): la IA, con los problemas de la placa y el chat. Comparte columna
  con Propiedades; se cambia con las pestañas de arriba o con el botón de Propiedades de KiCad.
- **Herramientas** (abajo): Simulación, Componentes, Fabricación, Firmware y
  Módulos.
- **Ver > Paneles** tiene una casilla para cada uno. KiCad AI recuerda si los
  dejaste abiertos en `kicad_ai_paneles.txt`, junto a tu configuración.
- La primera vez se muestran el asistente, las herramientas y Propiedades, para
  que Propiedades no quede escondida.

El aspecto final está en `docs/DISENO_INTERFAZ.md`.

## Cómo habla el asistente con la IA

El panel en C++ solo dibuja. Quien habla con la IA es el motor en Python de
este repositorio, el mismo que usa el resto de la extensión:

1. KiCad AI instala el motor como plugin de la API de KiCad
   (`org.niko.kicad-ai`, carpeta `plugins` de KiCad). La lista de lo que se
   copia está en `motor.txt`.
2. Con el servidor de API encendido (Preferencias > Plugins > Habilitar
   servidor de API), KiCad crea solo su entorno de Python e instala
   `requirements.txt`. El panel usa ese Python; si aún no existe, usa el
   intérprete configurado en KiCad o el del sistema.
3. El panel arranca `python -m kicad_ai.panel_bridge` y le habla con una línea
   JSON por mensaje (`hello`, `configure`, `models`, `send`, `reset`,
   `problems`, `simulate`, `quit`). Las respuestas del chat llegan por partes:
   texto, herramienta usada, avisos y `done`. `problems` devuelve de una vez la
   lista de problemas de la placa (de KiCad por su API, o del archivo si la API
   no contesta), con su tipo, medidas, zona en mm y redes. `simulate` recibe el
   esquemático, el análisis (`auto`, `tran`, `op`, `ac`), las sondas y la ruta
   de `kicad-cli`; exporta la netlist, la corre en ngspice y devuelve las
   curvas ya reducidas (600 puntos por sonda) o los valores del punto de
   operación. `components` busca en las bibliotecas de símbolos (devuelve los
   mejores y el total), `component` da la ficha de un símbolo, y `shares`,
   `share_decide` y `share_policy` llevan la cola de modelos por compartir.
   `fab` lleva la pestaña Fabricación con una `action`: `overview` (fábrica,
   opciones, lista de materiales y propuestas de cambio), `option`, `stock`,
   `substitutes`, `use_substitute`, `decide`, `revert` y `prepare` (DRC,
   gerbers, BOM y CPL en la carpeta de la fábrica; no sube nada ni hace
   pedidos). `firmware` lleva la pestaña Firmware con una `action`:
   `overview` (chip, carpeta del código, herramientas, pasos para instalar lo
   que falta y caminos de subida revisados en el cobre o en el esquema), `set`,
   `new_project`, `run` (compila, sube a la placa simulada y la corre),
   `live_start`, `live_status` y `live_stop`. `modules` lleva la pestaña
   Módulos con una `action`: `overview` (módulos del proyecto, su estado en la
   placa guardada, el encaje de cada pieza y sus señales) y `place` (coloca un
   módulo en el KiCad abierto con `x`, `y`, `rotation` y `side`, por la API de
   KiCad). Cada orden de componentes, fabricación, firmware y colocación de
   módulos corre en su propio hilo para no frenar el chat; solo se prepara un
   pedido, se sube un firmware y se coloca un módulo a la vez.
4. Las claves de API se guardan en el almacén seguro del sistema (llavero de
   Windows, Llavero de macOS, Secret Service en Linux). El proveedor y el
   modelo elegidos se guardan en `kicad_ai_asistente.txt`, sin claves.

Para probar el motor sin reinstalar KiCad AI, apunta `KICAD_AI_MOTOR` a la
raíz de este repositorio.

## Qué hay aquí

| Ruta | Qué es |
| --- | --- |
| `BASE_TAG` | Versión de KiCad sobre la que se compila (siempre la última estable). |
| `VERSION` | Versión de KiCad AI. Se sube antes de publicar otra. |
| `ai_dock/` | Código C++ de los paneles. `ai_dock_logic.h` es lógica sin interfaz y tiene pruebas. |
| `ai_dock/ai_problem_list.*` | La lista de problemas del asistente. |
| `ai_dock/ai_tools_panel.*` | El panel de abajo: osciloscopio, multímetro, sondas y lecturas. |
| `ai_dock/ai_canvas_link.*` | Zonas de color, círculos con «!», la ventanita de recomendación y Alt + clic sobre el lienzo. |
| `ai_dock/ai_part_card.*` | La ficha de la pieza elegida en «Colocar símbolos»: huella, patillas, simulación, precio y stock. |
| `ai_dock/ai_share_card.*` | «Compartir modelos»: la cola de subidas a la base comunitaria. |
| `ai_dock/ai_fab_page.*` | Fabricación, el archivo `.kicad_fab` de cada placa: opciones del pedido, lista de materiales con stock, sustitutos y archivos para la fábrica. |
| `ai_dock/ai_firmware_page.*` | La pestaña Firmware: carpeta del código, caminos de subida, pines y consola de la placa simulada, que recibe y envía. |
| `ai_dock/ai_modules_page.*` | La pestaña Módulos: estado de cada módulo, encaje de sus piezas, colocar en la placa y señales. |
| `ai_dock/sch/` | Se compila dentro del editor de esquemas: ubica cada problema en sus redes y abre la hoja donde está. |
| `ai_dock/gestor/` | Se compila dentro del ejecutable `kicad`: las manos de la IA en la ventana principal, que crean y abren proyectos y pasan el encargo al chat del editor. |
| `ai_dock/mesa/` | También va en `kicad`: la simulación real, una mesa 3D con las placas del proyecto, motores, ESC, cables y carcasa funcionando juntos. El cálculo es de `kicad_ai/sim/real.py`. |
| `patches/` | Los cambios mínimos a KiCad: enlazar `ai_dock`, crear los paneles y añadirlos al menú Ver. El `0005` lee cada biblioteca cuando se usa, no todas al abrir, y adelgaza los pines en memoria. Los selectores de símbolos y huellas usan un resumen de cada biblioteca (`library_summary.h`) en vez de tenerlas todas abiertas. El `0006` pone el chat en la ventana principal. El `0007` da un canal propio a cada KiCad abierto en Windows, para que la IA hable con el suyo. El `0008` separa los pasos de deshacer de la persona y los de Trace PCB (`undo_owner.h`), quita la ventana del simulador de KiCad (se simula en el panel propio; los modelos y ngspice siguen), limpia las barras, agrupa los lanzadores en tarjetas y anima la hoja donde trabaja la IA. El `0009` quita lo que quedaba de ese simulador (botón, menús, casillas y marcas) y cambia el borde azul al pasar el ratón por un fondo suave (`soft_highlight.h`). El `0010` pone la lista de proyectos de la persona donde estaba el árbol de archivos y deja colocar un bloque de otro proyecto sin preguntas. El `0011` quita la barra de iconos de esa ventana, que repite lo que hace la lista. El `0012` pone el botón de la simulación real junto a los del esquemático y la PCB. El `0015` abre cada proyecto en una pestaña: reconoce los bloqueos que dejó un KiCad ya cerrado, no enseña la ventana hasta que está pintada, anima la apertura de los editores y recupera los cambios sin guardar sin preguntar (gana lo más nuevo y lo sustituido queda en el historial). El `0016` deja a la derecha de la ventana principal solo el visor del proyecto, quita las ventanas de carga de los editores. El `0017` enseña en ese visor la hoja, la placa y el 3D con los lienzos de los propios editores, y centra la hoja al abrir el editor de esquemas. El `0018` renueva la ventana «Colocar símbolos» (búsqueda en español, tipos de pieza y ficha) y pone Fabricación en el menú Archivo del editor de placas; además quita el asistente del primer arranque: las bibliotecas de KiCad quedan puestas solas. Los proyectos van en `Documentos\KiCad AI`; la persona elige otro sitio en la bienvenida o en el menú de la lista, y dentro se crea una carpeta `KiCad AI`. El `0019` baja las bibliotecas oficiales al usarlas (`online_libraries.h`, con el índice que hace `indice_bibliotecas.py`), deja editar la hoja y la placa en el visor de la ventana principal y no avisa por un archivo que bloqueó este mismo programa o uno ya cerrado (`kicad_process.h`): si la misma persona lo tiene en otra ventana, va a ella; solo pregunta si lo tiene otra persona u otro equipo. También usa el Python propio si el guardado en los ajustes ya no existe, pone la configuración de la IA en el menú Preferencias y enseña el historial local como una línea de tiempo (`ai_history_list.h`). |
| `preparar.sh` / `preparar.ps1` | Descargan KiCad en `BASE_TAG`, copian `ai_dock` y aplican los parches. |
| `dependencias-ubuntu.txt` | Paquetes para compilar en Ubuntu 24.04. |
| `empaquetar.ps1` | Completa la carpeta de Windows con DLL, Python, ngspice, símbolos, huellas, plantillas, modelos 3D y las herramientas del motor (`herramientas`). |
| `prueba_humo.ps1` | Abre KiCad y los dos editores en Windows sin nada del entorno de compilación. |
| `prueba_humo.sh` | Abre los dos editores en una pantalla virtual y saca capturas. |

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
kicad\empaquetar.ps1 -Arbol "C:\k\KiCad AI" -Vcpkg C:\k\build\vcpkg_installed\x64-windows
```

KiCad AI se instala aparte del KiCad oficial y usa su misma configuración.

`empaquetar.ps1` descarga las bibliotecas solo para hacer su índice
(`share\kicad\bibliotecas`, 9 MB) y luego las quita. Sin ese índice, como al
compilar a mano o en Linux, KiCad AI usa las bibliotecas instaladas.

## Versión nueva de KiCad

Cada lunes, `version-kicad.yml` mira si salió una versión estable nueva. Si
los parches se aplican, abre un PR que cambia `BASE_TAG`; si no, abre un aviso
para rehacer el parche.

## Cambiar los parches

Edita la copia preparada en `build/kicad-src` y vuelve a generar el parche:

```bash
git -C build/kicad-src diff -- . ':!ai_dock' > kicad/patches/0001-paneles-kicad-ai.patch
```

## Publicar una versión

Nada se publica solo. Cada cambio en `main` deja los paquetes de Windows y Linux
como artefactos de CI. Cuando alguien haya probado esa compilación:

```bash
gh workflow run kicad-ai-release.yml -f sha=<commit de main probado>
```

El flujo crea `v` + `VERSION` con esos mismos paquetes, sin recompilar, y se niega si la
versión ya existe. Después sube `VERSION` para la siguiente.

## Actualizaciones de KiCad AI

Al publicar una versión, quien tenga una anterior ve un aviso en la ventana principal con el botón
**Actualizar**. Se descarga mientras sigue trabajando, y con **Reiniciar y actualizar** KiCad se
cierra, la versión nueva ocupa el lugar de la instalada y se vuelve a abrir. Los proyectos y los
ajustes no se tocan. Si la nueva no arranca, vuelve la anterior.

- Las distribuciones de CI llevan su versión (`v1.0.0`) en `kicad_ai/release.txt`; una copia
  compilada a mano no la lleva y no se actualiza.
- Se consulta la última versión estable de GitHub cada 6 horas como mucho, si la comprobación de
  actualizaciones de KiCad está activada. A mano: menú **···** → **Buscar actualizaciones**.
- El paquete se acepta si coinciden el tamaño y el SHA-256 que publica GitHub. Es una comprobación
  de integridad, no una firma independiente.
- La 1.0.0 todavía no lleva este botón: descarga el paquete y avisa, y hay que extraerlo a mano
  esa vez.
- Para no consultar nunca, inicia KiCad con `KICAD_AI_NO_UPDATES=1`.

## Mientras la IA dibuja

Se puede seguir trabajando en otra parte de la hoja o en otra hoja. Si el clic cae en la pieza o el
bloque donde la IA está trabajando en ese momento, sale un aviso animado («¡Eh! ¡Que estoy trabajando
aquí!») que aparta el cursor, y ese clic no llega al dibujo. A los pocos segundos de acabar ahí, la
zona queda libre. Está en `ai_dock/ai_work_guard.cpp`.

**La conversación se queda con el proyecto.** Al volver a abrirlo, el chat sigue donde estaba, también
tras un apagón o si KiCad se cerró a mitad de una respuesta: escribe «sigue» y la IA continúa. Vale
para cualquier modelo: al cambiar de IA, la nueva recibe lo hablado. La ventana del esquema y la de la
placa comparten la conversación. Se guarda en tu PC, en `~/.kicad-ai/chats`, y no en la carpeta del
proyecto; el botón de conversación nueva empieza de cero.

Al terminar, la IA aprieta los bloques que dibujó, quita los marcos vacíos y los alinea. Lo que colocó
la persona y los bloques de antes no se mueven.

## Sondas en el lienzo

En **Herramientas → Simulación**, ejecuta el análisis del proyecto guardado.
En transitorio y AC, cada canal de tensión visible tiene un círculo del color
de la curva. Ocultar la curva retira su marca. Las corrientes de componentes
no se asignan a un nodo de tensión.

En punto de operación, abre **Sondas → + Añadir** para elegir las redes de
**Punta +** y **Punta −**. La primera fila de Lecturas muestra V(+) − V(−).
La referencia predeterminada es GND a 0 V. Si la referencia del proyecto
tiene otro nombre, la marca GND puede quedar sin ubicación.

El esquemático usa la red de la hoja visible y la placa da prioridad al pad
seleccionado en esa red, o al primero que encuentre. Vuelve a simular tras
mover o seleccionar pads. Las marcas se calculan en el editor donde simulas,
sin modificar el diseño. Las redes sin coincidencia no llevan marca.
