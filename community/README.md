# kicad-ai-components: base comunitaria de componentes simulados

Aquí la comunidad comparte los modelos de simulación que la extensión
[KiCad AI](https://github.com/Niko-Vanetti/kicad-ai-extension) saca de los
datasheets, para que nadie tenga que repetir el trabajo con la misma pieza.

Licencia de los datos: CC-BY-SA-4.0 con un permiso adicional para tus diseños
(ver `LICENCIA.md`). Herramientas de `tools/`: GPL-3.0-or-later.

## Qué guarda y qué no

Guarda **solo el modelo de simulación** de piezas que ya existen en las
bibliotecas de KiCad, de una extensión o del usuario, y cómo se conecta con
ellas: los campos `Sim.*` de KiCad 10 y el orden de pines.

No guarda:

- símbolos ni footprints nuevos (la pieza se enlaza a los que ya existen, por
  ejemplo `Transistor_FET:IRF540N`);
- PDFs de datasheets (solo su dirección y su huella SHA-256);
- modelos SPICE copiados de fabricantes, porque la mayoría prohíbe
  redistribuirlos. Cada modelo de aquí sale de los valores publicados en el
  datasheet y de un modelo general por familia.

## Estructura

```
parts/<familia>/<fabricante>/<mpn>.json   un archivo por pieza
schema/component.schema.json              formato de un registro
familias/README.md                        valores que pide cada familia (generado)
index.json                                índice que descarga la extensión (lo regenera la CI)
tools/validate.py                         revisión automática de un PR
tools/build_index.py                      regenera index.json
tools/families_doc.py                     regenera familias/README.md
.github/                                  CI, plantillas de issues y PR, CODEOWNERS
LICENSE, LICENCIA.md                      licencia de los datos y qué significa
```

## Cómo lo usa la extensión

1. Antes de leer un datasheet, busca el número de parte en `index.json`.
2. Si está, descarga el registro y escribe los campos `Sim.*` en el símbolo
   que ya tienes en el esquemático.
3. Si no está, busca equivalentes de la misma familia (por ejemplo, un MOSFET
   con la misma Vds y Vgs(th) y otra Rds(on)) y deriva el modelo cambiando
   solo los valores que difieren, con la página del datasheet de cada cambio.
4. Si el usuario crea el modelo de una pieza de fabricante, la extensión lo
   comparte aquí por defecto. La primera vez le explica qué se envía y qué no,
   y puede elegir que se le pregunte cada vez. Las piezas propias (un
   semiconductor inventado, un diseño interno) nunca salen de su equipo.

## Estados de un registro

| Estado | Quién lo pone | Qué significa |
|---|---|---|
| `auto` | la extensión | La IA lo sacó del datasheet y cuadró en ngspice |
| `revisado` | un revisor de la familia | Alguien comprobó los valores contra el datasheet |
| `medido` | un revisor | Además se comparó con medidas reales, adjuntas en el PR |

Las versiones siguen X.Y.Z: Z corrige un valor, Y añade valores o mejora el
ajuste, X cambia el modelo general de la familia.
