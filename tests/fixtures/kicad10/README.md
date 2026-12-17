# Archivos de KiCad 10 para las pruebas

Copias sin cambios de unos pocos símbolos y footprints de las bibliotecas
oficiales de KiCad, etiqueta `10.0.9`:

- https://gitlab.com/kicad/libraries/kicad-symbols/-/tree/10.0.9
- https://gitlab.com/kicad/libraries/kicad-footprints/-/tree/10.0.9

Sirven para que las pruebas de `kicad_ai/modules` lean el formato real de
KiCad 10. Son obra de la comunidad de KiCad y se distribuyen con su licencia,
CC-BY-SA 4.0 con la excepción de KiCad (ver `LICENSE.md`). La extensión no
los instala ni los usa fuera de las pruebas: en uso real lee las bibliotecas
que el usuario ya tiene.
