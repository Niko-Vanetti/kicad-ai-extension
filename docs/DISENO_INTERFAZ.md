# Diseño de la interfaz de KiCad AI

Diseño final aprobado por Niko el 17 de diciembre de 2026, a partir de sus
notas en [NOTAS_DISENO_NIKO.md](NOTAS_DISENO_NIKO.md) y de sus correcciones a
las maquetas.

![Editor de placas](img/maqueta-final-editor-placas.png)

![Editor de esquemas](img/maqueta-final-editor-esquemas.png)

Las imágenes son maquetas: el lienzo muestra siempre el proyecto real que
tengas abierto, no un ejemplo.

## Distribución

KiCad AI es una edición de KiCad compilada con dos paneles propios, acoplados
con el mismo sistema de paneles de KiCad (wxAUI). Se pueden mover, cerrar y
volver a abrir desde **Ver > Paneles**, y KiCad recuerda su tamaño y posición.

| Zona | Qué hay |
|---|---|
| Izquierda, borde de la ventana | **Trace PCB**: la IA, con una tarjeta para Problemas y otra para el Chat. Comparte columna con **Propiedades**: dos pestañas arriba cambian de una a otra. |
| Izquierda, junto al asistente | **Propiedades** de KiCad, siempre visible. Si falta espacio, se encogen los dos paneles, nunca se oculta uno. |
| Centro | El lienzo de KiCad con tu esquema o tu placa. |
| Abajo | **Herramientas**: Simulación, Firmware y Módulos. Todo lo que no es la IA va aquí. |
| Derecha | Apariencia y barras de KiCad, como en el KiCad oficial. |

Los colores salen del fondo de la ventana de KiCad, así que siguen el tema
claro u oscuro del sistema. No hay controles nativos blancos: botones,
pestañas y cajas de texto se dibujan con los colores del tema.

## Lo que señala la IA

La IA no escribe etiquetas sobre el lienzo. Señala cada problema con el color
de su tipo:

| Color | Tipo | Ejemplos |
|---|---|---|
| Rojo | Error eléctrico o de fabricación | Pista más cerca del borde de lo que fabrica JLCPCB, cortocircuito, pin de selección flotando |
| Amarillo | Problema de señal | Pistas paralelas con capacidad parásita y diafonía, rizado en una alimentación, subida lenta en un bus |
| Verde | Falta una pieza recomendada | Diodo TVS en un conector, condensador de desacople, resistencia de pull-up |
| Azul | Mejora opcional | Vía sin tapar en un pad, pin libre que podría usarse |

- En la placa y en el esquema, cada aviso es un círculo de su color con un
  **!**, como las sondas.
- Los avisos que quedarían encimados salen como **un solo círculo con su
  número**, del color del más importante. Al acercar el zoom se separan. En la
  ventanita, **‹ 1 de 7 ›** pasa de uno a otro.
- **En la placa**, el aviso elegido o bajo el ratón ilumina además su zona, con
  un borde fino de contorno oscuro que se ve sobre cualquier capa de cobre.
- **Pasar el ratón** sobre la marca muestra la recomendación en una
  ventanita: el tipo, qué pasa con la medida («3.1 mm en paralelo, 0.09 pF
  entre ellas») y el sitio.
- **Alt + clic** deja esa ventanita fija y abre el problema en la lista. La
  tecla se cambia en el menú **⋯** de la lista de problemas (Alt, Ctrl o
  Mayús).
- **Buscar pieza** o **Buscar solución**, en la ventanita o en la lista, le
  pide a la IA que busque la pieza adecuada para ese sitio en tus bibliotecas
  de KiCad, de extensiones o propias. Si la pieza no está en
  ninguna, la IA la crea desde su datasheet en la biblioteca `KiCad_AI`; las
  oficiales no se tocan.
- Las marcas se dibujan encima del lienzo y no se guardan en el archivo.

## Lista de problemas

En lugar de «diagnósticos recomendados», el asistente muestra la lista de todo
lo que está mal, ordenada por tipo y con un punto del mismo color que su zona.

- Cada problema ocupa una línea con su sitio (por ejemplo «F.Cu · bajo U2»).
- Al hacer clic se abre: qué pasa, con las medidas sobre el cobre real
  (separación, longitud en paralelo, capacidad parásita, porcentaje de
  diafonía, distancia al borde), de dónde sale cada dato y los botones
  **Buscar solución** e **Ignorar**. El lienzo lleva la vista a su zona y se
  acerca si la zona se ve muy pequeña.
