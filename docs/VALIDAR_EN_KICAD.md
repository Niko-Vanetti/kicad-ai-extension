# Validar en KiCad 10

Lista de comprobaciones que no se pudieron hacer en la nube porque ahí no hay
KiCad 10. Se siguen en orden, en una computadora con **KiCad 10.0.9 o
posterior**. Cada paso dice qué probar, cómo, qué debe pasar y de qué PR viene.

Marca cada casilla al terminarla. Si algo falla, anota debajo del paso qué
salió (mensaje, captura o archivo) para arreglarlo.

Lo que quedó pendiente al pausar el trabajo el 18 de diciembre está en
[PENDIENTE.md](PENDIENTE.md).

Estado de main al escribir esta lista: PRs #2 a #8 fusionados, 142 pruebas
automáticas pasan. El PR #1 (firmware) entra después; su sección queda marcada.

---

## 0. Preparación

- [ ] **0.1 Versión de KiCad.** Ayuda > Acerca de KiCad.
  Esperado: 10.0.9 o posterior. La extensión no da soporte a versiones viejas.
- [ ] **0.2 Código al día.** Clona o actualiza `Niko-Vanetti/kicad-ai-extension`
  en la rama `main`.
- [ ] **0.3 Pruebas automáticas en tu equipo.** En la carpeta del repo:
  `python -m unittest discover tests`.
  Esperado: todas pasan (o se saltan las que piden ngspice si no está en el
  PATH). En Windows esto prueba también las rutas y los saltos de línea.
- [ ] **0.4 Servidor de API de KiCad.** Preferencias > Plugins >
  **Habilitar servidor de API**. Reinicia KiCad.

## 1. El plugin carga y se conecta (base del plugin)

- [ ] **1.1 Instalación.** Copia la carpeta del repo a
  `Documentos\KiCad\10.0\plugins\` (la ruta exacta sale en Preferencias >
  Configurar rutas, `KICAD_DOCUMENTS_HOME`). No uses el gestor de paquetes.
  Reinicia KiCad.
  Esperado: KiCad crea el entorno de Python del plugin e instala
  `requirements.txt` (kicad-python, anthropic, pypdf) sin errores.
- [ ] **1.2 Botón.** Abre una PCB en el editor de PCB.
  Esperado: aparece el botón **Abrir chat de IA** con su icono (claro u oscuro
  según el tema).
- [ ] **1.3 Ventana del chat.** Pulsa el botón.
  Esperado: se abre el navegador en `http://127.0.0.1:<puerto>/?t=<token>`.
  Si quitas el `t=` de la dirección, responde «Abre el chat desde KiCad».
- [ ] **1.4 Conexión IPC.** En el chat, pide «resume la placa abierta».
  Esperado: `kicad_board_summary` devuelve capas, huellas, redes, pistas, vías,
  zonas y longitud total que coinciden con la placa. Si dice «No pude hablar
  con KiCad», revisa 0.4.
- [ ] **1.5 Lectura de redes.** Pide la longitud de una red concreta.
  Esperado: coincide con el medidor de longitud de KiCad (incluye arcos).
- [ ] **1.6 Proveedores.** Conecta con tu proveedor (API de Claude con
  `ANTHROPIC_API_KEY`, o Claude Code con tu suscripción).
  Esperado: el chat responde y puede usar herramientas. La clave no queda
  guardada en disco.
- [ ] **1.7 Idioma.** Con Windows en español, las ventanas salen en español.

## 2. Copiloto en vivo (PR #5)

Usa una placa de prueba que puedas romper.

- [ ] **2.1 Ventana.** Abre **Copiloto en vivo** desde el chat (`/live`).
  Esperado: dibuja el contorno y las huellas de la placa real.
- [ ] **2.2 Selección y cambios.** Selecciona una huella en KiCad y muévela.
  Esperado: en uno o dos segundos la ventana muestra tu selección y el cambio
  como hecho «por ti». Al escribir en el chat, la IA conoce esa selección.
- [ ] **2.3 Editor ocupado.** Deja abierto un diálogo de KiCad.
  Esperado: la ventana espera («ocupado») y no da error; sigue al cerrarlo.
- [ ] **2.4 Marcas.** Pregunta «¿voy bien?».
  Esperado: círculos con motivo y valor en `Cmts.User`, agrupados en
  `kicad-ai:marcas`; las importantes, además, como marcador DRC rojo.
