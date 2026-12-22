# Módulos acoplados (ESC, BEC, GPS...)

Hay piezas que no vale la pena diseñar desde cero, como el ESC de un dron. La
extensión permite usar el módulo ya hecho y acoplarlo a tu placa: los agujeros
de montaje y los conectores de tu placa quedan justo debajo de los del módulo,
así que se atornilla o se enchufa encima y queda como una sola placa.

Todo sale del datasheet del módulo. Si falta un dato, la IA lo pide; no lo
inventa.

## El flujo

1. **Describir el módulo** (`module_schema`, `module_check`). La IA lee el
   datasheet y escribe una descripción en JSON: contorno, agujeros de montaje
   (posición, diámetro, tornillo), conectores (tipo, paso, posición de cada pin,
   cómo se une a tu placa) y señales (tierra, alimentación, entradas y salidas
   con sus niveles). Cada dato lleva la página del datasheet de donde sale.
   `module_check` revisa que las cotas cuadren y no cambia nada.
2. **Esquema jerárquico** (`module_add_to_schematic`). Crea una hoja
   `modulo-<nombre>.kicad_sch` con los conectores y agujeros del módulo, y la
   coloca como bloque en la hoja que elijas, con un pin por señal. Las piezas
   son las de las bibliotecas de KiCad 10 (zócalos, conectores JST, agujeros de
   montaje). No se crea ninguna biblioteca nueva.
3. **Actualizar la PCB desde el esquema** (F8 en el editor de PCB), como con
   cualquier otra hoja.
4. **Colocar el módulo** (`module_place_on_pcb`). Con KiCad abierto, mueve los
   zócalos, conectores y agujeros a su sitio exacto bajo el módulo, en la cara de
   arriba o la de abajo y con cualquier giro. Dibuja el contorno del módulo en
   serigrafía y en Fab, agrupa todo y le pone un modelo 3D sencillo (la placa
   del módulo y el bloque de sus piezas) para que se vea en el visor 3D. Después
   vuelve a leer la placa y comprueba que cada pad cae sobre su pin.
5. **Simular** (`module_sim_model`). Cada conector lleva un modelo de
   comportamiento sacado del datasheet en `kicad-ai-modulos.lib`, junto al
   proyecto: consumo en reposo, salida de alimentación con su límite de
   corriente, entradas con su resistencia, salidas lógicas, sensor de corriente.
   El simulador lo usa como cualquier otro subcircuito. También revisa niveles
   lógicos y la tensión de alimentación contra lo que pide el módulo.

## Medidas con la tolerancia de la fábrica

Las cuentas usan lo que publica la fábrica a la que se manda la placa, por
defecto JLCPCB (`kicad_ai/fab/fabs/jlcpcb.json`, el mismo archivo que usa la
fabricación). Con JLCPCB:

- Agujero metalizado: +0,13 / −0,08 mm. JLCPCB no publica la tolerancia de los
  agujeros sin metalizar, así que se usa la de los metalizados y se avisa.
- Posición del agujero: ±0,075 mm.

Para cada tornillo se suma el juego que dejan los dos agujeros (el de tu placa y
el del módulo, cada uno en su tamaño más chico) y se compara con el peor
desplazamiento posible (posición de tu placa más la del módulo según su
datasheet). Si no entra, se agranda solo ese agujero en tu placa y se dice a
cuánto. Por ejemplo, un M3 en agujero de 3,2 mm no entra en el peor caso con
JLCPCB y el módulo de ejemplo, y pasa a 3,30 mm.

Para los pines que entran en un zócalo se hace la misma cuenta con el
diámetro del pin, cuando el datasheet lo da.

## Qué conectores entran

| En el módulo | En tu placa | Pieza de KiCad |
|---|---|---|
| Tira de pines macho | Zócalo hembra | `Connector_PinSocket_*` |
| Zócalo hembra | Tira de pines macho | `Connector_PinHeader_*` |
| JST SH, GH, PH, XH con cable | El mismo conector | `Connector_JST` |
| Pines con cable | Tira de pines | `Connector_PinHeader_*` |

Los conectores con cable se colocan junto al módulo, fuera de su contorno, para
que los muevas a donde quieras. Si KiCad no tiene la huella que hace falta, la
herramienta lo dice y da las parecidas; no inventa una.

## Desde la pestaña Módulos

En KiCad AI, la pestaña **Módulos** del panel de abajo hace los pasos 3 y 4
sin escribir en el chat: muestra en qué paso está cada módulo, el encaje de
cada pieza y sus señales, y coloca el módulo con la posición, el giro y la
cara que elijas. «Añadir módulo» deja escrita en el chat la petición para el
paso 1 y 2. La última colocación de cada módulo se guarda en
`kicad-ai/modulos/colocacion/`, para proponerla la próxima vez.

El grupo se crea en un paso aparte de la colocación porque KiCad 10.0.9, si
se crea en el mismo paso, lo deja vacío. Por eso se deshace con Ctrl+Z dos
veces.

## Lo que todavía no hace

- Módulos que se sueldan por el borde (castellated) o por pads. Se avisa.
- El modelo 3D es una caja con la forma del contorno, no el módulo real.
- Si un módulo tiene varios conectores, el consumo de una salida de un conector
  se cuenta en ese mismo conector.
- La colocación se probó en KiCad AI (KiCad 10.0.9 en Linux) desde la pestaña
  Módulos; el resto todavía falta probarlo en tu KiCad. Los pasos van en
  [VALIDAR_EN_KICAD.md](VALIDAR_EN_KICAD.md).