- En el esquema, si el problema está en otra hoja, se abre esa hoja. Si la
  placa nombra la instancia (por ejemplo `/ampli_ht_horizontal/S_OUT+`), se
  abre la hoja de esa instancia.
- La lista se revisa sola al abrir la placa, al guardarla y después de cada
  respuesta de la IA que usó herramientas. El botón ↻ la revisa a mano.
- Si algo no se pudo revisar, lo dice. «La revisión automática no encontró
  problemas» solo sale cuando de verdad miró una placa con piezas.
- Hoy revisa en la placa la separación entre pistas en paralelo (capacidad
  parásita y diafonía), la distancia del cobre al borde frente al mínimo de
  JLCPCB, y lo que encuentra la revisión del simulador: desacople lejos del
  integrado, pistas estrechas para su corriente, protección ESD (TVS),
  ferritas y pares desigualados. El rizado de las alimentaciones y los lazos
  de corriente llegan con el simulador del panel de abajo.

## Colocar símbolos

No hay pestaña aparte: se mejoró la ventana de KiCad que ya hacía esto (tecla A).

- **Buscar:** acepta palabras en español («regulador 3.3», «diodo tvs») y las
  pasa al idioma de las bibliotecas. Debajo, botones por tipo de pieza.
- **Lista:** las bibliotecas de KiCad, con lo usado hace poco y lo que ya está
  en el proyecto primero.
- **Símbolo y huella:** cómo se dibuja y qué va en la placa.
- **Ficha:** biblioteca, descripción, huella, patillas, cómo se simula, precio y
  stock. **Preguntar a la IA** deja una pregunta escrita en el chat y **Ver
  datasheet** abre el enlace del símbolo.
- **Compartir modelos:** los modelos que creó la IA esperan aquí a que pulses
  **Subir** o **Descartar**. Antes de decidir se lee qué sale de tu equipo.

En símbolos de alimentación no hay ficha ni tipos: no se compran ni se simulan.

## Bibliotecas

Preferencias › Bibliotecas. A la izquierda, todas las oficiales y los paquetes
de fabricantes, con buscador; a la derecha, qué trae la elegida, sin bajarla.
Desde ahí se guarda en el equipo o se quita. Arriba se elige cuánto duran las
que solo se usaron: 15 días, un mes o siempre. Mientras baja algo sale
«Cargando bibliotecas» con lo que falta. Sin conexión se trabaja con lo que ya
está en el equipo, y la revisión no se queja de lo que no puede comparar.

## Fabricación

El pedido a la fábrica (JLCPCB por ahora) es un archivo más del proyecto,
`<placa>.kicad_fab`, como la placa o el esquema. Se abre desde el visor de la
ventana principal, en su propia ventana, o en Archivo › Salidas de fabricación.
Tiene tres columnas.

- **Pedido:** la fábrica, la placa (capas y huellas) y las opciones: capas,
  grosor, cobre, acabado, máscara, control de impedancia y cuántas placas.
  Cada fila abre un menú con sus valores. Cambiar una opción guarda el pedido
  y reescribe las reglas de DRC de la fábrica para esa placa.
  **Preparar archivos** corre el DRC con esas reglas y deja gerbers,
  taladros, BOM y CPL en `fabricacion/<fábrica>` junto al proyecto. No sube
  nada ni hace pedidos: el pedido se hace en la web de la fábrica.
- **Lista de materiales:** una fila por línea, con sus referencias, valor,
  número de LCSC y cuántas lleva cada placa. **Revisar stock** consulta stock
  y precio (solo se envían los números de LCSC) y pinta el punto de cada
  línea: verde si alcanza, ámbar si falta stock o el dato, rojo si así no se
  puede pedir, gris si no se ha revisado. Arriba sale el costo de las piezas
  para las placas elegidas, con un margen por merma.
- **Pieza de la lista:** pieza, fabricante, stock, precio y tipo de montaje
  (básica, preferida o extendida). **Buscar sustituto** lista piezas
  equivalentes con stock. Los pasivos se cambian con **Usar esta**; un
  semiconductor o un circuito integrado no se cambia sin comparar datasheets,
  así que el botón pasa a **Pedir que la revise** y deja la petición escrita
  en el chat. Cuando la IA propone un cambio, la línea lo dice y aquí se
  **Aprueba** o se **Rechaza**. **Volver a la original** deshace un cambio.

