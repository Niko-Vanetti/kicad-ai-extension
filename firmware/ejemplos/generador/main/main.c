/* Generador de ondas para ESP32 (ESP-IDF v6.1).
 *
 * - GPIO4 (entrada con pull-down): en 1 sale una onda triangular, en 0 una
 *   cuadrada. Cada cambio llega por una interrupción y una cola.
 * - GPIO34 (ADC1, canal 6): un potenciómetro entre 0 y 3,3 V elige la
 *   frecuencia, de 50 Hz a 500 Hz.
 * - GPIO25 (DAC, canal 0): la onda, de 0 a 3,3 V, con una muestra cada 100 µs
 *   desde un esp_timer periódico.
 *
 * Corre igual en el chip y en el ESP32 vivo de KiCad AI (firmware/live_mcu.py).
 */
#include <stdatomic.h>
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "driver/gpio.h"
#include "driver/dac_oneshot.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_timer.h"

#define PIN_MODO 4
#define PIN_FRECUENCIA 34
#define PASO_US 100
#define F_MIN_HZ 50
#define F_MAX_HZ 500
#define VDD_MV 3300

static dac_oneshot_handle_t dac;
static QueueHandle_t cambios;
static atomic_int triangular;
static atomic_int frecuencia_hz = F_MIN_HZ;
static double fase;

static void IRAM_ATTR al_cambiar_modo(void *arg) {
    int nivel = gpio_get_level(PIN_MODO);
    atomic_store(&triangular, nivel);
    BaseType_t despertar = pdFALSE;
    xQueueSendFromISR(cambios, &nivel, &despertar);
    portYIELD_FROM_ISR(despertar);
}

static void muestra(void *arg) {
    fase += atomic_load(&frecuencia_hz) * (PASO_US / 1e6);
    if (fase >= 1.0) fase -= 1.0;
    double v = atomic_load(&triangular) ? (fase < 0.5 ? 2 * fase : 2 * (1 - fase))
                                        : (fase < 0.5 ? 1.0 : 0.0);
    dac_oneshot_output_voltage(dac, (uint8_t)(v * 255 + 0.5));
}

static void avisos(void *arg) {
    int nivel;
    while (xQueueReceive(cambios, &nivel, portMAX_DELAY))
        printf("Modo: %s\n", nivel ? "triangular" : "cuadrada");
}

static adc_cali_handle_t calibracion(adc_unit_t unidad, adc_channel_t canal) {
    adc_cali_handle_t cal = NULL;
#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
    adc_cali_curve_fitting_config_t c = {.unit_id = unidad, .chan = canal,
                                         .atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
    ESP_ERROR_CHECK(adc_cali_create_scheme_curve_fitting(&c, &cal));
#elif ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED
    adc_cali_line_fitting_config_t c = {.unit_id = unidad, .atten = ADC_ATTEN_DB_12,
                                        .bitwidth = ADC_BITWIDTH_DEFAULT,
#if CONFIG_IDF_TARGET_ESP32
                                        /* Si el eFuse no trae la Vref medida (chips antiguos y
                                         * QEMU), ESP-IDF usa esta; sin ella, la calibración falla. */
                                        .default_vref = 1100,
#endif
                                        };
    ESP_ERROR_CHECK(adc_cali_create_scheme_line_fitting(&c, &cal));
#endif
    return cal;
}

void app_main(void) {
    cambios = xQueueCreate(8, sizeof(int));

    dac_oneshot_config_t dac_cfg = {.chan_id = DAC_CHAN_0};      /* GPIO25 */
    ESP_ERROR_CHECK(dac_oneshot_new_channel(&dac_cfg, &dac));

    gpio_config_t modo = {.pin_bit_mask = 1ULL << PIN_MODO, .mode = GPIO_MODE_INPUT,
                          .pull_down_en = GPIO_PULLDOWN_ENABLE, .intr_type = GPIO_INTR_ANYEDGE};
    ESP_ERROR_CHECK(gpio_config(&modo));
    ESP_ERROR_CHECK(gpio_install_isr_service(0));
    ESP_ERROR_CHECK(gpio_isr_handler_add(PIN_MODO, al_cambiar_modo, NULL));
    atomic_store(&triangular, gpio_get_level(PIN_MODO));
    printf("Modo: %s\n", atomic_load(&triangular) ? "triangular" : "cuadrada");
    xTaskCreate(avisos, "avisos", 2048, NULL, 5, NULL);

    adc_unit_t unidad;
    adc_channel_t canal;
    ESP_ERROR_CHECK(adc_oneshot_io_to_channel(PIN_FRECUENCIA, &unidad, &canal));
    adc_oneshot_unit_handle_t adc;
    adc_oneshot_unit_init_cfg_t adc_cfg = {.unit_id = unidad};
    ESP_ERROR_CHECK(adc_oneshot_new_unit(&adc_cfg, &adc));
    adc_oneshot_chan_cfg_t canal_cfg = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
    ESP_ERROR_CHECK(adc_oneshot_config_channel(adc, canal, &canal_cfg));
    adc_cali_handle_t cal = calibracion(unidad, canal);

    esp_timer_handle_t reloj;
    esp_timer_create_args_t reloj_cfg = {.callback = muestra, .name = "onda"};
    ESP_ERROR_CHECK(esp_timer_create(&reloj_cfg, &reloj));
    ESP_ERROR_CHECK(esp_timer_start_periodic(reloj, PASO_US));

    int ultima = -1;
    for (;;) {
        int crudo, mv;
        ESP_ERROR_CHECK(adc_oneshot_read(adc, canal, &crudo));
        ESP_ERROR_CHECK(adc_cali_raw_to_voltage(cal, crudo, &mv));
        if (mv > VDD_MV) mv = VDD_MV;
        int f = F_MIN_HZ + mv * (F_MAX_HZ - F_MIN_HZ) / VDD_MV;
        atomic_store(&frecuencia_hz, f);
        if (ultima < 0 || f > ultima + 5 || f < ultima - 5) {
            printf("Frecuencia: %d Hz\n", f);
            ultima = f;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
