# Encargo para Claude Duet (nube)

Copiar desde aquí:

---
Trabajas en **KiCad AI** (`Niko-Vanetti/kicad-ai-extension`): un KiCad 10 propio con una IA dentro, Trace PCB, que diseña, dibuja, simula y programa. Responde en español. Lee primero `README.md`, `docs/PENDIENTE.md`, `docs/relevo-pc.md` y `firmware/`.

**Tu rama es `duet-motor`**, ya creada. Trabajas solo en Python y C, sin interfaz. Otro agente trabaja a la vez en el PC en `kicad/`, `kicad_ai/draw/`, `kicad_ai/sim/`, `kicad_ai/panel_bridge.py`, `kicad_ai/agent.py` y `providers/`: no toques esos archivos. Si necesitas algo de ahí, pídelo en tu relevo.

**1. El ESP32 vivo (lo primero y lo más importante).** La persona quiere ver el circuito en movimiento, como en Circuit Wizard: el firmware corre mientras se simula, ella cambia una entrada y la salida cambia al momento. Su ejemplo: con un 1 lógico en una entrada el ESP32 saca una onda triangular; con un 0, una cuadrada; con otra condición, otra cosa. Hoy el firmware corre entero antes que el circuito y las entradas van en un archivo fijo.

Crea `firmware/live_mcu.py` con esta interfaz exacta, que es la que va a usar el simulador del PC (amplía `McuPins` de `kicad_ai/sim/firmware_link.py`):

```python
class LiveMcu:
    vdd: float                      # 3.3
    outputs: set[str]               # pines que ahora son salida: {"GPIO25", ...}
    note: str                       # con qué nivel corre y qué no cubre, en una frase
    @classmethod
    def start(cls, project: Path, target: str, workdir: Path) -> "LiveMcu": ...
    def advance(self, t: float) -> None:          # corre el firmware hasta t segundos; se llama
                                                  # con t creciente, miles de veces por segundo
    def output_voltage(self, pin: str, t: float) -> float   # 0..vdd; con DAC, el valor analógico
    def on_input(self, pin: str, t: float, volts: float) -> None   # nivel digital y ADC
    def serial(self) -> list[str]                 # lo nuevo desde la última llamada
    def warnings(self) -> list[str]
    def stop(self) -> None
```

- Hazlo sobre `firmware/simhost` (compila el código de la persona contra modelos de la API, en tiempo virtual): el programa avanza solo cuando se lo piden y recibe entradas en marcha. Protocolo por tuberías, por tramos, para no hacer un viaje por cada punto; mide cuánto tiempo simulado por segundo real da y anótalo (meta: 10 ms simulados por segundo con pasos de 10 µs, o mejor).
- Modela lo que falta y hace falta para eso, tanto con ESP-IDF como con Arduino: DAC (`dac_oneshot`, `dacWrite`), ADC (`adc_oneshot`, `analogRead`), LEDC y su PWM visto como flancos reales, `esp_timer` y temporizadores, interrupciones de GPIO, colas, semáforos y grupos de eventos de FreeRTOS. Respeta qué pines tiene cada chip: el DAC solo está en ESP32 y ESP32-S2.
- Tiene que compilar y correr en **Windows** además de Linux. En el PC no hay compilador de C: usa el paquete `ziglang` de PyPI (`python -m ziglang cc`) descargado a `~/.kicad-ai/tools` la primera vez que haga falta, con versión y sha256 fijos. En Linux compruébalo cruzando a `x86_64-windows-gnu`; correrlo en Windows lo valida el PC.
- Un firmware que nunca cede el turno o que se cae no puede colgar nada: límite de tiempo y error claro en español.
- Ejemplo completo en `firmware/ejemplos/generador/`: entrada en 1, triangular por DAC; en 0, cuadrada; y con el ADC, la frecuencia. Con pruebas de las tres ondas.

**2. QEMU en vivo con la misma interfaz,** para cuando esté `libqemu`: canal de entradas en marcha en `firmware/qemu_gpio_worker.py` y freno al ritmo del circuito con `-icount`.

**3. Rutear a la vista.** `route_suggest` da hoy una placa copiada. Añade en `kicad_ai/route/` un paso que convierta el resultado en una lista ordenada de pistas y vías (red a red, de lo crítico a lo fácil), y en `kicad_ai/live/` el que las va poniendo en la placa abierta por la API de KiCad, de pocas en pocas, cada grupo como un paso de deshacer, con pausa, parada y vuelta atrás. Pruebas con el KiCad de mentira de `kicad_ai/live/fake.py`.

**4. Revisión independiente** de `kicad_ai/draw/` en `docs/relevo-duet.md`: busca circuitos en los que el cableado una lo que no debe o deje algo suelto, con el caso que lo reproduce. No lo arregles tú.

**Reglas:** sin funciones simuladas ni a medias y sin decir que pasó algo que no ejecutaste. Lo que no salga tras dos intentos distintos se deja fuera y se anota. Datos eléctricos del datasheet o de la documentación de Espressif, con la fuente en el código. Licencias compatibles con GPL-3.0-or-later. Comentarios, textos y commits en español, un commit por función, sin `Co-Authored-By` ni menciones a IA. Todas las pruebas en verde antes de cada commit: `python -m pytest tests`.

**Entrega:** sube solo a `duet-motor`. No fusiones, no abras PR, no publiques versiones y no uses cuentas ni pagos. El repositorio es público: nada personal. Anota en `docs/relevo-duet.md`, lo más reciente arriba: qué entregas y en qué commits, qué ejecutaste y con qué resultado, fallos conocidos y «Validar en el PC». Sigue con el punto siguiente sin esperar respuesta y lee `git show origin/paginas-indice:docs/relevo-pc.md` al empezar cada punto: lo que se pida ahí va primero.
---
