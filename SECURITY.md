# Seguridad

KiCad AI abre un servidor local, maneja claves de API y puede subir modelos a
la base comunitaria, así que tomamos en serio los fallos de seguridad.

## Cómo avisar

No abras un issue público. Usa **Security > Report a vulnerability** en la
página del repositorio en GitHub (aviso privado). Di qué versión usas, cómo se
reproduce y qué impacto tiene. Respondemos en cuanto podamos.

## Qué nos interesa especialmente

- Cualquier forma de que una web o un programa ajeno use el servidor local de
  la extensión sin su token.
- Claves de API o tokens que acaben en disco, en registros o en un PR.
- Cualquier dato que salga del ordenador del usuario sin que haya pulsado
  **Subir a la base comunitaria**.
- Registros de componentes que hagan ejecutar algo a ngspice o a KiCad más
  allá de la simulación.
