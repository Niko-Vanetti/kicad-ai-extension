# Fichas de chips: con cuánta tensión trabaja y cuánta aguanta cada uno

Cada ficha está en `kicad_ai/fichas/datos/<chip>.json`. Con ellas el simulador quema un ESP32 al
que le llegan 12 V, Problemas avisa sin simular y la IA sabe cómo alimentar cada pieza. Nadie tiene
que volver a leer una hoja de datos que otro ya leyó.

## Cómo llegan a tu equipo

KiCad AI trae las fichas que había al compilarlo. Una vez al día mira en este repositorio si hay
nuevas o corregidas y baja solo esas. No envía nada: ni tu proyecto ni tu nombre. Con
`KICAD_AI_NO_UPDATES=1` no se conecta.

## Cómo se hace una

Pídeselo a la IA («haz la ficha del ESP32-C6») o pulsa el aviso «No sé cuánta tensión aguantan
algunos chips» en Problemas. La IA baja el PDF del fabricante, copia la cita de cada número y la
guarda. Desde ese momento funciona en tu equipo, marcada como sin validar.

Si elegiste «Subir siempre» en Componentes, se envía sola, sin cuenta de GitHub. Si no, la IA te da un enlace de GitHub con el archivo ya escrito. Lo revisas y pulsas
**Propose new file**. Se publica con tu cuenta y no hace falta ningún token.

## Qué impide que entre un dato falso

| Filtro | Qué rechaza |
|---|---|
| Formato | Campos de más, tensiones fuera de orden, nombres que coincidirían con otras piezas |
| Origen | Un PDF que no viene de la página del fabricante, o que cambió desde que se leyó |
| Cita | Una frase que no está en esa página del PDF |
| Número | Un valor que no aparece en su propia cita |
| Repetidas | Una pieza que ya tiene ficha con otro nombre |
| Segunda lectura | Otra IA lee las mismas páginas sin saber qué dice la ficha y tiene que sacar lo mismo |
| Persona | Nada se fusiona solo: el dueño del repositorio aprueba cada propuesta |

Los pasos automáticos están en `tools/revisar_fichas.py` y corren en cada propuesta
(`.github/workflows/fichas.yml`), siempre con el código de `main`. Si una ficha publicada resulta
estar mal, basta con borrarla: desaparece de todos los equipos al día siguiente.

La segunda lectura necesita una clave de IA en los secretos del repositorio
(**Settings > Secrets and variables > Actions**): `ANTHROPIC_API_KEY`, o `GEMINI_API_KEY` junto con
la variable `MODELO_REVISOR`. Sin clave, la revisión falla y la propuesta queda pendiente. También se
puede pasar desde un equipo que tenga una de esas claves en el entorno:

    python tools/revisar_fichas.py --ia anthropic kicad_ai/fichas/datos/esp32-c6.json

## Lo que una ficha no dice

- El límite es el máximo absoluto del chip. En una placa de desarrollo, el pin de 5 V va antes de su
  regulador y admite lo que admita ese regulador; el de 3,3 V va directo al chip.
- Solo cubre las alimentaciones. La tensión en los pines de señal todavía no se vigila.
