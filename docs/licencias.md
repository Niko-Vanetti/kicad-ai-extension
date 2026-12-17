# Licencias: opciones para decidir

Todavía no hay archivo `LICENSE`. Sin él, el código es "todos los derechos
reservados" aunque el repositorio sea público, y nadie puede contribuir con
seguridad. Hay que elegir dos licencias: una para el código de la extensión y
otra para los datos de la base de componentes.

## Código de la extensión

| Licencia | A favor | En contra |
|---|---|---|
| **Apache-2.0** (recomendada) | Permite usar el código en cualquier proyecto, también en TraceAgent aunque no sea libre. Incluye permiso de patentes de cada contribuidor. Muy conocida por empresas. | Alguien puede hacer una copia cerrada y no devolver mejoras. |
| MIT | La más corta y simple. Igual de permisiva. | Sin cláusula de patentes. |
| GPL-3.0 | Toda copia distribuida tiene que seguir abierta. Es la licencia de KiCad. | Obliga a que TraceAgent, si integra este código, se publique también como GPL. Algunas empresas no contribuyen a GPL. |

Recomendación: **Apache-2.0**, porque el plan es integrar la extensión en
TraceAgent y una licencia permisiva no condiciona esa decisión. La extensión
habla con KiCad por su API IPC y no enlaza su código, así que la GPL de KiCad
no obliga a nada aquí.

## Datos de la base de componentes

Lo que se comparte son números sacados de datasheets y parámetros de modelos
generales. Los hechos sueltos no tienen derechos de autor, pero una base de
datos sí puede tenerlos (derecho *sui generis* en la Unión Europea), y las
licencias Creative Commons 4.0 cubren ese derecho.

| Licencia | A favor | En contra |
|---|---|---|
| **CC-BY-4.0 con un permiso extra** (recomendada) | Cualquiera puede reutilizar la base, también en productos comerciales, citando a la comunidad. El permiso extra dice que usar un modelo en tus propios esquemáticos, PCBs o simulaciones no exige citar nada, igual que hace la excepción de las bibliotecas de KiCad. | Alguien puede copiar la base en un producto cerrado (citándola). |
| CC0-1.0 | Máxima reutilización, sin condiciones. Es lo que recomienda Creative Commons para datos. | Nadie está obligado a dar crédito a la comunidad. |
| CC-BY-SA-4.0 | Igual que las bibliotecas oficiales de KiCad: las bases derivadas siguen abiertas. | Sin una excepción bien escrita, puede parecer que obliga a compartir los diseños que usan los modelos. Más difícil de mezclar con otras bases. |
| ODbL | Hecha para bases de datos, con "compartir igual". | Compleja de explicar a contribuidores; poco usada en electrónica. |

Recomendación: **CC-BY-4.0 con el permiso extra**. Da crédito a la comunidad
sin poner trabas a quien diseña con los modelos.

## Lo que ninguna licencia arregla

- **Modelos SPICE de fabricantes**: muchos prohíben redistribuirlos (por
  ejemplo, los términos de Wolfspeed dicen que el modelo "may not be
  distributed outside your organization"). Por eso la base guarda solo
  parámetros sacados de los valores del datasheet, nunca un archivo de modelo
  del fabricante.
- **Datasheets**: tampoco se suben los PDF; solo su dirección y su SHA-256.

## Fuentes

- Licencia de las bibliotecas de KiCad: https://www.kicad.org/libraries/license/
- Creative Commons sobre datos y bases de datos: https://wiki.creativecommons.org/wiki/Data
- Apache-2.0: https://www.apache.org/licenses/LICENSE-2.0
- CC-BY-4.0: https://creativecommons.org/licenses/by/4.0/