- [ ] **2.5 Aprobar y aplicar.** Pulsa «Aprobar y aplicar» en una
  recomendación que mueve o crea algo (pista, vía, zona).
  Esperado: el cambio aparece en KiCad en un solo paso llamado «IA: …».
- [ ] **2.6 Ctrl+Z.** Pulsa Ctrl+Z en KiCad.
  Esperado: se deshace exactamente ese paso, nada más.
- [ ] **2.7 Deshacer desde la ventana.** Aplica otra, mueve tú lo mismo y pulsa
  «Deshacer» en la ventana.
  Esperado: te avisa antes de pisar tu cambio.
- [ ] **2.8 La placa cambió.** Mueve una pieza que toca una recomendación
  pendiente.
  Esperado: pasa a «La placa cambió» y no se aplica sin volver a aprobarla.
- [ ] **2.9 Pieza nueva con F8.** Acepta una recomendación que pide una pieza
  que no está (por ejemplo `Device:C` de 10 µF). Añade ese símbolo en el
  esquemático, guarda y pulsa F8.
  Esperado: la huella llega y se coloca sola en el punto marcado, en un paso
  que se deshace con Ctrl+Z. No se crea ninguna biblioteca.
- [ ] **2.10 Plan.** Pide algo grande y aprueba el plan propuesto.
  Esperado: lo que está en el plan se aplica; lo que queda fuera pregunta.

## 3. Simulador (PRs #2, #6, #7 y #12)

- [ ] **3.1 ngspice de KiCad.** Sin definir `KICAD_AI_NGSPICE`, abre
  **Abrir simulador** (`/sim`) y corre `sim_demo`.
  Esperado: carga el `ngspice.dll` del propio KiCad AI (o, si el plugin va suelto, el del KiCad instalado)
  y simula. Si no la encuentra, anota la ruta real de la DLL.
- [ ] **3.2 Esquemático real.** Pide `sim_load_schematic` con un esquemático que
  tenga campos `Sim.*`.
  Esperado: lee el circuito con `kicad-cli` y muestra las piezas sin simular.
- [ ] **3.3 Instrumentos y modos de vista.** En `/sim`, cambia entre voltaje,
  corriente (con signo y sentido), lógica, osciloscopio, multímetro, tiempos,
  ESD y placa.
  Esperado: la ventana dibuja cada modo en el navegador.
- [ ] **3.4 Longitud por net.** Pon 15 mm a una señal y 16 mm a su pareja.
  Esperado: el osciloscopio muestra el desfase (unos 6 a 7 ps por mm en FR-4).
- [ ] **3.5 Longitud desde la PCB.** `sim_net_length_from_pcb` sobre una red.
  Esperado: misma longitud que KiCad, arcos incluidos.
- [ ] **3.6 Simulación sobre la placa.** `board_load` y `board_simulate` con una
  PCB real.
  Esperado: lee cobre por capas, parásitas y retardos; los avisos importantes
  salen en rojo con su recomendación (condensador, bobina o TVS). Después abre
  el modo placa en `/sim` y pon el osciloscopio sobre un pad y sobre una vía de
  otra capa: la frecuencia y el retardo coinciden con la longitud que da KiCad.
- [ ] **3.7 Medir entre capas.** `board_probe_points` y `board_between_layers`
  entre dos puntos de capas distintas (pasando por vías).
  Esperado: valores coherentes con la geometría real.
- [ ] **3.8 ESD.** `esd_exposed_pads` y `esd_check` sobre un conector.
  Esperado: dice dónde poner el TVS y la resistencia en serie.
- [ ] **3.9 Marcas del simulador.** `board_mark_in_kicad` y luego
  `board_clear_marks`.
  Esperado: aparecen en la PCB y luego se borran solo las del simulador.
- [ ] **3.10 Del simulador al copiloto.** Envía una recomendación del
  simulador al copiloto.
  Esperado: aparece en `/live` como recomendación para aprobar.
- [ ] **3.11 Banco `.sim.json`.** Guarda una simulación y conviértela:
  `python -m kicad_ai.sim.bench proyecto.sim.json -o proyecto.cir`, y ábrela en
  ngspice.
  Esperado: el `.cir` corre igual que desde la extensión.
- [ ] **3.12 Reglas de fábrica en el simulador.** En `/fab` pulsa **Usar en el
  simulador**.
  Esperado: cada tramo muestra impedancia y retardo en los dos extremos de la
  tolerancia de JLCPCB.