Sin selección, la pestaña abre la primera línea que espera una decisión.

## Instrumentos

Las sondas son círculos con su signo o su canal (+, −, 1, 2) clavados en una
red del esquema o en el cobre de la placa. Sus lecturas salen en el panel de
abajo: osciloscopio, analizador lógico, multímetro y frecuencia.

## Qué trae cada fase

| Fase | Contenido |
|---|---|
| 3 | Compilación de KiCad AI, los dos paneles, el tema, Ver > Paneles, el diseño guardado |
| 4 (listo) | El chat conectado al motor de IA y a los proveedores |
| 5 (listo en parte) | El simulador en el panel de abajo: osciloscopio, multímetro y respuesta en frecuencia. Falta clavar sondas sobre el lienzo |
| 6 (listo) | Zonas y marcas por color, lista de problemas, búsqueda de piezas |
| 7 (listo) | Componentes (hoy en «Colocar símbolos»): buscar en tus bibliotecas, ficha, colocar en el esquema y la cola de subidas |
| 8 (listo) | Fabricación (hoy un archivo aparte): opciones del pedido con sus reglas de DRC, lista de materiales con stock, sustitutos, propuestas de la IA y archivos para la fábrica |
| 9 (listo) | Pestaña Firmware: chip y carpeta del código, herramientas libres y cómo instalarlas, subida revisada en el cobre o el esquema, placa simulada con pines y consola |
| 10 (listo) | Pestaña Módulos: módulos del proyecto con su estado en la placa, encaje de cada pieza, colocar en la placa con posición, giro y cara, y señales sin unir |

## Así se ve hoy (fase 3)

Capturas de KiCad AI compilado desde KiCad 10.0.9 en Linux, con una
configuración nueva y la ventana a 1280 × 720. El chat todavía avisa de que el
motor no está conectado y el simulador de que llega en la fase 5. El panel de
abajo oculta primero las lecturas y luego las sondas cuando falta ancho, para
que el osciloscopio no quede aplastado.

![Editor de placas de KiCad AI](img/captura-fase3-editor-placas.png)

![Editor de esquemas de KiCad AI](img/captura-fase3-editor-esquemas.png)

![Ver > Paneles con las casillas de KiCad AI](img/captura-fase3-menu-paneles.png)

## Así se ve la fase 4: el chat conectado

El botón de arriba del asistente elige el proveedor y, si no trae uno por
defecto, muestra los modelos que ofrece. En la captura, un servidor local con
la misma API que Ollama hace de proveedor de prueba: la IA pidió el resumen de
la placa, el motor lo leyó de KiCad por su API y la respuesta llegó al chat.

![Lista de modelos del proveedor](img/captura-fase4-modelos.png)

![El chat leyendo la placa abierta](img/captura-fase4-chat-placa.png)

## Así se ve la fase 6: problemas en la placa y en el esquema

Capturas de una versión anterior: hoy los avisos cercanos se juntan en un
círculo con número y la zona solo se ilumina en el elegido.

Capturas con el ejemplo `complex_hierarchy` que trae KiCad. A la izquierda,
la lista de problemas con uno abierto; en el lienzo, las zonas amarillas
(señal) y la verde (falta una pieza). Al pasar el ratón o con Alt + clic sale
la recomendación con su botón para buscar la solución.

![Lista de problemas y zonas de color en la placa](img/captura-fase6-lista-y-zonas.png)

![Recomendación fija con Alt + clic](img/captura-fase6-recomendacion-placa.png)

En el esquema, el clic en la lista abrió la hoja `ampli_ht_horizontal`, que
es la instancia que nombra la placa, y acercó la vista. Los cuatro problemas
que pasan por `S_OUT+` quedan en fila sobre el cable.

![Círculos con ! sobre una red del esquema](img/captura-fase6-esquema-marcas.png)

## Así se ve la fase 5: el simulador

Capturas con el ejemplo `rectifier` de KiCad (`demos/simulation`). Simular
exporta la netlist del esquema guardado con `kicad-cli`, la corre en ngspice
y dibuja el resultado sin crear piezas ni bibliotecas nuevas. El análisis sale
del banco `<proyecto>.sim.json` si existe, si no del esquema (`.tran`, `.ac`,
`.op`) y si tampoco, de la fuente más lenta: cinco periodos.

