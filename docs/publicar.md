# Pasos para hacer público el proyecto

Nada de esto está hecho: espera el sí del dueño del proyecto.

## Revisión de secretos y datos privados (2026-12-17)

Revisadas las ramas `main` y `firmware-esp32` y todo su historial (2
commits) en busca de claves de API (Anthropic, OpenAI, GitHub, AWS, Google,
Slack), claves privadas, contraseñas, correos y rutas personales.

- No hay claves, tokens ni contraseñas.
- Los autores de los commits usan direcciones `noreply` (la de GitHub del
  dueño y la de Claude).
- No hay correos ni rutas de ningún ordenador.
- El README enlaza el plan como "Doc"; ese documento es privado y quien lea el
  repositorio no podrá abrirlo.
- `providers/catalog.json` marca con `"verified": false` las direcciones de
  APIs aún sin comprobar; conviene comprobarlas antes de anunciarlo.

Hay que repetir la revisión justo antes de publicar, porque otras ramas
siguen avanzando.

## Orden propuesto

1. Revisar y fusionar los PR abiertos que deban estar en la versión pública.
2. Añadir `LICENSE` con la licencia elegida para el código (propuesta:
   Apache-2.0) y poner el contacto en `CODE_OF_CONDUCT.md`.
3. Cambiar `Niko-Vanetti/kicad-ai-extension` a público (Settings > General >
   Change visibility).
4. En el repositorio público: activar el aviso privado de vulnerabilidades,
   proteger `main` (PR obligatorio y CI verde) y mover
   `docs/ci-propuesto.yml` a `.github/workflows/ci.yml`.
5. Crear el repositorio público de la base de componentes (propuesta:
   `kicad-ai-components`, en la cuenta del dueño o en una organización de
   GitHub) a partir de la carpeta `community/`:
   `git subtree split --prefix community -b base-componentes`.
   Allí: `LICENSE` con la licencia de datos (propuesta: CC-BY-4.0 con el
   permiso extra), `LICENSE-DATA-ID` con `CC-BY-4.0`, `CODEOWNERS.example` a
   `.github/CODEOWNERS` con revisores reales, cambiar `OWNER` en el workflow,
   borrar la pieza de ejemplo y publicar `index.json` (GitHub Pages).
6. Poner la dirección de `index.json` como valor por defecto de
   `KICAD_AI_COMMUNITY_INDEX` y el repositorio en `KICAD_AI_COMMUNITY_REPO`.
7. Borrar `community/` de la extensión.
