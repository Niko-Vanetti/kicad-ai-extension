# Generador de ondas con ESP32

El programa lee MODO (GPIO4). Con 0 saca una onda cuadrada por el DAC (GPIO25); con 1, una
triangular.

1. Abre `generador.kicad_pro` en KiCad AI y entra al esquema.
2. En el panel de abajo, pestaña Simulador, pulsa **Simular**. El programa de `firmware/` se compila
   solo; la primera vez baja el compilador Zig (unos 100 MB).
3. Pulsa **SW1** bajo la pantalla y mira cómo cambia la onda sin parar.