- [ ] **3.13 Placa sin rutear.** `board_load` y `board_review` sobre una PCB
  con huellas pero sin ninguna pista.
  Esperado: ningún aviso de desacoplo, y `board_state` dice que la placa aún no
  tiene pistas.
- [ ] **3.14 Salida de potencia.** `board_review` (o `esd_check`) en una placa
  con un driver de motor o una salida PNP en un borne del borde.
  Esperado: TVS sin resistencia en serie, con tensión de trabajo igual a la
  alimentación del driver. La tierra de chasis (Earth o PE) no recibe TVS.
- [ ] **3.15 USB-C numerado como U.** `board_programming_paths` en una placa con
  ESP32-S3 cuyo USB-C tenga referencia U.
  Esperado: el método usb sale con `to_connector` verdadero y llega a esa U.
- [ ] **3.16 STM32.** `board_programming_paths` en una placa con STM32 (por
  ejemplo un G4 o un H7 con conector SWD).
  Esperado: método swd con SWDIO, SWCLK y NRST hasta el conector; uart y usb
  solo si PA9/PA10 o PA11/PA12 llegan a un conector, y piden BOOT0. Anota si el
  símbolo de KiCad 10 da las funciones de pin como PA13, PB8-BOOT0 o PG10-NRST.

## 4. Componentes desde datasheets (PR #3)

- [ ] **4.1 Datasheet real.** Pasa el PDF de un MOSFET o diodo que uses.
  Esperado: lee los valores, ajusta el modelo de su familia y lo comprueba en
  ngspice contra el datasheet.
- [ ] **4.2 Campos Sim.\*.** Aplica el modelo a un símbolo existente.
  Esperado: el símbolo queda con `Sim.Device`, `Sim.Type`, `Sim.Params` y
  `Sim.Pins`, y el simulador propio de KiCad lo simula. No se crea biblioteca.
- [ ] **4.3 Subcircuitos.** Con una pieza que necesite subcircuito.
  Esperado: `kicad-ai-models.lib` en la carpeta del proyecto y KiCad lo carga.
- [ ] **4.4 Ventana Componentes.** Abre **Componentes**.
  Esperado: lista tu biblioteca local, muestra el aviso de primer uso y deja
  elegir entre compartir siempre o preguntar cada vez.
- [ ] **4.5 Subida a la base.** Solo cuando `kicad-ai-components` sea público y
  con tu token en `KICAD_AI_GITHUB_TOKEN`: aprueba una subida.
  Esperado: abre un pull request en la base. Una pieza «propia» nunca sale.

## 5. Fabricación JLCPCB (PR #8)

- [ ] **5.1 Reglas en el DRC.** En `/fab` elige capas, cobre, grosor y acabado
  y guarda.
  Esperado: `<placa>.kicad_dru` gana el bloque de JLCPCB y tus reglas siguen
  debajo. El DRC de KiCad usa esos mínimos.
- [ ] **5.2 DRC con kicad-cli.** Ejecuta la revisión desde `/fab`.
  Esperado: el informe coincide con el DRC del editor.
- [ ] **5.3 Gerbers y taladros.** Genera la salida.
  Esperado: `fabricacion/jlcpcb/` con gerbers, taladros y un zip. Súbelo al
  visor de gerbers de JLCPCB (sin pagar) y comprueba capas y taladros.
- [ ] **5.4 BOM y CPL.** Genera ambos y cárgalos en la vista previa de montaje
  de JLCPCB.
  Esperado: piezas en su sitio. **Revisa la rotación de la cara inferior**,
  que JLCPCB ha cambiado varias veces; si falla, usa el campo
  `JLCPCB Rotation Offset`.
- [ ] **5.5 Stock en vivo.** Consulta el stock.
  Esperado: datos de jlcsearch (básica, preferida o extendida). En la nube el
  acceso a ese sitio estaba bloqueado.
- [ ] **5.6 Sustitutos.** Con una pieza sin stock, pide sustitutos y aprueba
  uno en la ventana.
  Esperado: queda en `<placa>.fab.json` y entra en la BOM. El agente no puede
  aprobar por su cuenta.

## 6. Firmware ESP32 (PR #1)

- [ ] **6.1 Herramientas.** En el chat: «firmware_status para esp32c3».
  Esperado: ESP-IDF 6.1.1, gcc y kicad-cli salen como encontrados. Lo que
  falta trae su comando exacto, y la extensión no instala nada.
