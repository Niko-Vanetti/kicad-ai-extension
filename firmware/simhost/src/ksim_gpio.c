/* Modelo de GPIO: dirección, nivel, pull-up/down, interrupciones y entradas
 * que llegan del estímulo (o, más adelante, del simulador del circuito). */
#include <stdio.h>
#include "ksim.h"
#include "ksim_spi.h"
#include "ksim_target.h"
#include "driver/gpio.h"

#define NPINS 64

typedef struct {
    int configured, out_en, in_en, od, pull_up, pull_down;
    int out_level, ext_level;     /* ext_level: -1 sin estímulo */
    int last_reported;            /* último nivel escrito en eventos, -1 nada */
    gpio_int_type_t intr;
    int intr_enabled;
    gpio_isr_t isr;
    void *isr_arg;
    int analog;                   /* valor crudo de 12 bits del estímulo, -1 nada */
    int mv;                       /* tensión que llega del circuito en mV, -1 nada */
    int last_pull;                /* último pull publicado: -1 nada, 0..3 */
    int warned_float;
} pin_t;

static pin_t pins[NPINS];
static int isr_service;
static int inited;

static void init(void) {
    if (inited) return;
    inited = 1;
    for (int i = 0; i < NPINS; i++) {
        pins[i].ext_level = -1;
        pins[i].last_reported = -1;
        pins[i].analog = -1;
        pins[i].mv = -1;
        pins[i].last_pull = -1;
    }
}

int ksim_gpio_is_valid(int gpio) {
    return gpio >= 0 && gpio < NPINS && ((KSIM_VALID_MASK >> gpio) & 1ULL);
}

int ksim_gpio_is_output(int gpio) {
    return gpio >= 0 && gpio < NPINS && ((KSIM_OUTPUT_MASK >> gpio) & 1ULL);
}

static int check(int gpio, const char *fn) {
    init();
    if (!ksim_gpio_is_valid(gpio)) {
        printf("E (%u) gpio: %s(%d): GPIO no existe en %s\n",
               (unsigned)(ksim_now_ns() / 1000000), fn, gpio, KSIM_TARGET_NAME);
        ksim_warn("%s: GPIO%d no existe en %s", fn, gpio, KSIM_TARGET_NAME);
        return 0;
    }
    if ((KSIM_FLASH_MASK >> gpio) & 1ULL)
        ksim_warn("%s: GPIO%d está conectado a la flash del chip", fn, gpio);
    return 1;
}

/* Nivel que ve el propio pin (lo que leería gpio_get_level con la entrada activa). */
static int pad_level(pin_t *p, int gpio) {
    if (p->ext_level >= 0) return p->ext_level;
    if (p->out_en && !(p->od && p->out_level)) return p->out_level;
    if (p->pull_up) return 1;
    if (p->pull_down) return 0;
    if (!p->warned_float) {
        p->warned_float = 1;
        ksim_warn("GPIO%d se lee sin pull-up, pull-down ni señal: nivel flotante", gpio);
    }
    return 0;
}

static void report(int gpio) {
    pin_t *p = &pins[gpio];
    int driven = p->out_en && !(p->od && p->out_level);
    int lvl = driven ? p->out_level : (p->ext_level >= 0 ? p->ext_level : -1);
    if (lvl < 0 && (p->pull_up || p->pull_down)) lvl = p->pull_up;
    if (lvl >= 0 && lvl != p->last_reported) {
        p->last_reported = lvl;
        ksim_event("pin %d %d", gpio, lvl);
        if (driven) ksim_spi_pin(gpio, lvl);
    }
}

/* Las resistencias internas cambian el circuito (un botón a tierra con
 * pull-up), así que también se publican. */
static void report_pull(int gpio) {
    static const char *names[] = {"none", "up", "down", "both"};
    pin_t *p = &pins[gpio];
    int code = (p->pull_up ? 1 : 0) | (p->pull_down ? 2 : 0);
    if (code != p->last_pull) {
        p->last_pull = code;
        ksim_event("pull %d %s", gpio, names[code]);
    }
}

static void report_dir(int gpio) {
    pin_t *p = &pins[gpio];
    const char *m = !p->out_en ? (p->in_en ? "in" : "off")
                   : p->od ? "od" : p->in_en ? "io" : "out";
    ksim_event("dir %d %s", gpio, m);
}