En el osciloscopio, el cursor sigue al ratón y las lecturas de la derecha dan
el valor en ese instante, el mínimo, el máximo, la media, el valor eficaz y la
frecuencia. Hay dos sondas, que se arrastran al esquema: la del punto mide la tensión de un cable y la de la
flecha, la corriente que entra en una pieza (en un chip o un transistor, por la pata elegida), que va en el eje de la derecha. Tocar una sonda la oculta o la muestra.

![Osciloscopio con cursor y corriente en R1](img/captura-fase5-osciloscopio.png)

El barrido de CA usa eje logarítmico de frecuencia y ganancia en dB.

![Respuesta en frecuencia](img/captura-fase5-respuesta-ca.png)

El punto de operación sale como la pantalla de un multímetro; si no caben
todas las tarjetas, la lista completa queda en Lecturas.

![Punto de operación como multímetro](img/captura-fase5-multimetro.png)

Si el esquema tiene cambios sin guardar, el título lo avisa: se simula lo
guardado. Las sondas clavadas en el lienzo y los modos de vista sobre el
esquema llegan después.

Estas capturas son de la fase 5. Los análisis fijos y las dos puntas del multímetro
ya no están en el panel: todo es en vivo, como se cuenta en «La simulación viva».

En una ventana estrecha se ocultan primero los paneles de la izquierda
(Propiedades, Jerarquía) y después el asistente, para dejar al menos 320 px al
lienzo. Vuelven solos al ensancharla.

### La simulación viva

La simulación siempre es en vivo: la señal corre sin parar y la persona pausa, avanza un paso, cambia
la velocidad o el tiempo en pantalla. Bajo la pantalla salen los mandos del circuito: fuentes,
interruptores y botones, que cambian la señal en marcha. Arrastrando la señal, o con la rueda, se ve lo
que ya pasó, también en pausa o detenida; «Volver al presente» o un doble clic regresan. Se simula lo que hay en pantalla, aunque no
esté guardado.

Si el esquema tiene un ESP32 y el proyecto trae su código, el programa se compila para la PC y corre a
la vez que el circuito; su consola sale en una línea bajo los mandos, y entera al pasar el ratón. Sin
código, el chip queda apagado y se dice. Ejemplo: `ejemplos/generador-esp32`.

### El chat por pasos

Cada trabajo de la IA es un paso con icono animado según lo que hace (buscar en internet, buscar
componentes, leer un datasheet, calcular, simular, enrutar, dibujar), lo que está mirando, cuánto tardó
y qué encontró. En el esquema dibuja pieza a pieza a la vista. Ctrl+Z deshace solo lo de la persona, aunque los pasos estén mezclados; los de Trace PCB se le piden a ella.

Para que la hoja no se amontone, la herramienta usa los símbolos pequeños, gira cada pasivo (masa abajo,
alimentación arriba), agranda la hoja si las piezas no respiran y no deja poner más mientras haya muchas sin
marco o cosas encimadas sin arreglar.

Mientras contesta, el botón de enviar es el de **parar** (también Esc): la respuesta se corta en el
momento, no se dibuja nada más y la conversación sigue donde estaba. El **modelo** se elige en la misma
caja donde se escribe: sus modelos a un clic y, en el mismo menú, el proveedor y la cuenta.

Un paso que no sale bien dice de qué clase es: en **rojo**, «Fallo: …», solo si algo falló de verdad; en
**ámbar**, «Devuelto a la IA para que lo corrija», si un control rechazó lo que ella pidió (pasa a «Corregido»
cuando lo consigue); en **gris**, lo que buscó y no está. Ante la duda es rojo.

Lo que se escribe mientras trabaja queda **en cola**, encima de la caja, y sale solo cuando la IA acaba.
**Enviar ahora** (o Intro con la caja vacía) la interrumpe: si está pensando, al momento; si tiene un paso
en marcha, en cuanto lo termina, para no dejar un dibujo a medias. Luego sigue con lo que hacía. Si la
persona para la respuesta, o si falla, lo que esperaba vuelve a la caja.

Lo nuevo solo baja la conversación si ya se veía el final. Quien sube a leer se queda donde está, y
un **botón redondo con una flecha** lo lleva al final; también baja al enviar un mensaje.

