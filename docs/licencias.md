# Licencias

| Qué | Licencia | Dónde |
|---|---|---|
| Código de la extensión | GPL-3.0-or-later | `LICENSE` de este repositorio |
| Modelos de la base comunitaria | CC-BY-NC-SA-4.0 con permiso adicional para diseños | `LICENSE` y `LICENCIA.md` de kicad-ai-components |
| fastroute 0.2.0, que se descarga al rutear por primera vez | GPL-3.0 | [parisxmas/fastroute](https://github.com/parisxmas/fastroute) |
| pypdfium2 5.16.0, que se descarga al mirar por primera vez una página de un datasheet | BSD-3-Clause y Apache-2.0 | [pypdfium2-team/pypdfium2](https://github.com/pypdfium2-team/pypdfium2) |
| Tiempos y curvas de la animación de Trace PCB, tomados de TraceGlyph | MIT | [Eddym06/TraceAgent](https://github.com/Eddym06/TraceAgent) |
| Herramientas de la base (`tools/`) | GPL-3.0-or-later | `tools/LICENSE` de kicad-ai-components |

## Por qué estas

La meta es que el software se pueda mejorar y modificar, que las mejoras se
queden abiertas y que los modelos de la comunidad sigan disponibles para
todos.

- **GPL-3.0-or-later** para el código: cualquiera puede estudiarlo, cambiarlo
  y redistribuirlo, pero toda versión modificada que se distribuya tiene que
  publicarse con la misma licencia y su código fuente. Nadie puede cerrar una
  copia. Es la licencia de KiCad.
- **CC-BY-NC-SA-4.0** para los datos: nadie puede vender la base ni sus
  modelos, y cualquier copia o versión modificada que se publique conserva la
  misma licencia y cita su origen. Cubre también el derecho sobre bases de
  datos. El permiso adicional deja usar los modelos en tus propios diseños sin
  obligarte a nada, también para fabricar y vender tus placas.

La prohibición de venta vale solo para la base. El código deriva de KiCad y la
GPL no permite añadirle esa restricción.

## Alternativas que se descartaron

| Licencia | Por qué no |
|---|---|
| AGPL-3.0 | Añade la obligación de publicar el código cuando el programa se ofrece como servicio en red. La extensión corre en el equipo del usuario y la base es un repositorio estático, así que no aporta nada y asusta a algunos contribuidores. Si algún día hay un servicio web propio, conviene revisarlo. |
| CC-BY-SA-4.0 | Fue la primera licencia de la base. Deja vender los modelos, que es lo que se quiere evitar. |
| ODbL | Está pensada para bases de datos, pero separa base y contenido con reglas difíciles de explicar. |
| Apache-2.0, MIT, CC-BY-4.0, CC0 | Permiten copias cerradas, que es justo lo que se quiere evitar. |

## Lo que ninguna licencia puede hacer

**Una licencia no puede obligar a nadie a enviar sus mejoras o sus modelos a
este repositorio.** La GPL y CC-BY-NC-SA solo obligan a mantener abiertas las
versiones que alguien distribuya o publique. Una persona puede modificar la
extensión para uso propio sin publicar nada, y eso es legal.

Por eso compartir los modelos es el **comportamiento por defecto** de la
extensión y no una cláusula de la licencia:

- Las piezas de fabricante (con número de parte y datasheet público) se
  comparten con la base comunitaria por defecto. La primera vez, la ventana
  Componentes explica qué se envía y qué no, y la persona puede elegir que se
  le pregunte cada vez.
- Las piezas propias (un semiconductor inventado, un diseño interno) nunca
  salen del equipo.
- No hay subidas ocultas: cada envío aparece en «Colocar símbolos», botón «Compartir modelos».

Una condición de uso dentro de la licencia ("solo puedes usar el programa si
compartes") haría que la extensión dejara de ser software libre y chocaría
con la GPL, que no permite añadir restricciones.

## Consecuencia para TraceAgent

Si TraceAgent integra código de esta extensión y se distribuye, tendrá que
publicarse también con GPL-3.0-or-later. Usarla como programa aparte, sin
copiar su código, no obliga a nada.

## Contribuciones

Quien contribuye código lo publica con GPL-3.0-or-later; quien contribuye un
modelo, con CC-BY-NC-SA-4.0. No hace falta firmar nada aparte.

## Modelos y datasheets de fabricantes

Muchos fabricantes prohíben redistribuir sus modelos SPICE (los términos de
Wolfspeed, por ejemplo, dicen que el modelo "may not be distributed outside
your organization"). Por eso la base guarda solo parámetros sacados de los
valores publicados en el datasheet y nunca un archivo de modelo del
fabricante ni el PDF.

## Fuentes

- Licencia de las bibliotecas de KiCad: https://www.kicad.org/libraries/license/
- Creative Commons sobre datos y bases de datos: https://wiki.creativecommons.org/wiki/Data
- GPL-3.0: https://www.gnu.org/licenses/gpl-3.0.html
- CC-BY-NC-SA-4.0: https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode
