# Auditor de placas

Recorre la matriz de auditoría del manual `niko-pcb` sobre un `.kicad_pcb`. Solo lee: no
cambia la placa, y ERC y DRC corren sobre una copia temporal.

```powershell
python -m kicad_ai.audit placa.kicad_pcb --cli --md informe.md
```

| Opción | Para qué |
|---|---|
| `--cli` | Añade ERC y DRC con paridad (necesita KiCad instalado) |
| `--voltaje VBAT=25.2` | Tensión máxima de una red que no la dice en su nombre |
| `--fabrica jlcpcb` | Perfil de fábrica |
| `--md`, `--json` | Guarda el informe |
| `--mecanica contrato.json` | Contorno, taladros, conectores y puntos de control para la carcasa |

Sale con código 1 si hay fallos, así que sirve en CI.

También aparece en el panel Problemas (un aviso por comprobación) y el asistente lo usa con
`audit_board` y `board_mechanical_contract`.

## Cómo leer el resultado

Cada fila lleva límite, fuente, resultado y coordenadas, y una clase: **norma**, **fábrica**,
**práctica** o **estilo**. Lo que exige una persona, un datasheet o una medición sale como
«Pendiente de persona»; no se da por bueno.

## Límites

- Clasifica redes y piezas por su nombre. Una señal rápida llamada `Net-(U1-Pad3)` no se ve.
- Mide distancias, no inductancia, impedancia ni temperatura.
- Un condensador lejos puede estar bien con planos muy juntos: es una fila para revisar.
- La separación por tensión sigue IPC-2221. No es crepaje de seguridad para red eléctrica.
- No comprueba huellas contra el datasheet.
