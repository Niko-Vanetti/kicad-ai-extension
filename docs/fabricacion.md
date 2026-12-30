# Fabricación (JLCPCB primero)

La ventana **Fabricación** (enlace en el chat, o `/fab`) y las herramientas
`fab_*` del agente preparan una placa para mandarla a fabricar. Nada se sube
a la fábrica ni se pide: los archivos quedan en `fabricacion/<fábrica>/`, junto
a la PCB, y el pedido lo haces tú.

## Qué hace

1. **Reglas de la fábrica.** `kicad_ai/fab/fabs/jlcpcb.json` tiene los mínimos y
   las tolerancias publicados por JLCPCB (fecha y fuentes dentro del archivo).
   Al guardar las opciones (capas, cobre, grosor, acabado, color de máscara) se
   escribe un bloque en `<placa>.kicad_dru` para que el DRC de KiCad use esos
   mínimos. Tus propias reglas en ese archivo se conservan y quedan debajo, así
   que ganan si chocan.
2. **Impedancia con la tolerancia real.** Para una pista se calcula la impedancia
   nominal y los dos extremos con la tolerancia de la fábrica (ancho ±20 %, rango
   de εr del material). No es Monte Carlo: son las esquinas que la fábrica admite.
   El botón **Usar en el simulador** (o `fab_sim_rules` → `board_fab_rules` en el
   chat) lleva ese stackup y esas tolerancias a la placa del simulador, así cada
   tramo de pista muestra su impedancia y su retardo en los dos extremos.
3. **BOM y CPL** con las columnas de JLCPCB. El número de LCSC se lee de los
   campos `LCSC`, `LCSC Part #`, `JLCPCB Part #` y otros nombres comunes.
   Se corrigen las rotaciones por encapsulado (tabla de KiBot) y se puede fijar
   una a mano con el campo `JLCPCB Rotation Offset`.
4. **Stock** de cada pieza (básica, preferida o extendida) desde jlcsearch, que es
   gratuito. Sin red se puede usar un catálogo local con `KICAD_AI_PARTS_CATALOG`.
5. **Sustitutos.** Si una pieza no tiene stock, se buscan otras del mismo
   encapsulado. En pasivos se comparan valor, tolerancia, potencia, tensión y
   dieléctrico. En semiconductores y circuitos integrados el agente tiene que
   comparar los datasheets y escribir la comparación antes de proponer.
   **El agente solo propone.** Tú apruebas o rechazas cada cambio en la ventana;
   lo aprobado se guarda en `<placa>.kicad_fab` y entra en la BOM.
6. **Gerbers y taladros** con `kicad-cli` (KiCad 10), con las opciones que pide
   JLCPCB, y un zip listo para subir.

## Otra fábrica

Copia `jlcpcb.json` con otro nombre en `kicad_ai/fab/fabs/` y cambia los datos.
No hace falta tocar código.

## Lo que falta comprobar

- Probado sin KiCad: falta correrlo con KiCad 10 y `kicad-cli` reales.
- La rotación de las piezas de la cara inferior en el CPL cambió varias veces en
  JLCPCB. Por defecto se refleja (`180 − rotación`); revísala en la vista previa
  de JLCPCB antes de pagar.
- JLCPCB no publica la εr del núcleo en multicapa ni la tolerancia del grosor de
  los dieléctricos; donde se supone un valor, la respuesta lo avisa.
