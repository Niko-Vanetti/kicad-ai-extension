# Componentes simulados desde datasheets

La IA lee el datasheet de una pieza, saca sus valores y crea un modelo de
simulación que cuadra con él en ngspice. Si KiCad ya trae la pieza, el modelo
se engancha a su símbolo. Si no, la IA crea también el símbolo, la huella y el
3D, en una biblioteca aparte (`KiCad_AI`, en `~/.kicad-ai/biblioteca`).

## Una pieza que KiCad no trae

1. `part_find` mira las bibliotecas de KiCad, la base compartida y LCSC/EasyEDA.
2. `part_make` crea el símbolo desde la tabla de pines. La huella es, por este
   orden, la de KiCad, la de EasyEDA o la copiada del plano del datasheet; en
   los dos últimos casos tienen que cuadrar al menos tres medidas del plano, y la
   IA ve la imagen para compararla. El 3D es el publicado o uno hecho con las
   medidas del cuerpo.
3. `component_search` con `function` y `pins` busca integrados que funcionen
   igual. Con uno parecido, `component_build` con `base_id` reutiliza su modelo y
   sus pruebas con los valores nuevos.
4. Sin nada parecido, la IA escribe el comportamiento (familia `chip`) y sus
   pruebas. Solo se guarda si todas pasan en ngspice.
5. El símbolo queda con su simulación puesta, el proyecto recibe
   `kicad-ai-models.lib` y la pieza se comparte.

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
ventana «Compartir modelos»: el usuario ve qué se envía y pulsa Subir
   ▼
PR a la base comunitaria (o enlace a GitHub con el archivo ya escrito)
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
| Cualquier otro integrado (`chip`) | subcircuito escrito desde su datasheet, con sus pruebas | `Sim.Device=SUBCKT`, `Sim.Library=kicad-ai-models.lib` |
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
  La primera vez, la ventana «Compartir modelos» muestra un aviso con qué se envía y
  qué no; hasta que la persona lo lee no sale nada. Puede elegir "compartir
  siempre" o "preguntarme cada vez", y cambiarlo cuando quiera.
- Las piezas propias (`propio: true` en `component_build`) nunca salen del
  equipo.
- La IA no puede aprobar una subida ni cambiar esa preferencia: solo la
  ventana, con el token de la sesión.
- No se deja subir un registro que no cuadró en ngspice, que tenga rutas,
  correos o algo parecido a una clave, o que no diga la página de cada valor.
- Si en el equipo hay una sesión de GitHub abierta con su programa oficial
  (`gh auth login`), la extensión abre el PR con ella; la clave nunca sale de
  `gh`. También vale un token en `KICAD_AI_GITHUB_TOKEN`.
- **Sin cuenta de GitHub también se comparte.** La extensión envía la pieza al
  servicio de subidas de la base, que abre el PR con su propia clave. Su
  dirección está en `servicio.json` de la base. Solo recibe el archivo de la
  pieza; el código está en `servidor/` de ese repositorio.
- Si el servicio no está activo, la ventana «Compartir modelos» ofrece «Abrir en
  GitHub»: la página de la base con el archivo ya escrito.

### Dónde está cada cosa en la base

Una carpeta por pieza, `Components/<PIEZA>/`: la ficha en la raíz, todo el 3D en
`3D/` y toda la simulación en `Sim/`. `CommunityIndex.components()` las lista con
sus archivos y `CommunityIndex.fetch(id)` baja un registro de su carpeta. `parts/<id>.json` es la ruta
que usa la versión 1.0.0: la base la mantiene igual y la sigue aceptando, y esta
versión recurre a ella si no sabe cuál es la carpeta.

## Sincronización

Al rato de abrir KiCad y cada media hora (`components/sync.py`):

- **Sale** lo que se creó en este equipo y la base no tiene, si la persona
  eligió «Subir siempre». Lo que no pudo subir sin red se guarda en
  `~/.kicad-ai/por-compartir` y sale después, aunque se cierre KiCad.
- **Entra** la versión corregida de las piezas que este equipo ya usa. La
  anterior queda al lado, con la extensión `.anterior`.

La IA mira la base antes de crear: si la pieza ya está, `part_make`,
`component_build` y `component_derive` no la repiten y dicen cómo traerla. Para
corregir una que está mal, la IA repite con `rehacer` y el motivo; sale con una
versión mayor y la revisa una persona.

## Variables de entorno

| Variable | Para qué |
|---|---|
| `KICAD_AI_HOME` | Carpeta de datos de la extensión (por defecto `~/.kicad-ai`); la biblioteca local va en `components/` |
| `KICAD_AI_NGSPICE` | Ruta del ejecutable de ngspice si no está en el PATH |
| `KICAD_AI_COMMUNITY_INDEX` | Dirección https (o carpeta) de la base; vacía la desactiva. Por defecto la de kicad-ai-components |
| `KICAD_AI_COMMUNITY_REPO` | Repositorio `dueño/nombre` donde abrir los PR. Por defecto `Niko-Vanetti/kicad-ai-components` |
| `KICAD_AI_UPLOAD_URL` | Dirección https del servicio de subidas, en vez de la de `servicio.json`; vacía lo desactiva |
| `KICAD_AI_NO_UPDATES` | `1` para no sincronizar ni bajar fichas |
| `KICAD_AI_GITHUB_TOKEN` | Token del usuario para abrir el PR |
| `KICAD_AI_GH` | `0` para no usar la sesión de `gh` |
