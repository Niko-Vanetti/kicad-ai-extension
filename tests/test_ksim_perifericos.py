"""Periféricos del simulador propio: FreeRTOS, esp_timer, gptimer, ADC y temporizadores de Arduino."""

from __future__ import annotations

import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware import zigcc  # noqa: E402

from firmware.backends.base import SimRun, SimulationError  # noqa: E402
from firmware.backends.host import HostBackend  # noqa: E402
from firmware.targets import get_target  # noqa: E402
from firmware.toolchain import detect_tools  # noqa: E402

# Con gcc o clang, o con el Zig que el simulador baja la primera vez (Windows).
HAS_CC = bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++"))) or zigcc.installed_zig() is not None


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
class PerifericosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ksimper-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def run_idf(self, code: str, target="esp32", ms=20, stimulus=None):
        self.n += 1
        proj = self.tmp / f"p{self.n}"
        (proj / "main").mkdir(parents=True)
        (proj / "main" / "main.c").write_text(textwrap.dedent(code), encoding="utf-8")
        return self._run(proj, target, ms, stimulus)

    def run_ino(self, code: str, target="esp32", ms=20, stimulus=None):
        self.n += 1
        proj = self.tmp / f"s{self.n}"
        proj.mkdir()
        (proj / f"s{self.n}.ino").write_text(textwrap.dedent(code), encoding="utf-8")
        return self._run(proj, target, ms, stimulus)

    def _run(self, proj, target, ms, stimulus):
        sim = SimRun(target=get_target(target), workdir=proj / "w", project=proj, timeout_ms=ms,
                     stimulus=stimulus or [])
        return HostBackend(wall_timeout_s=30).run(sim, detect_tools())

    def lines(self, result, prefix):
        return [line for line in result.serial if line.startswith(prefix)]

    def test_queue_from_a_gpio_interrupt_semaphore_mutex_and_event_group(self):
        r = self.run_idf("""
            #include <stdio.h>
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            #include "freertos/queue.h"
            #include "freertos/semphr.h"
            #include "freertos/event_groups.h"
            #include "driver/gpio.h"
            static QueueHandle_t q;
            static SemaphoreHandle_t sem, mtx;
            static EventGroupHandle_t eg;
            static void IRAM_ATTR isr(void *arg) {
                int lvl = gpio_get_level(4); BaseType_t w = pdFALSE;
                xQueueSendFromISR(q, &lvl, &w);
                portYIELD_FROM_ISR(w);
            }
            static void worker(void *arg) {
                int v;
                while (xQueueReceive(q, &v, portMAX_DELAY)) {
                    printf("cola %d t=%lld\\n", v, (long long)(xTaskGetTickCount()));
                    if (v == 0) break;
                }
                xSemaphoreGive(sem);
                xEventGroupSetBits(eg, 1);
                vTaskDelay(2);
                xEventGroupSetBits(eg, 2);
                vTaskDelete(NULL);
            }
            void app_main(void) {
                q = xQueueCreate(4, sizeof(int));
                sem = xSemaphoreCreateBinary();
                mtx = xSemaphoreCreateMutex();
                eg = xEventGroupCreate();
                gpio_config_t c = {.pin_bit_mask = 1ULL << 4, .mode = GPIO_MODE_INPUT,
                                   .intr_type = GPIO_INTR_ANYEDGE};
                gpio_config(&c);
                gpio_install_isr_service(0);
                gpio_isr_handler_add(4, isr, NULL);
                xTaskCreate(worker, "w", 4096, NULL, 5, NULL);
                printf("espera corta %d\\n", xSemaphoreTake(sem, 1));
                printf("semaforo %d\\n", xSemaphoreTake(sem, portMAX_DELAY));
                int m1 = xSemaphoreTake(mtx, 0), m2 = xSemaphoreTake(mtx, 0);
                printf("mutex %d %d\\n", m1, m2);
                printf("mutex suelto %d\\n", xSemaphoreGive(mtx));
                EventBits_t b = xEventGroupWaitBits(eg, 3, pdTRUE, pdTRUE, pdMS_TO_TICKS(100));
                printf("bits %u en %u\\n", (unsigned)b, (unsigned)xTaskGetTickCount());
            }
        """, ms=200, stimulus=[(15000, "D", 4, 1), (35000, "D", 4, 0)])
        self.assertEqual(r.exit_code, 0, r.serial)
        self.assertEqual(self.lines(r, "cola"), ["cola 1 t=1", "cola 0 t=3"])
        self.assertIn("espera corta 0", r.serial)
        self.assertIn("semaforo 1", r.serial)
        self.assertIn("mutex 1 0", r.serial)
        self.assertIn("mutex suelto 1", r.serial)
        self.assertIn("bits 3 en 5", r.serial)

    def test_task_notifications_from_an_esp_timer(self):
        r = self.run_idf("""
            #include <stdio.h>
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            #include "esp_timer.h"
            static TaskHandle_t main_task;
            static int ticks;
            static void tick(void *arg) { ticks++; xTaskNotifyGive(main_task); }
            static void once(void *arg) { printf("una vez en %lld us\\n", esp_timer_get_time()); }
            void app_main(void) {
                main_task = xTaskGetCurrentTaskHandle();
                esp_timer_handle_t p, o;
                esp_timer_create_args_t a = {.callback = tick, .name = "p"};
                esp_timer_create_args_t b = {.callback = once, .name = "o"};
                ESP_ERROR_CHECK(esp_timer_create(&a, &p));
                ESP_ERROR_CHECK(esp_timer_create(&b, &o));
                ESP_ERROR_CHECK(esp_timer_start_periodic(p, 1000));
                ESP_ERROR_CHECK(esp_timer_start_once(o, 2500));
                printf("otra vez %d\\n", esp_timer_start_periodic(p, 1000) == ESP_ERR_INVALID_STATE);
                int got = 0;
                while (got < 10) got += ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
                esp_timer_stop(p);
                printf("avisos %d a los %lld us\\n", ticks, esp_timer_get_time());
                vTaskDelay(2);
                printf("parado %d\\n", ticks);
            }
        """, ms=100)
        self.assertEqual(r.exit_code, 0, r.serial)
        self.assertIn("una vez en 2500 us", r.serial)
        self.assertIn("otra vez 1", r.serial)
        self.assertIn("avisos 10 a los 10000 us", r.serial)
        self.assertIn("parado 10", r.serial)

    def test_gptimer_alarm_with_auto_reload_runs_as_an_interrupt(self):
        r = self.run_idf("""
            #include <stdio.h>
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            #include "driver/gptimer.h"
            static volatile int hits;
            static bool IRAM_ATTR on_alarm(gptimer_handle_t t, const gptimer_alarm_event_data_t *e,
                                           void *ctx) { hits++; return false; }
            void app_main(void) {
                gptimer_handle_t t;
                gptimer_config_t c = {.clk_src = GPTIMER_CLK_SRC_DEFAULT,
                                      .direction = GPTIMER_COUNT_UP, .resolution_hz = 1000000};
                ESP_ERROR_CHECK(gptimer_new_timer(&c, &t));
                gptimer_event_callbacks_t cbs = {.on_alarm = on_alarm};
                ESP_ERROR_CHECK(gptimer_register_event_callbacks(t, &cbs, NULL));
                gptimer_alarm_config_t a = {.alarm_count = 500, .reload_count = 0,
                                            .flags.auto_reload_on_alarm = 1};
                ESP_ERROR_CHECK(gptimer_set_alarm_action(t, &a));
                ESP_ERROR_CHECK(gptimer_enable(t));
                ESP_ERROR_CHECK(gptimer_start(t));
                vTaskDelay(pdMS_TO_TICKS(10));
                uint64_t count;
                gptimer_get_raw_count(t, &count);
                printf("alarmas %d cuenta %llu\\n", hits, (unsigned long long)count);
            }
        """, ms=100)
        self.assertEqual(r.exit_code, 0, r.serial)
        self.assertIn("alarmas 20 cuenta 0", r.serial)

    def test_adc_follows_the_espressif_formula(self):
        r = self.run_idf("""
            #include <stdio.h>
            #include "esp_adc/adc_oneshot.h"
            #include "esp_adc/adc_cali.h"
            #include "esp_adc/adc_cali_scheme.h"
            void app_main(void) {
                adc_unit_t unit; adc_channel_t ch;
                ESP_ERROR_CHECK(adc_oneshot_io_to_channel(34, &unit, &ch));
                printf("gpio34 unidad %d canal %d\\n", (int)unit + 1, (int)ch);
                adc_oneshot_unit_handle_t u;
                adc_oneshot_unit_init_cfg_t ic = {.unit_id = ADC_UNIT_1};
                ESP_ERROR_CHECK(adc_oneshot_new_unit(&ic, &u));
                adc_oneshot_chan_cfg_t cc = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
                ESP_ERROR_CHECK(adc_oneshot_config_channel(u, ch, &cc));
                int raw; ESP_ERROR_CHECK(adc_oneshot_read(u, ch, &raw));
                adc_cali_handle_t cal;
                adc_cali_line_fitting_config_t lc = {.unit_id = ADC_UNIT_1, .atten = ADC_ATTEN_DB_12,
                                                     .bitwidth = ADC_BITWIDTH_DEFAULT};
                ESP_ERROR_CHECK(adc_cali_create_scheme_line_fitting(&lc, &cal));
                int mv; adc_cali_raw_to_voltage(cal, raw, &mv);
                printf("12dB %d %d mV\\n", raw, mv);
                cc.atten = ADC_ATTEN_DB_0;
                adc_oneshot_config_channel(u, ch, &cc);
                adc_oneshot_read(u, ch, &raw);
                printf("0dB %d\\n", raw);
            }
        """, stimulus=[(0, "V", 34, 1650), (0, "V", 35, 500)])
        self.assertEqual(r.exit_code, 0, r.serial)
        self.assertIn("gpio34 unidad 1 canal 6", r.serial)
        # 1650 mV × 0,25 / 1100 mV × 4095 = 1535,6
        self.assertIn("12dB 1536 1650 mV", r.serial)
        # A 0 dB el fondo es 1100 mV: 1650 mV satura.
        self.assertIn("0dB 4095", r.serial)
        # Sin default_vref, un ESP32 sin Vref en el eFuse (y QEMU) se detiene: se avisa.
        self.assertTrue(any("default_vref" in w for w in r.warnings), r.warnings)

    def test_line_fitting_with_default_vref_does_not_warn(self):
        r = self.run_idf("""
            #include "esp_adc/adc_cali_scheme.h"
            void app_main(void) {
                adc_cali_handle_t cal;
                adc_cali_line_fitting_config_t lc = {.unit_id = ADC_UNIT_1, .atten = ADC_ATTEN_DB_12,
                                                     .bitwidth = ADC_BITWIDTH_DEFAULT,
                                                     .default_vref = 1100};
                ESP_ERROR_CHECK(adc_cali_create_scheme_line_fitting(&lc, &cal));
            }
        """)
        self.assertEqual(r.exit_code, 0, r.serial)
        self.assertFalse([w for w in r.warnings if "default_vref" in w])

    def test_chips_without_curve_fitting_do_not_offer_it(self):
        with self.assertRaises(SimulationError):
            self.run_idf("""
                #include "esp_adc/adc_cali_scheme.h"
                void app_main(void) { adc_cali_create_scheme_curve_fitting(0, 0); }
            """)

    def test_arduino_adc_and_hardware_timer(self):
        r = self.run_ino("""
            hw_timer_t *t1, *t2;
            volatile int a, b;
            void IRAM_ATTR on1() { a++; }
            void IRAM_ATTR on2() { b++; }
            void setup() {
              Serial.begin(115200);
              Serial.printf("adc %d %u mV\\n", analogRead(34), analogReadMilliVolts(34));
              analogReadResolution(10);
              Serial.printf("adc10 %d\\n", analogRead(34));
              analogSetPinAttenuation(34, ADC_6db);
              analogReadResolution(12);
              Serial.printf("adc6 %d\\n", analogRead(34));
              t1 = timerBegin(1000000);
              timerAttachInterrupt(t1, on1);
              timerAlarm(t1, 1000, true, 0);
              t2 = timerBegin(1000000);
              timerAttachInterrupt(t2, on2);
              timerAlarm(t2, 1000, true, 3);
              delay(10);
              Serial.printf("timers %d %d\\n", a, b);
            }
            void loop() { delay(1000); }
        """, ms=50, stimulus=[(0, "V", 34, 1650)])
        self.assertIn("adc 1536 1650 mV", r.serial)
        self.assertIn("adc10 384", r.serial)
        # 6 dB: fondo 2200 mV; 1650 / 2200 × 4095 = 3071
        self.assertIn("adc6 3071", r.serial)
        self.assertIn("timers 10 3", r.serial)


if __name__ == "__main__":
    unittest.main()