El texto se **copia** arrastrando y con Ctrl+C, con el icono de cada mensaje, o entero con el botón
derecho. Lo que falló queda escrito en esta computadora, en `~/.kicad-ai/registro` (los últimos siete
días), para poder buscar la causa; no se envía a ningún sitio.

### Cómo dibuja la IA en el esquema

Al lado del modelo se elige **Hojas** (jerarquía) o **Bloques** (todo en una hoja, con marcos).

- **Hoja principal:** el cuadro «Placa» y lo que toca el exterior. Las borneras y tiras de pines van tal
  cual, unidas a «Placa» con cable recto. El USB lleva su cuadro, porque tiene circuito propio. Dentro de
  «Placa», un cuadro por función.
- **Cerca, pero legible:** cada desacoplo junto a su pin; los que no caben, en una fila encima del chip.
  Letras de 30 mil, y ningún cable ni letra encima de otra.
- **Sentido:** la masa abajo, sin letrero; la señal y la alimentación arriba.
- **Cables:** salen rectos de la patilla y después giran. La alimentación baja en línea recta al pin, y
  los condensadores se enganchan a esa línea.
- **Patillas laterales:** la masa, o la resistencia que va a masa, acostada en la línea de su patilla y una
  por patilla. Una pieza en serie, en la fila de lo que alimenta. Dos patillas del mismo chip se unen con una
  etiqueta local si el cable tendría que rodearlo.
- **Lo hecho a mano manda:** un bloque donde la persona colocó algo no se reordena, salvo que ella lo pida.
- **Las conexiones mandan:** ningún retoque de orden se acepta si cambia una sola unión.

Estas reglas las aplican las herramientas (`kicad_ai/draw/`), no el modelo: `compact` ordena una hoja,
y `sch_hierarchy` monta la principal y ordena las demás.

### Trabajar a la vez

La persona puede editar un bloque mientras la IA dibuja en otro. La IA nunca cambia la hoja que ve la
persona: si pasa a otra, dibuja en ella sin que se vea, y la vista tampoco se mueve bajo quien la está usando. El paso en marcha lo dice: «Ana está trabajando en
«USB»». La IA no toca ese bloque: lo deja para el final, o avisa de que quedó sin ordenar. A los 20
segundos sin tocar el dibujo, se da por libre.

En el panel de jerarquía, la hoja donde está la IA cambia su ícono por la marca animada de Trace PCB.

### Los proyectos, en la ventana principal

De izquierda a derecha: Trace PCB, los proyectos y las herramientas (diseño, simulación y lo demás).

En los proyectos salen las carpetas que la persona ha puesto en la lista, no los archivos del proyecto abierto. De
entrada está la de proyectos de KiCad; las demás se añaden con «Añadir una carpeta», y al abrir un proyecto de otro
sitio se añade la suya. Nada más aparece por su cuenta. La barra de iconos de KiCad no está: todo sigue en los menús.

- Una carpeta con varios proyectos se abre y enseña lo que tiene; la que es de uno solo lleva una «S» en el icono y abre
  ese proyecto. Se recuerda en qué carpeta se estaba. «Quitar de la lista» no toca el disco.

- Al pulsar un proyecto se abre y queda solo ese, con lo suyo; la flecha de arriba vuelve a su carpeta.
- La lista de proyectos es como la vista «Detalles» del Explorador: una línea por proyecto, con icono pequeño y columnas
  (Nombre, Modificado y, si hay ancho, Proyectos y Ubicación). Pulsar una cabecera ordena por ella.
- Un proyecto se ve por carpetas, por ejemplo «Dron» y «Control». Cada una tiene su PCB y sus esquemáticos, y no comparte
  nada con las demás: ni redes, ni referencias, ni revisión. «Nueva carpeta» la crea dentro. El nombre de una carpeta es
  el que la persona quiera y no cambia sus archivos.
- Para KiCad cada placa es un proyecto normal. `<principal>.placas.json`, junto a la principal, dice cuáles van juntas
  con rutas relativas: viaja con la carpeta y con git, y un KiCad corriente abre cada placa igual que siempre.
- Pulsar una hoja o una PCB la abre; si es de otra placa, cambia a ella. La flecha de una hoja con otras dentro las
  contrae, y se recuerda.
- Dos proyectos que ya existen se juntan arrastrando uno sobre otro o con «Juntar». No se mueve ningún archivo, y
  «Dejarla como proyecto aparte» lo deshace.
