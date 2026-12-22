# Pruebas de interfaz de KiCad AI

Guía para quien prueba la interfaz sin conocer el proyecto. KiCad AI es una
versión de KiCad 10.0.9 con dos paneles propios: el **asistente** (izquierda:
problemas y chat) y **Herramientas** (abajo: Simulación, Componentes,
Fabricación, Firmware y Módulos). Se prueba en Windows 11.

## Preparación

- **Programa:** `%LOCALAPPDATA%\Programs\KiCad AI\bin\kicad.exe`. El KiCad
  oficial está en `%LOCALAPPDATA%\Programs\KiCad\10.0`: no es el que se prueba.
- **Versión correcta:** la caja del chat no tiene botón de adjuntar (el clip).
  Si lo tiene, es la versión anterior: para y avisa a Niko, porque estos
  arreglos aún no están instalados.
- **Proyectos:** `Documentos\KiCad AI - pruebas\dron\Dron.kicad_pro` y
  `Documentos\KiCad AI - pruebas\ejemplos de simulacion`.

## Reglas

- Usa solo esas copias. No abras ni guardes los proyectos originales.
- No arregles nada ni cambies código: solo observa e informa.
- No pidas fabricación, no pagues y no escribas claves de API. Las pruebas de
  chat con una IA real las hace Niko con su cuenta.
- Si KiCad pregunta si guardar, elige no guardar, salvo en la prueba 2.4.
- Abre siempre desde `kicad.exe` (administrador de proyectos) y no el editor
  suelto: algunos fallos solo se vieron así.

## 1. Ventana y paneles

| N.º | Qué hacer | Qué debe pasar |
|---|---|---|
| 1.1 | Abre el Dron, primero el esquema y luego la placa. Maximiza y espera 60 s. | Las barras de iconos izquierda y derecha terminan donde empieza Herramientas. No tapan «SONDAS», «Simular» ni el osciloscopio. |
| 1.2 | Lo mismo en orden inverso: la placa y luego el esquema. | Igual. |
| 1.3 | En la placa: Herramientas > Complementos externos > Refrescar complementos. Espera 20 s. | Las barras siguen en su sitio. |
| 1.4 | Preferencias: cambia el tamaño de los iconos, acepta y vuelve a dejarlo como estaba. | Igual tras cada cambio. |
| 1.5 | Minimiza y restaura; maximiza y restaura; reduce la ventana a media pantalla. | Nada encimado. La placa siempre se ve: a media pantalla se ocultan Propiedades y, si hace falta, el asistente, y vuelven solos al ensanchar. Los iconos que no caben quedan en la flecha al final de la barra. |
| 1.6 | Ver > Paneles: oculta y muestra el asistente y Herramientas. Cierra y reabre el editor. | Se ocultan y aparecen; al reabrir se recuerda cómo estaban. |
| 1.7 | Si hay dos monitores con distinta escala, pasa la ventana de uno a otro. | Textos nítidos y nada encimado. |

El solape de 1.1 lo vio Niko, pero no se pudo reproducir en otras pruebas. Si
aparece, anota qué abriste, en qué orden y cuánto tardó.

## 2. Revisión de la placa

| N.º | Qué hacer | Qué debe pasar |
|---|---|---|
| 2.1 | Abre la placa del Dron y espera hasta 90 s. | Pasa de «Revisando la placa…» a la lista. Referencia: 66 amarillos y 47 verdes. |
| 2.2 | Repite 5 veces cerrando y abriendo el editor, a veces con el esquema ya abierto. | **Nunca** sale el ✓ de «no encontró problemas». El número es el mismo cada vez. |
| 2.3 | Mira la lista del esquema con el mismo proyecto. | Mismos totales que en la placa. |
| 2.4 | En la copia, mueve una pieza y guarda. Luego deshaz y guarda otra vez. | La lista se revisa sola tras cada guardado. |
| 2.5 | Crea un proyecto nuevo con la placa vacía. | Dice que no hay huellas que revisar. No sale el ✓. |
| 2.6 | Ignora un aviso. Luego menú ⋯ > Volver a mostrar los ignorados. | Desaparece de la lista y del lienzo, y después vuelve. |

## 3. Avisos sobre el lienzo

| N.º | Qué hacer | Qué debe pasar |
|---|---|---|
| 3.1 | Esquema del Dron: busca sitios con varios avisos. | Un solo círculo con «!» y su número abajo a la derecha, no una fila de círculos. |
| 3.2 | Compara el color del grupo con sus avisos. | Es el del más importante: rojo, amarillo, verde, azul, en ese orden. |
| 3.3 | Acerca y aleja el zoom. | Al acercar, los grupos se separan; al alejar, se juntan. El tamaño en pantalla no cambia y el número se lee. |
| 3.4 | Deja el ratón quieto sobre un grupo. | Sale una ventanita con «‹ 1 de N ›». N es el número del círculo. |
| 3.5 | Pulsa ‹ y › varias veces, hasta dar la vuelta. | Cambia el aviso sin que la ventanita salte de sitio ni se cierre. |
| 3.6 | Alt + clic sobre un círculo. | La ventanita queda fija y ese aviso se abre en la lista. KiCad no selecciona nada debajo. |
| 3.7 | Placa del Dron completa a la vista. | Se ven círculos con número y se distingue la placa. No hay zonas amarillas amontonadas. |
| 3.8 | En la placa, pulsa un aviso de la lista. | La vista va al sitio y se ilumina solo su zona. |
| 3.9 | Haz clic normal, arrastra y usa la rueda sobre las marcas. | KiCad responde como siempre. |
| 3.10 | En el esquema, pulsa un aviso de otra hoja. | Se abre esa hoja y se centra. |

## 4. Chat (sin IA elegida)

| N.º | Qué hacer | Qué debe pasar |
|---|---|---|
| 4.1 | Estrecha el asistente al mínimo. | El título se acorta o desaparece; no se monta sobre «Elegir IA». |
| 4.2 | Escribe un texto de 1, 5 y 15 líneas. | La caja crece hasta 8 líneas y luego se desplaza. Ninguna línea sale cortada por la mitad. |
| 4.3 | Mira las esquinas de los botones de la caja. | Sin cuadros negros. No hay botón de adjuntar. |
| 4.4 | Escribe algo y pulsa enviar. | Se abre el menú para elegir IA. El texto sigue en la caja **una sola vez** y no aparece como mensaje enviado. |
| 4.5 | Cierra ese menú con Esc y vuelve a enviar. | Lo mismo, sin mensajes repetidos. |
| 4.6 | Pulsa cada ejemplo («Revisa la placa completa…»). | El texto pasa a la caja completo. |
| 4.7 | Pulsa «Buscar solución» en un aviso. | La petición queda en la caja y se abre el menú de IA. |

## 5. Herramientas

| N.º | Qué hacer | Qué debe pasar |
|---|---|---|
| 5.1 | Abre `sallen_key` de los ejemplos y pulsa Simular desde el esquema. | Curvas en el osciloscopio y sondas con el mismo color sobre las redes. |
| 5.2 | Con un resultado a la vista, pulsa reproducir, pausa, paso y reinicio. Oculta una sonda. | Una línea recorre la curva, se detiene, avanza y vuelve al principio; cada sonda da su valor en ese punto. La curva y su marca se ocultan juntas. |
| 5.2b | Ensancha la ventana y cambia Voltaje por Corriente. Vuelve a Voltaje. | Vuelve a simular y salen las corrientes de las piezas; después, otra vez los voltajes. |
| 5.3 | Componentes: busca `resistor`. | Salen resultados y se puede ver el detalle. |
| 5.4 | Fabricación, Firmware y Módulos con el Dron. | Cargan sin error ni texto cortado. No generes pedidos. |
| 5.5 | Reduce la altura del panel al mínimo en cada pestaña. | Nada encimado; lo que no cabe se desplaza. |

## 6. Aspecto general

- Todo en español, sin tildes rotas ni textos cortados.
- Repite 1.1, 3.1 y 4.3 con el tema claro de Windows y vuelve al original.
- Repite 1.1 y 3.4 con la escala de pantalla al 100 % y al 150 %, si se puede,
  y vuelve a dejarla como estaba.

## Cómo informar

Una fila por prueba: **número, pasa / falla / no probado, qué viste**. Para
cada fallo añade una captura de la ventana entera, los pasos exactos, la escala
de pantalla, y si se repite al reabrir. Marca «no probado» con el motivo: no des
por buena una prueba que no hiciste. Al final, lista los fallos del más grave al
menos grave.
