# Cómo contribuir a la base de componentes

Gracias por compartir. Lo más fácil es hacerlo desde la extensión: al crear
el modelo de una pieza de fabricante, la extensión abre el PR por ti si en tu
equipo hay una sesión de GitHub (`gh auth login`). Si no, te da un enlace con
el archivo ya escrito, que propones con tu cuenta. También puedes abrirlo a
mano siguiendo estas reglas.

## Reglas de un registro

1. **Un archivo por pieza** en `parts/<familia>/<fabricante>/<mpn>.json`, en
   minúsculas y con guiones. El `id` del archivo es esa misma ruta.
2. **Cada valor dice de dónde sale**: en `sources`, la página y la tabla o
   figura del datasheet ("p. 3, tabla 5"). Un valor sin fuente no entra.
3. **Nada copiado del fabricante**: ni el PDF ni su modelo SPICE. Solo la
   dirección del datasheet y su SHA-256.
4. **Primero, lo que KiCad ya trae**: si hay símbolo o huella en sus
   bibliotecas, se enlazan (`Biblioteca:Nombre`). Si no, `cad` lleva la tabla
   de pines, los pads y al menos tres medidas del plano que cuadren con ellos.
5. **El modelo tiene que cuadrar**: `tools/validate.py --simular` vuelve a
   simular cada comprobación en ngspice y falla si se sale de la tolerancia.
6. **Sin datos personales**: ni rutas de tu ordenador, ni correos, ni claves.
   La extensión lo revisa antes de dejarte subir, y la CI otra vez.
7. **Nombres**: el modelo se llama `KAI_` y el número de parte en mayúsculas
   (`KAI_IRLZ44N`). Las variantes del mismo silicio (encapsulado, sufijo de
   embalaje) van en `aliases`, no en archivos nuevos.

## Piezas equivalentes

Si tu pieza funciona igual que otra que ya está y solo cambian algunos
valores, usa `derived_from` con el `id` de la otra y cambia solo esos valores,
cada uno con su página. La revisión es más rápida y el modelo general se
mantiene en un solo sitio.

## Revisión

- La CI comprueba formato, fuentes, privacidad y simulación. Sin CI verde no
  se revisa.
- Lo que sube quien mantiene la base entra solo si la CI pasa y únicamente toca
  `parts/`. Lo de los demás lo mira antes una persona.
- Cada familia tiene revisores en `CODEOWNERS`. Un revisor de la familia
  aprueba el PR; con su aprobación el registro pasa de `auto` a `revisado`.
- Para `medido`, adjunta en el PR tus medidas (foto del osciloscopio o CSV) y
  el montaje.
- Un cambio de modelo general de familia (versión X) necesita dos revisores y
  vuelve a simular todas las piezas de la familia.

## Si un modelo está mal

Abre un issue con la plantilla **Modelo incorrecto**: qué pieza, qué valor,
qué dice el datasheet (página) y qué da la simulación.

## Licencia

Al enviar un registro aceptas publicarlo con la licencia de este
repositorio: CC-BY-NC-SA-4.0 con el permiso adicional para diseños
(`LICENCIA.md`). Los cambios en `tools/` se publican con GPL-3.0-or-later.
Solo se aceptan piezas de fabricante con datasheet público.