- Se eligen varios con su casilla, Ctrl, Mayús o Ctrl+A. Borrar manda a la papelera, después de decir qué carpetas
  van y si dentro hay archivos que no son de KiCad. Un repositorio de git nunca se borra entero: solo los
  archivos del proyecto.
- «Traer un bloque de otro proyecto» busca en los demás por título o por pieza: cada marco con título y cada hoja. Lo
  copia en el abierto y lo deja en el cursor. Van sus símbolos, huellas y modelos 3D, con referencias nuevas y
  sin repetir nombres de red internos. Un cable que seguía hacia otro bloque se corta en el marco y lleva el
  nombre de su red. El trazado de la placa no viaja.
- La IA hace lo mismo con `project_add_board`, `project_blocks` y `sch_reuse`: antes de diseñar un bloque corriente mira si ya está hecho.
- Los archivos del proyecto abierto se recuperan en «···».
- El motor que busca se cierra a los 25 segundos sin usarse, para no gastar memoria.

### Simulación real

Es el tercer entorno de trabajo, junto al esquemático y la PCB: una mesa en 3D donde las placas del proyecto funcionan a la
vez, cada una con su programa. No necesita Trace Agent ni ningún otro programa.

- Las placas salen solas, con sus piezas en 3D. La que no tiene PCB aparece apagada en la lista.
- Se hablan por radio (ESP-NOW y nRF24) o por cable. Un paquete se ve salir de una antena y llegar a la otra.
- Un cable se pone pulsando un pin y luego otro. Sale por la boca del conector, cae por su peso y pasa por encima de las
  piezas. Rojo es alimentación, negro es GND.
- «Motor» pone uno con escobillas o brushless. Se dan los datos de su hoja: tensión, velocidad, corriente usual y de
  bloqueo. Se ve girar a su velocidad, con sus rpm y su corriente encima. Se puede cargar o bloquear el eje en marcha.
- «ESC» pone lo que mueve a los brushless: va entre la batería y sus tres cables, para un motor o 4 en 1. Al unir una
  fase se ponen solas las otras dos; cambiar dos de sitio invierte el giro. Obedece pulsos de 1000 a 2000 µs (también
  OneShot125) y, como uno real, no arranca hasta ver el acelerador abajo. DShot no se simula y se avisa. Un brushless
  puesto directo a la alimentación no gira, y también se avisa.
- «Módulo o carcasa» trae un STEP, STL, WRL o GLB, por ejemplo una batería o la caja. La carcasa entra transparente
  y no estorba para pulsar lo que lleva dentro.
- Los pulsadores se pisan en la propia placa y los LED brillan según su corriente.
- Cambiar un cable o un motor en marcha vuelve a probar solo. Todo se guarda en `<principal>.real.json`, sin botón.
- Ratón: arrastrar una pieza la mueve; arrastrar la mesa gira la vista; la rueda acerca. R gira 90°, Supr quita, F
  encuadra y Espacio prueba o pausa.

### El chat de la ventana principal

Los lanzadores van en tarjetas por tipo de trabajo, que se pliegan al pulsar el título y se quedan como
la persona las dejó.

La ventana tiene tres columnas: Trace PCB, los proyectos y los lanzadores. Cada una se arrastra por la rayita de arriba
y salta en cuanto pasa la mitad de su vecina; el separador cambia el ancho. Con el clic derecho en la rayita también se
mueven o vuelven a su sitio de fábrica. Todo queda en `kicad_ai_columnas.txt`, junto a los ajustes de KiCad
(`ai_columns.cpp`). En una ventana más pequeña se encogen sin olvidar lo elegido.

De fábrica el chat va a la izquierda del todo. La persona escribe qué quiere
construir y no toca «Nuevo proyecto»: Trace PCB elige el nombre, crea el proyecto con su esquema y
su placa, lo abre, abre el editor de esquemas y le pasa el encargo entero al chat de allí, que es
quien tiene manos para dibujar.

- Los proyectos nuevos van en `Documentos\KiCad AI`. La bienvenida lo dice y deja cambiarlo; después se cambia en el
  menú «⋯» de la lista. Si se elige, por ejemplo, Descargas, se crea `Descargas\KiCad AI`.
- Nunca se escribe sobre un proyecto que ya existe.
- Al cambiar de proyecto con algo sin guardar pregunta KiCad, como siempre. Si la persona cancela,
  la IA lo sabe y no insiste.
