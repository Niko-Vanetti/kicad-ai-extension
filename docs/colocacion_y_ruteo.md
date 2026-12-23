# Colocación y ruteo según el datasheet

Son dos trabajos y van en este orden: primero cada pieza en su sitio y después las
pistas. Los dos siguen lo que pide el datasheet de cada pieza. La IA decide, un
enrutador dibuja y el DRC de KiCad juzga. Nada de esto cambia tu placa.

## 1. De dónde salen las reglas

| Origen | Ejemplo | Cómo se comprueba |
|---|---|---|
| Huella oficial de KiCad | La línea «PCB Edge» que el fabricante dibuja en un USB-C | Su posición se compara con el contorno real |
| Guía del fabricante | Espressif: el módulo no va en el centro; la antena, en el borde o fuera | Con la zona de antena de la huella |
| Datasheet que lee la IA | «Coloca el condensador a menos de 2 mm de VIN» | Se guarda con su cita y su página |

Las reglas leídas quedan en `<placa>.layout.json`, junto a la placa. Si la IA da el PDF y la
página, el programa busca la cita ahí y **rechaza la regla si no aparece**. Lo que el
datasheet pide sin dar un número («lo más cerca posible») no se convierte en un número
inventado: sale como recomendación en el chat.

Tipos de regla:

- **Colocación:** `near`, `far`, `same_side`, `edge`.
- **Ruteo:** `min_width`, `clearance`, `max_length`, `max_vias`, `layer`, `thermal_vias`.

Dos tolerancias son criterio propio, no del fabricante: 0,5 mm al comparar con el borde y
1 mm para la antena, porque Espressif no da cifra.

## 2. Colocación

`layout_check` dice qué falla y propone el sitio libre más cercano. Los fallos salen también
en la lista de avisos del panel. La IA marca la pieza en la placa y tú apruebas el
movimiento. Si además hay que girarla, lo haces tú.

## 3. Ruteo

`route_suggest` tiene dos modos:

- **avisos:** vuelve a rutear solo las señales con diafonía. Todo lo demás queda fijo.
- **completar:** rutea lo que falta sin mover lo que ya hay. No empieza si hay piezas mal
  colocadas.

La potencia, la tierra, los pares diferenciales, los cristales, la RF y los nodos de
conmutación o realimentación quedan protegidos. Las redes con reglas que el enrutador no sabe
cumplir (largo, vías o capa) también se dejan a mano, y se dice cuáles son.

Prueba tres separaciones a la vez y mide cada resultado con el DRC y las reglas
**originales** del proyecto. Un intento se descarta si:

- deja más conexiones abiertas o más errores de DRC,
- rompe una regla de datasheet que antes se cumplía,
- cambia una red que no debía tocar, o
- no mejora nada.

La mejor opción se guarda como copia en `.kicad-ai/ruteo/<fecha>/`, con su `informe.json`. Si
ninguna mejora, no se propone nada.

## Qué no hace todavía

- Mirar un dibujo del datasheet necesita un modelo con visión. La IA pide la página como imagen
  (`datasheet_page_image`) y cuenta ella las vías: la regla queda marcada «contado en la figura»
  y conviene que la confirmes. Con un modelo sin visión solo cuenta el texto.
- «Lo más cerca posible» no trae un número: la regla se guarda y sale la distancia medida, sin
  aprobar ni suspender.
- La primera vez que se mira una página se descarga el visor de PDF (unos 4 MB).
- No aplica la ruta en la placa abierta: revisas la copia y decides.
- La distancia entre piezas se mide entre centros de pad.
- Un módulo cuya huella no marque la antena sale como «sin comprobar».

## El enrutador

Es [fastroute](https://github.com/parisxmas/fastroute) 0.2.0 (GPL-3.0), una versión en Rust de
Freerouting. Se descarga de su GitHub la primera vez (10 MB), se comprueba su huella SHA-256 y
se guarda en `~/.kicad-ai/tools`. Después funciona sin internet y la placa no sale de tu
computadora.
