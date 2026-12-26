# Publicar el proyecto

## Revisión de secretos y datos privados (2026-12-17, 08:20)

Revisadas todas las ramas de `kicad-ai-extension` (`main`, `firmware-esp32`,
`sim/instrumentos`, `componentes-datasheet`, `licencia-gpl`) con todo su
historial, en busca de claves de API (Anthropic, OpenAI, GitHub, AWS, Google,
Slack), claves privadas, contraseñas, correos, rutas personales y datos de
otros repositorios.

- No hay claves, tokens ni contraseñas.
- Los autores de los commits usan direcciones `noreply` (la de GitHub del
  dueño y la de Claude).
- No hay correos, rutas de ningún ordenador ni contenido de otros
  repositorios.
- El README enlaza el plan como "Doc"; ese documento es privado y quien lea el
  repositorio no podrá abrirlo.
- `providers/catalog.json` marca con `"verified": false` las direcciones de
  APIs aún sin comprobar.

`kicad-ai-components` solo tiene la plantilla de este PR, sin piezas.

## Hecho

- `Niko-Vanetti/kicad-ai-components` creado (todavía privado) con
  CC-BY-NC-SA-4.0 para los datos, GPL-3.0-or-later para `tools/`, CODEOWNERS,
  CI de validación y regeneración de `index.json`.
- PR #4 con `LICENSE` (GPL-3.0-or-later) para la extensión.
- La extensión apunta por defecto a esa base.

## Lo que falta, en este orden

1. Fusionar el PR #4 para que `main` tenga licencia antes de ser público.
2. Hacer públicos los dos repositorios: en GitHub, **Settings > General >
   Danger Zone > Change visibility > Make public**, primero
   `kicad-ai-components` y luego `kicad-ai-extension`.
3. En los dos, activar **Settings > Code security > Private vulnerability
   reporting** (lo usa `SECURITY.md`) y proteger `main` (PR obligatorio y CI
   verde).
4. Hecho: la extensión ya es pública y la CI está en
   `.github/workflows/pruebas.yml`.
5. Fusionar el PR #3 cuando esté revisado; hasta entonces la CI de la base no
   encuentra el código de componentes en `main` de la extensión.
