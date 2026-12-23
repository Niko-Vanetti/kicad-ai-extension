# Generador de ondas (ESP32)

Ejemplo del ESP32 vivo de KiCad AI: el firmware corre a la par del circuito y la onda cambia al
momento cuando cambias la entrada.

| Pin | Uso |
|---|---|
| GPIO4 | Interruptor a 3,3 V (pull-down interno). En 1, onda **triangular**; en 0, **cuadrada**. |
| GPIO34 (ADC1, canal 6) | Cursor de un potenciómetro entre 0 y 3,3 V: frecuencia de 50 a 500 Hz. |
| GPIO25 (DAC, canal 0) | Salida de la onda, de 0 a 3,3 V, con una muestra cada 100 µs. |

Usa interrupción de GPIO, una cola de FreeRTOS, `esp_timer` periódico, ADC de un disparo con
calibración y DAC de un disparo. Compila con ESP-IDF v6.1 (`idf.py set-target esp32 build`) y
con el simulador propio de KiCad AI.

En el simulador, `tests/test_generador.py` comprueba las tres cosas: cuadrada con la entrada en
0, triangular con la entrada en 1 y la frecuencia que marca el ADC.