- El chat ocupa lo que sobra al lado de los lanzadores; si se mueve el separador, manda ese ancho.
- Se oculta y se recupera en Ver > Paneles > Trace PCB.
- El motor no se arranca hasta el primer mensaje, para no gastar memoria al abrir KiCad.

## Así se veía la fase 7: Componentes

Esta pestaña ya no existe: lo que hacía está en «Colocar símbolos».

La búsqueda «regulador 3.3» sobre las 22.942 piezas de las bibliotecas de
KiCad 10.0.9, con la ficha del AZ1084-3.3. En la cola hay dos modelos de
prueba: uno espera permiso y el otro ya se guardó en el equipo porque no hay
cuenta de GitHub conectada. La base comunitaria todavía no publicó su índice,
y la ficha lo dice sin tratarlo como error.

![Pestaña Componentes](img/captura-fase7-componentes.png)

## Así se veía la fase 8: Fabricación

Hoy es un archivo aparte, `<placa>.kicad_fab`, con las mismas columnas.

Una placa de prueba con cuatro líneas y un catálogo local, porque esta prueba
no consulta JLCPCB en internet. Ya se revisó el stock y se prepararon los
archivos: el DRC con las reglas de la fábrica encontró 26 problemas en esa
placa de prueba. La línea Q1 está abierta con la propuesta de la IA de cambiar
el AO3400A por el AO3400ALT, con su comparación de datasheets, esperando
Aprobar o Rechazar.

![Pestaña Fabricación](img/captura-fase8-fabricacion.png)

## Así se ve la fase 9: Firmware

La placa One-Air-Max de los ejemplos de KiCad, con un módulo ESP32-C6. La
pestaña leyó el chip del símbolo y revisó en el cobre por dónde se sube el
código: por el USB-Serial/JTAG del chip, porque D+ y D- llegan al USB-C a
través de sus resistencias; UART0 y JTAG no están cableados. Con «Crear
proyecto de parpadeo» quedó un proyecto ESP-IDF que parpadea GPIO10, la red
/LED, y «Compilar y subir» lo corrió 5 s: GPIO10 cambió 13 veces y la consola
muestra cada cambio.

En esta computadora no hay ESP-IDF ni QEMU, así que corrió el simulador
propio (el código compilado para la PC con los pines modelados). Con ESP-IDF
y QEMU instalados, «Cómo se simula» ofrece el código máquina real, y con QEMU
con pines aparece «Encender en tiempo real» para abrir desde el navegador la
página que sirva el firmware. El panel solo muestra los pasos para instalar
lo que falta; no instala nada.

La captura es de la primera versión, con todo a la vista. Ahora son dos
tarjetas: «Programa» (chip, botones y qué falta) y, a la derecha, una vista a
la vez: Consola, Pines, Cableado o Ajustes.

![Pestaña Firmware](img/captura-fase9-firmware.png)

## Así se ve la fase 10: Módulos

Un proyecto de prueba, «dron», con el ESC 4 en 1 de ejemplo ya añadido al
esquema como hoja propia y pasado a la PCB. La pestaña lista los módulos del
proyecto con su estado («Falta pasarlo a la PCB», «Falta colocarlo»,
«Colocado; falta guardar la placa», «Encaja» o «Se movió algo»). En el centro
está cada pieza del módulo con su huella y lo que se revisó: el agujero que se
agranda para el tornillo con las tolerancias de JLCPCB, el conector que va por
cable o el dato del datasheet que falta para comprobar el encaje.

A la derecha se elige dónde va el centro del módulo, el giro y la cara, y
«Colocar en la placa» lo hace en el KiCad abierto: mueve las piezas para que
cada pad quede debajo de su pin, dibuja el contorno y lo agrupa todo. Se
deshace con Ctrl+Z dos veces (primero el grupo, luego la colocación). Al
guardar la placa y pulsar «Volver a revisar», la pestaña lee el archivo y
comprueba pad por pad; en la captura, el módulo «Encaja». Debajo están las
señales del módulo: cuáles van a tierra, cuáles están unidas a una red de la
hoja padre y cuáles faltan por unir. «Pedir a la IA» deja escrita en el chat
la pregunta sobre lo primero que falta.

En el editor de esquemas la pestaña muestra lo mismo, sin la parte de
colocar.

![Pestaña Módulos](img/captura-fase10-modulos.png)