- [ ] **6.2 Compilar con ESP-IDF real.** «Crea un proyecto blink para esp32c3 y
  compílalo» (`firmware_new_project` y `firmware_build`).
  Esperado: compila y arma la imagen de flash. La primera vez, el
  `set-target` tarda unos minutos.
- [ ] **6.3 Arduino-ESP32.** Con `arduino-cli` y el núcleo de Arduino-ESP32
  instalados, `firmware_build` con `kind` = `arduino` sobre un sketch `.ino`
  (por ejemplo uno con `WiFi.begin` y `WebServer`).
  Esperado: compila con el Arduino real y arma la imagen de flash completa.
  En la nube solo se probó con programas falsos en lugar de `arduino-cli`.
- [ ] **6.4 QEMU de Espressif.** `firmware_run` en modo `qemu`.
  Esperado: arranca y muestra la salida serie. El QEMU oficial no se pudo
  descargar en la nube, así que este paso no se ha probado.
- [ ] **6.5 Subida cableada desde el esquema.** Un esquema con un ESP32-C3
  suelto (símbolo de la biblioteca de KiCad) bien cableado a un USB-C: D- y D+
  sin cruzar, CC1 y CC2 con 5,1 kΩ, EN con su RC, cristal y flash. Pide
  `firmware_upload_check` con el `.kicad_sch`.
  Esperado: «subida posible por USB-Serial/JTAG». Luego cruza D+ y D-, o quita
  el cristal: falla y dice qué falta. No crea símbolos ni bibliotecas.
- [ ] **6.6 Subida desde la PCB terminada.** `firmware_upload_check` con el
  `.kicad_pcb` del mismo proyecto, ya ruteado y con las zonas rellenas.
  Esperado: sube por el conector o por los pads de prueba. Borra una pista de
  D+ y repite: falla y lista los pads que quedaron separados. Esto confirma
  cómo guarda KiCad 10.0.9 las redes en el `.kicad_pcb` (por nombre o por
  número).
- [ ] **6.7 Pines en el simulador.** `firmware_run` del blink con el esquema.
  Esperado: el GPIO del LED cambia en la red correcta del esquema y la señal
  llega al simulador (VCD u osciloscopio). Corre en `qemu_gpio` si la
  `libqemu` de lcgamboa está compilada; si no, en `host`.
- [ ] **6.8 Pines de arranque y JTAG** del ESP32-S31 y del P4.
- [ ] **6.9 Página del ESP32 desde la PC.** Solo ESP32 o ESP32-C3, con la
  `libqemu` compilada con `firmware/qemu-patches/0001-esp32-wifi-router-wpa2.patch`.
  «Crea un proyecto webctl para esp32c3 con SSID MiCasa, clave clave-secreta e
  IP 192.168.1.50» y luego `firmware_live_start`.
  Esperado: estado «conectado», IP 192.168.1.50 y una URL. Sin alias, la URL
  es 127.0.0.1 con otro puerto: ábrela en el navegador. Los botones Encender y
  Apagar cambian el LED, y `firmware_live_status` muestra GPIO2 en 1 y en 0.
- [ ] **6.10 Misma IP en Windows.** `firmware_network_plan` muestra los
  comandos del alias. Instala el adaptador «Microsoft KM-TEST Loopback
  Adapter», llámalo Loopback y corre el `netsh` que muestra en PowerShell como
  administrador. Después repite 6.9.
  Esperado: http://192.168.1.50/ abre la página y los botones funcionan. El
  comando `remove` quita el alias. Usa una IP que no tenga ningún equipo de tu
  red. No se ha probado todavía en Windows.
- [ ] **6.11 Misma IP en macOS** (si tienes una Mac). Corre el
  `sudo ifconfig lo0 alias ...` que muestra y repite 6.9.
  Esperado: igual que 6.10; el alias se va al reiniciar. No se ha probado
  todavía en macOS.
- [ ] **6.12 Clave equivocada.** `firmware_live_start` con `router.password`
  distinta de la del código.
  Esperado: estado «contraseña rechazada» y ninguna IP.
- [ ] **6.13 Apagar.** `firmware_live_stop`.
  Esperado: QEMU se cierra y el puerto queda libre.
- [ ] **6.14 ESP32 como punto de acceso.** Un sketch con `WiFi.softAP` (o
  ESP-IDF con `WIFI_MODE_AP`) en `firmware_live_start`.
  Esperado: hoy solo se emula el modo estación, así que la extensión dice que
  el modo punto de acceso todavía no está y no deja la placa a medias. Anota
  qué mensaje sale.
