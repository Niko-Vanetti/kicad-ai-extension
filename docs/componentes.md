# Componentes simulados desde datasheets

La IA lee el datasheet de una pieza, saca sus valores y crea un modelo de
simulación que cuadra con él en ngspice. El modelo se engancha al símbolo que
ya tienes en KiCad: la extensión no crea símbolos, footprints ni bibliotecas
nuevas.

## Flujo

```
datasheet (PDF)
   │  datasheet_read: texto de las páginas (pypdf); las curvas, con datasheet_page_image
   ▼
valores con su página          ← component_family_schema dice qué pedir
   │  component_build
   ▼
modelo general de la familia + ajuste
   │  ngspice repite las medidas del datasheet (Rds(on), gfs, Ciss, hFE, GBW...)
   ▼
registro JSON en ~/.kicad-ai/components     → component_sim_fields: campos Sim.* del símbolo
   │  component_share_request (solo lo pone en cola)
   ▼
ventana Componentes: el usuario ve qué se envía y pulsa Subir
   ▼
PR a la base comunitaria (o archivo exportado si no hay token)
```

Antes de leer un datasheet la IA busca la pieza (`component_search`) en la
biblioteca local y en la base comunitaria. Si no está pero hay una
equivalente, `component_derive` copia su modelo y cambia solo los valores que
difieren, cada uno con su página.

## Familias

| Familia | Modelo | En KiCad 10 |
|---|---|---|
| Diodo, Schottky, Zener, LED | `D` | `Sim.Device=D`, parámetros en `Sim.Params` |
| MOSFET N y P de potencia | `VDMOS` de ngspice | `Sim.Device=NMOS/PMOS`, `Sim.Type=VDMOS` |
| BJT NPN y PNP | Gummel-Poon | `Sim.Device=NPN/PNP`, `Sim.Type=GUMMELPOON` |
| Amplificador operacional | subcircuito de un polo con slew y salida a raíles | `Sim.Device=SUBCKT`, `Sim.Library=kicad-ai-models.lib` |
| Regulador LDO | subcircuito con dropout y corriente de reposo | `Sim.Device=SUBCKT`, `Sim.Library=kicad-ai-models.lib` |

Los valores que pide cada familia están en `community/familias/README.md`.
Cuando un parámetro no sale del datasheet, el registro lo dice en
`model.estimates` (por ejemplo "cgdmax = 5 × Crss").

## Cómo se vincula con KiCad

- Primitivas (diodo, MOSFET, BJT): todo va en los campos del símbolo
  (`Sim.Device`, `Sim.Type`, `Sim.Pins`, `Sim.Params`). No hace falta ningún
  archivo.
- Subcircuitos (opamp, LDO): el texto del modelo se escribe en
  `kicad-ai-models.lib` dentro de la carpeta del proyecto y el símbolo apunta a
  él con `Sim.Library` y `Sim.Name`. Es un archivo de modelos SPICE del
  proyecto, no una biblioteca de símbolos.
- `Sim.Pins` sale de `kicad.pin_map`, que relaciona cada número de pin del
  símbolo con el pin del modelo.

El simulador de la extensión puede usar estos modelos igual: `SpiceRunner` en
`kicad_ai/components/runner.py` es el punto de enganche para su ngspice.

## Compartir con la base comunitaria

- Las piezas de fabricante (número de parte y datasheet público) se comparten
  por defecto con [kicad-ai-components](https://github.com/Niko-Vanetti/kicad-ai-components).
  La primera vez, la ventana Componentes muestra un aviso con qué se envía y
  qué no; hasta que la persona lo lee no sale nada. Puede elegir "compartir
  siempre" o "preguntarme cada vez", y cambiarlo cuando quiera.
- Las piezas propias (`propio: true` en `component_build`) nunca salen del
  equipo.
- La IA no puede aprobar una subida ni cambiar esa preferencia: solo la
  ventana, con el token de la sesión.
- No se deja subir un registro que no cuadró en ngspice, que tenga rutas,
  correos o algo parecido a una clave, o que no diga la página de cada valor.
- Con `KICAD_AI_COMMUNITY_REPO` y un token de GitHub del usuario
  (`KICAD_AI_GITHUB_TOKEN`), la extensión abre el PR desde un fork del usuario.
  `KICAD_AI_COMMUNITY_REPO` ya apunta a la base por defecto.
  Sin token, guarda el archivo en `~/.kicad-ai/para-subir` para subirlo a
  mano.

## Variables de entorno

| Variable | Para qué |
|---|---|
| `KICAD_AI_HOME` | Carpeta de datos de la extensión (por defecto `~/.kicad-ai`); la biblioteca local va en `components/` |
| `KICAD_AI_NGSPICE` | Ruta del ejecutable de ngspice si no está en el PATH |
| `KICAD_AI_COMMUNITY_INDEX` | Dirección https (o carpeta) de la base; vacía la desactiva. Por defecto la de kicad-ai-components |
| `KICAD_AI_COMMUNITY_REPO` | Repositorio `dueño/nombre` donde abrir los PR. Por defecto `Niko-Vanetti/kicad-ai-components` |
| `KICAD_AI_GITHUB_TOKEN` | Token del usuario para abrir el PR |