static void fire_isr(int gpio, int old, int new_) {
    pin_t *p = &pins[gpio];
    if (!p->isr || !p->intr_enabled || !isr_service) return;
    int hit = 0;
    switch (p->intr) {
    case GPIO_INTR_POSEDGE: hit = !old && new_; break;
    case GPIO_INTR_NEGEDGE: hit = old && !new_; break;
    case GPIO_INTR_ANYEDGE: hit = old != new_; break;
    case GPIO_INTR_LOW_LEVEL: hit = !new_; break;
    case GPIO_INTR_HIGH_LEVEL: hit = new_; break;
    default: break;
    }
    if (hit) {
        ksim_in_isr++;
        p->isr(p->isr_arg);
        ksim_in_isr--;
    }
}

static uint64_t owned;          /* entradas que maneja un modelo (la IRQ de un nRF24), no el circuito */

static void apply_input(int gpio, int level) {
    pin_t *p = &pins[gpio];
    int old = pad_level(p, gpio);
    p->ext_level = level;
    if (p->out_en && !p->od && p->out_level != level)
        ksim_warn("GPIO%d sale en %d y el circuito lo fuerza a %d: cortocircuito", gpio,
                  p->out_level, level);
    report(gpio);
    fire_isr(gpio, old, pad_level(p, gpio));
}

void ksim_gpio_apply_input(int gpio, int level) {
    init();
    if (gpio < 0 || gpio >= NPINS || (owned >> gpio & 1)) return;
    apply_input(gpio, level);
}

void ksim_gpio_own_input(int gpio, int level) {
    init();
    if (gpio < 0 || gpio >= NPINS) return;
    owned |= 1ULL << gpio;
    if (pins[gpio].ext_level < 0) pins[gpio].ext_level = level;
    apply_input(gpio, level);
}

void ksim_gpio_set_analog(int gpio, int value) {
    init();
    if (gpio >= 0 && gpio < NPINS) pins[gpio].analog = value;
}

void ksim_gpio_set_mv(int gpio, int mv) {
    init();
    if (gpio >= 0 && gpio < NPINS) pins[gpio].mv = mv < 0 ? 0 : mv;
}

int ksim_gpio_mv(int gpio) {
    init();
    return (gpio >= 0 && gpio < NPINS) ? pins[gpio].mv : -1;
}

int ksim_analog_input(int gpio) {
    init();
    return (gpio >= 0 && gpio < NPINS) ? pins[gpio].analog : -1;
}

static void apply_mode(int gpio, gpio_mode_t mode) {
    pin_t *p = &pins[gpio];
    p->configured = 1;
    p->in_en = (mode & GPIO_MODE_INPUT) != 0;
    p->out_en = (mode & GPIO_MODE_OUTPUT) != 0;
    p->od = (mode & 4) != 0;
    report_dir(gpio);
    report(gpio);
}

esp_err_t gpio_set_direction(gpio_num_t gpio, gpio_mode_t mode) {
    if (!check(gpio, "gpio_set_direction")) return ESP_ERR_INVALID_ARG;
    if ((mode & GPIO_MODE_OUTPUT) && !ksim_gpio_is_output(gpio)) {
        ksim_warn("gpio_set_direction: GPIO%d es solo de entrada en %s", gpio, KSIM_TARGET_NAME);
        return ESP_ERR_INVALID_ARG;
    }
    apply_mode(gpio, mode);
    return ESP_OK;
}

esp_err_t gpio_config(const gpio_config_t *cfg) {
    init();
    if (!cfg || !cfg->pin_bit_mask) return ESP_ERR_INVALID_ARG;
    for (int g = 0; g < NPINS; g++) {
        if (!((cfg->pin_bit_mask >> g) & 1ULL)) continue;
        if (!check(g, "gpio_config")) return ESP_ERR_INVALID_ARG;
        if ((cfg->mode & GPIO_MODE_OUTPUT) && !ksim_gpio_is_output(g)) {
            ksim_warn("gpio_config: GPIO%d es solo de entrada en %s", g, KSIM_TARGET_NAME);
            return ESP_ERR_INVALID_ARG;
        }
        pins[g].pull_up = cfg->pull_up_en;
        pins[g].pull_down = cfg->pull_down_en;
        pins[g].intr = cfg->intr_type;
        pins[g].intr_enabled = cfg->intr_type != GPIO_INTR_DISABLE;
        apply_mode(g, cfg->mode);
        report_pull(g);
    }
    return ESP_OK;
}