- [ ] **6.15 Desde el teléfono.** Repite 6.9 con `share` = `lan` y abre la URL
  desde un teléfono en la misma red Wi-Fi que la PC.
  Esperado: abre la página; Windows puede pedir permiso de red solo en este
  caso.

## 7. Windows y sistema

- [ ] **7.1 Rutas con espacios y acentos** (por ejemplo `Documentos\Proyectos\Placa ñ`).
  Esperado: todo funciona igual.
- [ ] **7.2 Cerrar y reabrir.** Cierra KiCad con el chat abierto y vuelve a
  abrirlo.
  Esperado: el chat abre de nuevo con un token nuevo; la dirección vieja ya
  no funciona.
- [ ] **7.3 Firewall.** Al abrir el chat.
  Esperado: Windows no pide permiso de red (el servidor solo escucha en
  127.0.0.1).

## 8. Módulos acoplados (PR #10)

Usa un proyecto de prueba con una hoja raíz y una PCB con contorno.

- [ ] **8.1 Hoja del módulo.** En el chat: «acopla el ESC de ejemplo»
  (`module_add_to_schematic` con el ejemplo de `module_schema`).
  Esperado: KiCad abre el esquema sin avisos; aparece el bloque
  «ESC 4 en 1 de ejemplo» con un pin por señal y, al entrar, los conectores,
  los agujeros y la tierra. Inspeccionar > ERC no da errores de esa hoja.
- [ ] **8.2 Esquema abierto.** Repite 8.1 con el esquema abierto en KiCad.
  Esperado: se niega y pide cerrarlo; no cambia nada.
- [ ] **8.3 Pasar a la PCB.** F8 en el editor de PCB.
  Esperado: entran el conector JST, el zócalo 2x4 y los agujeros, con las huellas
  de las bibliotecas de KiCad 10.
- [ ] **8.4 Colocar arriba.** `module_place_on_pcb` en (100, 80) con giro 30°.
  Esperado: las piezas quedan agrupadas, el contorno sale en serigrafía y Fab,
  y la verificación da 0,000 mm. Mide con la regla de KiCad dos agujeros
  vecinos: 30,5 mm entre centros en el ejemplo.
- [ ] **8.5 Colocar abajo.** La misma llamada con `side` = `bottom`.
  Esperado: las piezas pasan a la cara de abajo, espejadas, y los agujeros
  siguen en el mismo sitio que en la vista de abajo del módulo.
- [ ] **8.6 Visor 3D.** Ver > Visor 3D.
  Esperado: se ve la caja del módulo encima (o debajo) de la placa, a
  8,5 mm, la altura del zócalo del ejemplo.
- [ ] **8.7 Agujeros.** Propiedades de un agujero M3.
  Esperado: 3,30 mm, como dijo la herramienta (tolerancias de JLCPCB).
- [ ] **8.8 Simulación.** Simula la hoja raíz con el módulo y una batería de
  16 V en VBAT.
  Esperado: el simulador encuentra `kicad-ai-modulos.lib`; unos 30 mA de
  consumo en reposo y 5 V en BEC5V.
- [ ] **8.9 BOM.** Exporta la BOM para JLCPCB.
  Esperado: salen el zócalo y el conector JST; los agujeros no.
- [ ] **8.10 Pestaña Módulos.** En el editor de PCB de KiCad AI, con el servidor
  de API activado (Preferencias > Plugins), abre la pestaña Módulos, elige el
  ESC, pon el centro, el giro y la cara, y pulsa «Colocar en la placa».
  Esperado: las piezas quedan agrupadas bajo el módulo; al guardar y pulsar
  «Volver a revisar» el estado pasa a «Encaja». Mueve un agujero, guarda y
  revisa: el estado pasa a «Se movió algo». Ctrl+Z dos veces deja la placa
  como estaba.

## 9. Auditoría de la placa

- [ ] **9.1 Panel Problemas.** Abre una placa con zonas rellenas y pulsa revisar.
  Esperado: aparecen avisos de auditoría con su límite y su fuente; al pulsar uno,
  el editor va a esas coordenadas.
- [ ] **9.2 Asistente.** Pide «audita esta placa».
  Esperado: usa `audit_board`, separa norma, fábrica, práctica y estilo, y dice qué
  filas quedan pendientes de una persona.
- [ ] **9.3 Carcasa.** Pide «dame los datos para la carcasa».
  Esperado: mide con la regla de KiCad los tres puntos de control y coinciden.
