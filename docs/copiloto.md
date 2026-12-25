# Copiloto en vivo

La IA trabaja sobre la PCB abierta en KiCad mientras la ves. No hay modos: la
misma conversación sirve para revisar, acompañarte mientras diseñas, diseñar
una placa entera, simular o medir. Lo único fijo es cómo se aprueba un cambio.

## Cómo funciona

1. **Contexto compartido.** La sesión (`kicad_ai/live/session.py`) mira la placa
   cada segundo. KiCad 10 no avisa de cambios, así que compara fotos y guarda
   qué cambió, quién lo hizo (tú o la IA) y qué tienes seleccionado. Cada
   mensaje del chat lleva una línea con tu selección y tus últimos cambios, y la
   IA puede leer el detalle con `live_context`.
2. **Recomendaciones sobre la placa real.** Cuando preguntas «¿voy bien?», la IA
   (o el simulador, o una regla) marca el punto exacto: un círculo con el motivo
   y el valor en la capa de comentarios (`Cmts.User`), agrupado bajo
   `kicad-ai:marcas`. Las importantes también salen como marcador DRC nativo de
   KiCad, en rojo. La ventana `/live` dibuja lo mismo y explica cada una con sus
   datos (corriente, distancia, límite y de dónde sale cada número).
3. **Tú apruebas, la IA coloca.** La IA no tiene ninguna herramienta para
   aprobar. Apruebas en la ventana, cambio por cambio o con un plan:
   - *Cambio por cambio*: «Aprobar y aplicar» o «Solo aprobar» (y luego le dices
     «ponlo» en el chat).
   - *Plan aprobado*: para encargos grandes la IA propone un plan con sus pasos,
     las operaciones que cubre y los componentes que toca. Lo que quede fuera
     del plan vuelve a preguntarte.
4. **Cada uno deshace lo suyo.** Cada cambio de la IA es un commit de KiCad con su
   nombre («Trace: IA: Condensador de entrada junto a U1»). Se deshace
   pidiéndoselo a la IA o con «Deshacer» en la ventana; Ctrl+Z en KiCad solo
   deshace lo que hiciste tú. Si tocaste después lo mismo que movió
   la IA, «Deshacer» te avisa antes de pisar tu cambio.
5. **Si la placa cambió.** Cada recomendación guarda cómo estaban las piezas
   que toca. Si las moviste, pasa a «La placa cambió» y no se aplica hasta que
   la vuelvas a aprobar.

## Piezas nuevas sin crear bibliotecas

En KiCad 10 la API no edita el esquemático ni coloca huellas desde biblioteca.
Cuando la recomendación pide una pieza que aún no está en la placa:

1. La ventana dice qué símbolo existente añadir (por ejemplo `Device:C` de
   10 µF), en qué hoja y a qué redes.
2. Lo añades, guardas y pulsas F8 (Actualizar PCB desde el esquemático).
3. La sesión ve llegar la huella y la coloca en el punto marcado, en un solo
   paso.

Nunca se crean componentes ni bibliotecas nuevas.

## Qué permite la API de KiCad 10 y qué espera a KiCad 11

| Qué | KiCad 10.0.9 | KiCad 11 |
|---|---|---|
| Leer la PCB (huellas, pads, pistas, vías, zonas, redes, capas, stackup) | Sí | Sí |
| Mover huellas, crear y cambiar pistas, vías, zonas, gráficos y texto | Sí, en commits con deshacer | Sí |
| Saber qué tienes seleccionado y seleccionar por ti | Sí | Sí |
| Avisos cuando cambias algo | No: se sondea cada segundo | Sin anuncio de eventos |
| Marcadores DRC propios | Sí (`InjectDrcError`, un paso de deshacer cada uno) | Sí |
| Colocar una huella desde la biblioteca | No | Sí (`PlaceFootprintFromLibrary`) |
| Editar el esquemático (símbolos, cables, hojas) | No (solo lista documentos) | Sí, ya soportado en kicad-python 0.9.3 |
| Actualizar la PCB desde el esquemático | Solo tú, con F8 | Por la API |
| Exportar DSN e importar SES para Freerouting | Solo desde el menú | Por la API |
| DRC, ERC, Gerbers, taladros, posiciones, IPC-2581, ODB++ | Con `kicad-cli` | Igual |

Si el editor está ocupado (una herramienta activa o un diálogo abierto), KiCad
contesta «ocupado»: la sesión espera más entre consultas y no insiste.

## Encargos grandes («un dron que quepa en 10 × 10 cm»)

Con KiCad 10 hoy:

- **Se puede:** proponer arquitectura y piezas (de bibliotecas existentes y con
  módulos acoplados donde convenga), dar la lista de símbolos para el
  esquemático, y una vez en la PCB colocar todo, trazar pistas, vías y zonas,
  revisar con DRC y marcar cada problema en la placa.
- **Queda en tus manos:** poner los símbolos en el esquemático y pulsar F8. El ruteo
  guiado propone una copia que tú revisas (ver `docs/colocacion_y_ruteo.md`).
- **Con KiCad 11:** la IA podrá dibujar el esquemático jerárquico y colocar
  huellas desde la biblioteca sin pasos tuyos.

## Cómo probarlo sin KiCad

```
python main.py --demo-copiloto
```

Abre la ventana con una placa de ejemplo: un condensador que falta junto al
regulador y una pista de 3V3 estrecha. Pulsa «Aprobar y aplicar» y luego
«Deshacer».

## Con KiCad

1. KiCad 10.0.9, editor de PCB abierto y servidor de API activado en
   Preferencias > Plugins.
2. Abre el chat y pulsa «Copiloto en vivo».

## Archivos

- `kicad_ai/live/model.py`: recomendaciones, planes, cambios y su formato JSON.
- `kicad_ai/live/session.py`: sondeo, historial, aprobación, aplicar y deshacer.
- `kicad_ai/live/planner.py`: convierte una recomendación aprobada en pasos.
- `kicad_ai/live/overlay.py`: las marcas que se dibujan en la placa.
- `kicad_ai/live/kipy_board.py`: el único archivo que habla con KiCad.
- `kicad_ai/live/fake.py`: placa en memoria para pruebas y demostración.
- `kicad_ai/live/tools.py`, `kicad_ai/live/http.py`: herramientas del chat y
  rutas de la ventana.
- `ui/live.html`: la ventana. Sus textos están en una tabla por idioma; hoy
  solo español, y toma el idioma del sistema cuando haya otro.

## Formato para el simulador

El simulador (u otra herramienta local) envía recomendaciones por
`POST /api/live/recommend` con el mismo formato que la herramienta
`live_recommend`, y mediciones para pintar en la placa por
`POST /api/live/marks` (`[{x_mm, y_mm, text, severity}]`). El resultado de la
prueba de ESD se convierte con `from_esd_result`.

## Lo que aún no está probado con KiCad abierto

Las pruebas (`tests/test_live.py`) usan la placa en memoria. Falta probar con
KiCad 10.0.9: `kipy_board.py` entero (fotos, commits, deshacer, marcas,
marcadores DRC y selección) y la ventana en un navegador real.
