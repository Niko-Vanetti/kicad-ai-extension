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
| Izquierda, borde de la ventana | **Asistente de diseño**: solo la IA (chat, lista de problemas, modelo elegido). |
| Izquierda, junto al asistente | **Propiedades** de KiCad, siempre visible. Si falta espacio, se encogen los dos paneles, nunca se oculta uno. |
| Centro | El lienzo de KiCad con tu esquema o tu placa. |
| Abajo | **Herramientas**: Simulación, Componentes, Fabricación, Firmware y Módulos. Todo lo que no es la IA va aquí. |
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

- **Editor de placas:** la zona se ilumina con un halo del color de su tipo y
  un borde fino con contorno oscuro, para que se vea sobre cualquier capa de
  cobre.
- **Editor de esquemas:** en vez de iluminar una zona, la red lleva una marca
  como las sondas, un círculo de color con un **!**.
- **Pasar el ratón** sobre la zona o la marca, o **Alt + clic** (la tecla se
  cambia en Preferencias > Teclas rápidas), muestra la recomendación, por
  ejemplo «Diodo TVS» con el motivo medido.
- **Clic** sobre la zona o la marca le pide a la IA que busque la pieza
  adecuada para ese sitio en tus bibliotecas de KiCad, de extensiones o
  propias. La IA no crea bibliotecas ni componentes nuevos por su cuenta.
- Las marcas se dibujan en una capa temporal («IA · zonas»), que no se guarda
  en el archivo y se puede ocultar en Apariencia.

## Lista de problemas

En lugar de «diagnósticos recomendados», el asistente muestra la lista de todo
lo que está mal, ordenada por tipo y con un punto del mismo color que su zona.

- Cada problema ocupa una línea con su sitio (por ejemplo «F.Cu · bajo U2»).
- Al hacer clic se abre: qué pasa, con las medidas sobre el cobre real
  (separación, longitud en paralelo, capacidad parásita, porcentaje de
  diafonía, distancia al borde), de dónde sale cada dato y los botones
  **Buscar solución** e **Ignorar**. El lienzo lleva la vista a su zona.
- En la placa revisa, entre otras cosas, la separación entre pistas y su
  capacidad parásita, la distancia al borde y a otras piezas, el rizado de las
  alimentaciones y los lazos de corriente.

## Instrumentos

Las sondas son círculos con su signo o su canal (+, −, 1, 2) clavados en una
red del esquema o en el cobre de la placa. Sus lecturas salen en el panel de
abajo: osciloscopio, analizador lógico, multímetro y frecuencia.

## Qué trae cada fase

| Fase | Contenido |
|---|---|
| 3 | Compilación de KiCad AI, los dos paneles, el tema, Ver > Paneles, el diseño guardado |
| 4 (listo) | El chat conectado al motor de IA y a los proveedores |
| 5 | El simulador en el panel de abajo, con sondas sobre el lienzo |
| 6 | Copiloto: zonas y marcas por color, lista de problemas, búsqueda de piezas |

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
