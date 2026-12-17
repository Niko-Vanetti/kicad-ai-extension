# Base comunitaria de componentes simulados (plantilla)

Esta carpeta es la plantilla del repositorio público donde la comunidad
comparte los modelos de simulación que la extensión KiCad AI saca de los
datasheets. Todavía no existe ese repositorio: se crea cuando el dueño del
proyecto decida dónde vive y con qué licencia (ver `../docs/licencias.md`).
Mientras esté dentro de la extensión, su carpeta `.github` no hace nada.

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
tools/validate.py                         revisión automática de un PR
tools/build_index.py                      genera index.json para la extensión
tools/families_doc.py                     regenera familias/README.md
.github/                                  CI, plantillas de issues y PR
CODEOWNERS.example                        revisores por familia
```

`parts/nmos/fabricante-ejemplo/ej-n1.json` es un ejemplo con valores
inventados; se borra al crear el repositorio.

## Cómo lo usa la extensión

1. Antes de leer un datasheet, busca el número de parte en `index.json`.
2. Si está, descarga el registro y escribe los campos `Sim.*` en el símbolo
   que ya tienes en el esquemático.
3. Si no está, busca equivalentes de la misma familia (por ejemplo, un MOSFET
   con la misma Vds y Vgs(th) y otra Rds(on)) y deriva el modelo cambiando
   solo los valores que difieren, con la página del datasheet de cada cambio.
4. Si el usuario crea un modelo nuevo, la extensión le pregunta antes de
   subirlo. Nada sale de su ordenador sin que pulse **Subir a la base
   comunitaria** en la ventana Componentes, y ahí ve exactamente qué se envía.

## Estados de un registro

| Estado | Quién lo pone | Qué significa |
|---|---|---|
| `auto` | la extensión | La IA lo sacó del datasheet y cuadró en ngspice |
| `revisado` | un revisor de la familia | Alguien comprobó los valores contra el datasheet |
| `medido` | un revisor | Además se comparó con medidas reales, adjuntas en el PR |

Las versiones siguen X.Y.Z: Z corrige un valor, Y añade valores o mejora el
ajuste, X cambia el modelo general de la familia.
