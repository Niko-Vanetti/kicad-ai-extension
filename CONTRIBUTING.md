# Cómo contribuir a KiCad AI

KiCad AI es una extensión de KiCad 10 que mantiene la comunidad. Toda ayuda
cuenta: código, pruebas, documentación y, sobre todo, modelos de componentes.

## Antes de empezar

- Trabajamos solo con la versión estable más reciente de KiCad (hoy 10.0.9).
  No se añade compatibilidad con versiones viejas.
- Solo herramientas libres y sin límites de uso: ngspice, QEMU de Espressif,
  Renode y las nuestras. Nada que obligue al usuario a pagar o a registrarse
  para simular.
- Los diseños que genera la extensión usan estructuras jerárquicas completas.
- La extensión no crea bibliotecas de KiCad nuevas: usa los símbolos y
  footprints que ya tiene el usuario y les añade la simulación.

## Flujo

1. Abre un issue con la plantilla que toque (error o mejora) antes de un
   cambio grande, para acordar el enfoque.
2. Crea una rama desde `main` con un nombre corto en minúsculas y guiones que
   diga qué hace: `componentes-datasheet`, `sim/instrumentos`,
   `arreglo-ventana-chat`.
3. Haz commits pequeños con mensajes en presente que digan qué cambia
   ("Añade la familia de reguladores LDO").
4. Pasa las pruebas: `python -m unittest discover tests`. Las de simulación
   necesitan ngspice (en Linux, el paquete `ngspice`); sin él se saltan.
5. Abre un PR con la plantilla. Explica qué veía el usuario antes y qué ve
   ahora.

## Revisión

- Todo entra por PR; nadie sube directo a `main`.
- Un mantenedor revisa y aprueba. Los cambios en `providers/`, en el servidor
  local (`kicad_ai/server.py`) o en lo que sube datos a internet
  (`kicad_ai/components/community.py`) necesitan además una revisión de
  seguridad: que no salga nada del ordenador del usuario sin su permiso.
- Las pruebas tienen que pasar. No se desactivan pruebas para que pase la CI.

## Estilo

- Python 3.11 o posterior, con anotaciones de tipos y sin dependencias nuevas
  si la biblioteca estándar basta. Una dependencia nueva va en
  `requirements.txt` y se explica en el PR.
- Textos de la interfaz y documentación en español claro.
- Nada de claves, tokens ni datos personales en el código, las pruebas o los
  ejemplos. Los valores de ejemplo de componentes son inventados y lo dicen.

## Modelos de componentes

Los modelos de simulación no van en este repositorio sino en la base
comunitaria [kicad-ai-components](https://github.com/Niko-Vanetti/kicad-ai-components).
Su guía de contribución está en su `CONTRIBUTING.md`; `community/` guarda la
plantilla con la que se creó.

## Licencia

Al contribuir código aceptas publicarlo con la licencia del proyecto,
GPL-3.0-or-later. Los modelos de componentes se publican con CC-BY-NC-SA-4.0 en
la base comunitaria. Ver `docs/licencias.md`.

## Conducta y seguridad

Lee el [código de conducta](CODE_OF_CONDUCT.md). Para avisar de un fallo de
seguridad, sigue [SECURITY.md](SECURITY.md) y no abras un issue público.
