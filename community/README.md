# kicad-ai-components: base comunitaria de componentes simulados

Aquí la comunidad comparte los modelos de simulación que la extensión
[KiCad AI](https://github.com/Niko-Vanetti/kicad-ai-extension) saca de los
datasheets, para que nadie tenga que repetir el trabajo con la misma pieza.

Licencia de los datos: CC-BY-NC-SA-4.0 con un permiso adicional para tus diseños
(ver `LICENCIA.md`). Herramientas de `tools/`: GPL-3.0-or-later.

## Qué guarda y qué no

Guarda, por cada pieza de fabricante:

- su **modelo de simulación** y cómo se conecta con el símbolo: los campos
  `Sim.*` de KiCad 10 y el orden de pines;
- si KiCad no trae la pieza, los datos con los que se crean su **símbolo, su
  huella y su 3D** (`cad`): la tabla de pines, los pads y las medidas del
  plano del datasheet. En `kicad/` están ya generados, para usarlos sin la
  extensión.

No guarda:

- PDFs de datasheets (solo su dirección y su huella SHA-256);
- modelos SPICE copiados de fabricantes, porque la mayoría prohíbe
  redistribuirlos. Cada modelo de aquí sale de los valores publicados en el
  datasheet;
- dibujos de terceros. Si la huella viene de EasyEDA/LCSC, aquí solo queda su
  número (`C6183902`) y la extensión la baja en cada equipo.

## Estructura

Esto es la plantilla con la que empezó la base. Hoy cada pieza tiene allí su carpeta,
`Components/<PIEZA>/`, con `3D/` y `Sim/`: lo explica su `ORGANIZACION.md`.

```
parts/<familia>/<fabricante>/<mpn>.json   un archivo por pieza
schema/component.schema.json              formato de un registro
familias/README.md                        valores que pide cada familia (generado)
kicad/                                    símbolos, huellas, 3D y modelos listos (generado)
index.json                                índice que descarga la extensión (lo regenera la CI)
tools/validate.py                         revisión automática de un PR
tools/build_index.py                      regenera index.json
tools/build_files.py                      regenera kicad/
tools/families_doc.py                     regenera familias/README.md
.github/                                  CI, plantillas de issues y PR, CODEOWNERS
LICENSE, LICENCIA.md                      licencia de los datos y qué significa
```

## Cómo lo usa la extensión

1. Antes de leer un datasheet, busca el número de parte en `index.json`.
2. Si está, descarga el registro, crea el símbolo, la huella y el 3D que tu
   KiCad no tenga y escribe los campos `Sim.*`.
3. Si no está, busca equivalentes de la misma familia (por ejemplo, un MOSFET
   con la misma Vds y Vgs(th) y otra Rds(on)) y deriva el modelo cambiando
   solo los valores que difieren, con la página del datasheet de cada cambio.
   Los integrados (familia `chip`) se comparan por lo que hacen y por sus
   pines: si otro funciona igual, se reutilizan su modelo y sus pruebas.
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