esp_err_t gpio_reset_pin(gpio_num_t gpio) {
    if (!check(gpio, "gpio_reset_pin")) return ESP_ERR_INVALID_ARG;
    pin_t *p = &pins[gpio];
    int ext = p->ext_level, an = p->analog, mv = p->mv, lp = p->last_pull;
    *p = (pin_t){0};
    p->ext_level = ext;
    p->analog = an;
    p->mv = mv;
    p->last_pull = lp;
    p->last_reported = -1;
    p->pull_up = 1;               /* ESP-IDF deja el pin como entrada con pull-up */
    p->in_en = 1;
    report_dir(gpio);
    report_pull(gpio);
    report(gpio);
    return ESP_OK;
}

esp_err_t gpio_set_level(gpio_num_t gpio, uint32_t level) {
    if (!check(gpio, "gpio_set_level")) return ESP_ERR_INVALID_ARG;
    pin_t *p = &pins[gpio];
    p->out_level = level ? 1 : 0;
    if (p->out_en) report(gpio);
    return ESP_OK;
}

int gpio_get_level(gpio_num_t gpio) {
    if (!check(gpio, "gpio_get_level")) return 0;
    pin_t *p = &pins[gpio];
    if (!p->in_en && p->configured) return 0;   /* entrada apagada: el chip lee 0 */
    return pad_level(p, gpio);
}

static esp_err_t set_pull(gpio_num_t gpio, int up, int down) {
    if (!check(gpio, "gpio_set_pull_mode")) return ESP_ERR_INVALID_ARG;
    pins[gpio].pull_up = up;
    pins[gpio].pull_down = down;
    report_pull(gpio);
    report(gpio);
    return ESP_OK;
}

esp_err_t gpio_set_pull_mode(gpio_num_t gpio, gpio_pull_mode_t pull) {
    return set_pull(gpio, pull == GPIO_PULLUP_ONLY || pull == GPIO_PULLUP_PULLDOWN,
                    pull == GPIO_PULLDOWN_ONLY || pull == GPIO_PULLUP_PULLDOWN);
}
esp_err_t gpio_pullup_en(gpio_num_t g) { return set_pull(g, 1, pins[g < 0 ? 0 : g].pull_down); }
esp_err_t gpio_pullup_dis(gpio_num_t g) { return set_pull(g, 0, pins[g < 0 ? 0 : g].pull_down); }
esp_err_t gpio_pulldown_en(gpio_num_t g) { return set_pull(g, pins[g < 0 ? 0 : g].pull_up, 1); }
esp_err_t gpio_pulldown_dis(gpio_num_t g) { return set_pull(g, pins[g < 0 ? 0 : g].pull_up, 0); }

esp_err_t gpio_set_drive_capability(gpio_num_t gpio, gpio_drive_cap_t strength) {
    (void)strength;
    return check(gpio, "gpio_set_drive_capability") ? ESP_OK : ESP_ERR_INVALID_ARG;
}

esp_err_t gpio_set_intr_type(gpio_num_t gpio, gpio_int_type_t type) {
    if (!check(gpio, "gpio_set_intr_type")) return ESP_ERR_INVALID_ARG;
    pins[gpio].intr = type;
    return ESP_OK;
}

esp_err_t gpio_intr_enable(gpio_num_t gpio) {
    if (!check(gpio, "gpio_intr_enable")) return ESP_ERR_INVALID_ARG;
    pins[gpio].intr_enabled = 1;
    return ESP_OK;
}

esp_err_t gpio_intr_disable(gpio_num_t gpio) {
    if (!check(gpio, "gpio_intr_disable")) return ESP_ERR_INVALID_ARG;
    pins[gpio].intr_enabled = 0;
    return ESP_OK;
}

esp_err_t gpio_install_isr_service(int flags) {
    (void)flags;
    if (isr_service) return ESP_ERR_INVALID_STATE;
    isr_service = 1;
    return ESP_OK;
}

void gpio_uninstall_isr_service(void) { isr_service = 0; }

esp_err_t gpio_isr_handler_add(gpio_num_t gpio, gpio_isr_t handler, void *args) {
    if (!check(gpio, "gpio_isr_handler_add")) return ESP_ERR_INVALID_ARG;
    if (!isr_service) return ESP_ERR_INVALID_STATE;
    pins[gpio].isr = handler;
    pins[gpio].isr_arg = args;
    return ESP_OK;
}

esp_err_t gpio_isr_handler_remove(gpio_num_t gpio) {
    if (!check(gpio, "gpio_isr_handler_remove")) return ESP_ERR_INVALID_ARG;
    pins[gpio].isr = NULL;
    return ESP_OK;
}
