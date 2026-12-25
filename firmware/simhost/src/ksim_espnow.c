/* Wi-Fi encendido y ESP-NOW (API de ESP-IDF 5.5). Lo que se envía sale al aire de la mesa y lo reciben las
 * placas que están en el mismo canal y con esa MAC, con las mismas reglas que el chip: el par tiene que
 * estar dado de alta, un envío a una sola placa espera su confirmación y uno a todas no. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "ksim_air.h"
#include "esp_wifi.h"
#include "esp_now.h"
#include "nvs_flash.h"

#define QUEUE 32                    /* envíos en espera antes de ESP_ERR_ESPNOW_NO_MEM (límite del modelo) */
#define RSSI (-45)                  /* placas en la misma mesa */
#define ANSWER_NS 20000000ULL       /* si nadie contesta en este plazo, el envío falló */

static int inited, started, now_on;
static wifi_mode_t mode = WIFI_MODE_NULL;
static uint8_t channel = 1;
static wifi_ps_type_t power_save = WIFI_PS_MIN_MODEM;
static int8_t tx_power = 80;
static uint8_t macs[2][6];
static int macs_read;

static esp_now_peer_info_t peers[ESP_NOW_MAX_TOTAL_PEER_NUM];
static int npeers, fetch_at;
static esp_now_recv_cb_t on_recv;
static esp_now_send_cb_t on_send;
static ksim_send_mac_cb_t on_send_mac;

typedef struct { int sent; unsigned id; uint64_t due_ns, from_ns; uint8_t src[6], dst[6]; } tx_t;
typedef struct { int is_rx, ok, len; uint8_t src[6], dst[6], data[ESP_NOW_MAX_DATA_LEN]; uint64_t t_ns; } job_t;
static tx_t waiting[QUEUE];
static job_t jobs[2 * QUEUE];
static int njobs, job_head;
static uint64_t free_ns;            /* el aire de esta placa queda libre */
static char kick;
static int task_on;

static const uint8_t ALL[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};

/* ---- direcciones ----------------------------------------------------------- */

static void read_macs(void) {
    if (macs_read) return;
    macs_read = 1;
    unsigned b[6] = {0x24, 0x6f, 0x28, 0x00, 0x00, 0x10};
    const char *env = getenv("KSIM_MAC");
    if (env) sscanf(env, "%x:%x:%x:%x:%x:%x", &b[0], &b[1], &b[2], &b[3], &b[4], &b[5]);
    for (int i = 0; i < 6; i++) macs[0][i] = macs[1][i] = (uint8_t)b[i];
    macs[1][5]++;                   /* el punto de acceso usa la siguiente */
}

esp_err_t esp_read_mac(uint8_t *mac, esp_mac_type_t type) {
    if (!mac) return ESP_ERR_INVALID_ARG;
    read_macs();
    memcpy(mac, macs[0], 6);
    if (type == ESP_MAC_WIFI_SOFTAP) mac[5] += 1;
    else if (type == ESP_MAC_BT) mac[5] += 2;
    else if (type == ESP_MAC_ETH) mac[5] += 3;
    return ESP_OK;
}
esp_err_t esp_efuse_mac_get_default(uint8_t *mac) { return esp_read_mac(mac, ESP_MAC_BASE); }
esp_err_t esp_base_mac_addr_get(uint8_t *mac) { return esp_read_mac(mac, ESP_MAC_BASE); }

/* ---- lo que rodea al Wi-Fi --------------------------------------------------- */

esp_err_t nvs_flash_init(void) { return ESP_OK; }
esp_err_t nvs_flash_erase(void) { return ESP_OK; }
esp_err_t nvs_flash_deinit(void) { return ESP_OK; }
esp_err_t esp_event_loop_create_default(void) { return ESP_OK; }
esp_err_t esp_event_loop_delete_default(void) { return ESP_OK; }
esp_err_t esp_netif_init(void) { return ESP_OK; }
struct esp_netif_obj { int kind; };
static struct esp_netif_obj netifs[2];
esp_netif_t *esp_netif_create_default_wifi_sta(void) { return &netifs[0]; }
esp_netif_t *esp_netif_create_default_wifi_ap(void) { return &netifs[1]; }

/* ---- Wi-Fi ------------------------------------------------------------------- */

static int has_if(wifi_interface_t ifx) {
    return ifx == WIFI_IF_STA ? (mode == WIFI_MODE_STA || mode == WIFI_MODE_APSTA)
                              : ifx == WIFI_IF_AP && (mode == WIFI_MODE_AP || mode == WIFI_MODE_APSTA);
}

esp_err_t esp_wifi_init(const wifi_init_config_t *config) {
    if (!config) return ESP_ERR_INVALID_ARG;
    read_macs();
    if (!inited) mode = WIFI_MODE_STA;
    inited = 1;
    return ESP_OK;
}
esp_err_t esp_wifi_deinit(void) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (started) return ESP_ERR_WIFI_NOT_STOPPED;
    inited = 0;
    return ESP_OK;
}
esp_err_t esp_wifi_set_mode(wifi_mode_t m) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (m < WIFI_MODE_NULL || m >= WIFI_MODE_MAX) return ESP_ERR_INVALID_ARG;
    mode = m;
    return ESP_OK;
}
esp_err_t esp_wifi_get_mode(wifi_mode_t *m) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (!m) return ESP_ERR_INVALID_ARG;
    *m = mode;
    return ESP_OK;
}
esp_err_t esp_wifi_start(void) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (mode == WIFI_MODE_NULL) return ESP_ERR_WIFI_MODE;
    started = 1;
    return ESP_OK;
}
esp_err_t esp_wifi_stop(void) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    started = 0;
    return ESP_OK;
}
esp_err_t esp_wifi_disconnect(void) {
    return !inited ? ESP_ERR_WIFI_NOT_INIT : !started ? ESP_ERR_WIFI_NOT_STARTED : ESP_OK;
}
esp_err_t esp_wifi_set_storage(wifi_storage_t s) { (void)s; return inited ? ESP_OK : ESP_ERR_WIFI_NOT_INIT; }
esp_err_t esp_wifi_set_ps(wifi_ps_type_t t) { power_save = t; return ESP_OK; }
esp_err_t esp_wifi_get_ps(wifi_ps_type_t *t) { if (!t) return ESP_ERR_INVALID_ARG; *t = power_save; return ESP_OK; }
esp_err_t esp_wifi_set_protocol(wifi_interface_t i, uint8_t p) { (void)i; (void)p; return inited ? ESP_OK : ESP_ERR_WIFI_NOT_INIT; }
esp_err_t esp_wifi_set_promiscuous(bool en) { (void)en; return inited ? ESP_OK : ESP_ERR_WIFI_NOT_INIT; }
esp_err_t esp_wifi_set_max_tx_power(int8_t p) {
    if (!started) return ESP_ERR_WIFI_NOT_STARTED;
    if (p < 8 || p > 84) return ESP_ERR_INVALID_ARG;
    tx_power = p;
    return ESP_OK;
}
esp_err_t esp_wifi_get_max_tx_power(int8_t *p) {
    if (!started) return ESP_ERR_WIFI_NOT_STARTED;
    if (!p) return ESP_ERR_INVALID_ARG;
    *p = tx_power;
    return ESP_OK;
}
esp_err_t esp_wifi_set_channel(uint8_t primary, wifi_second_chan_t second) {
    (void)second;
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (!started) return ESP_ERR_WIFI_NOT_STARTED;
    if (primary < 1 || primary > 14) return ESP_ERR_INVALID_ARG;
    channel = primary;
    return ESP_OK;
}
esp_err_t esp_wifi_get_channel(uint8_t *primary, wifi_second_chan_t *second) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (primary) *primary = channel;
    if (second) *second = WIFI_SECOND_CHAN_NONE;
    return ESP_OK;
}
esp_err_t esp_wifi_get_mac(wifi_interface_t ifx, uint8_t mac[6]) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (!mac) return ESP_ERR_INVALID_ARG;
    if (ifx >= WIFI_IF_MAX) return ESP_ERR_WIFI_IF;
    memcpy(mac, macs[ifx], 6);
    return ESP_OK;
}
esp_err_t esp_wifi_set_mac(wifi_interface_t ifx, const uint8_t mac[6]) {
    if (!inited) return ESP_ERR_WIFI_NOT_INIT;
    if (!mac || (mac[0] & 1)) return ESP_ERR_INVALID_ARG;
    if (ifx >= WIFI_IF_MAX) return ESP_ERR_WIFI_IF;
    memcpy(macs[ifx], mac, 6);
    return ESP_OK;
}

/* ---- ESP-NOW ------------------------------------------------------------------ */

static job_t *new_job(void) {
    if (njobs == 2 * QUEUE) return NULL;
    job_t *j = &jobs[(job_head + njobs++) % (2 * QUEUE)];
    memset(j, 0, sizeof *j);
    j->t_ns = ksim_now_ns();
    return j;
}

static void finish_tx(tx_t *w, int ok) {
    job_t *j = new_job();
    if (j) {
        j->ok = ok;
        memcpy(j->src, w->src, 6);
        memcpy(j->dst, w->dst, 6);
    }
    w->sent = 0;
}

/* La tarea del Wi-Fi: las dos funciones de aviso corren aquí, como en el chip. */
static void wifi_task(void *arg) {
    (void)arg;
    for (;;) {
        uint64_t next = UINT64_MAX;
        for (int i = 0; i < QUEUE; i++) {
            if (!waiting[i].sent) continue;
            if (waiting[i].due_ns <= ksim_now_ns()) finish_tx(&waiting[i], !memcmp(waiting[i].dst, ALL, 6));
            else if (waiting[i].due_ns < next) next = waiting[i].due_ns;
        }
        if (!njobs) { ksim_block_on(&kick, next); continue; }
        job_t j = jobs[job_head];
        job_head = (job_head + 1) % (2 * QUEUE);
        njobs--;
        if (!now_on) continue;
        if (j.is_rx) {
            wifi_pkt_rx_ctrl_t ctrl = {.rssi = RSSI, .channel = channel, .noise_floor = -95,
                                       .timestamp = (unsigned)(j.t_ns / 1000), .sig_len = (unsigned)j.len + 43};
            esp_now_recv_info_t info = {j.src, j.dst, &ctrl};
            if (on_recv) on_recv(&info, j.data, j.len);
        } else {
            esp_now_send_info_t info = {.des_addr = j.dst, .src_addr = j.src,
                                        .tx_status = j.ok ? WIFI_SEND_SUCCESS : WIFI_SEND_FAIL};
            esp_now_send_status_t st = j.ok ? ESP_NOW_SEND_SUCCESS : ESP_NOW_SEND_FAIL;
            if (on_send) on_send(&info, st);
            if (on_send_mac) on_send_mac(j.dst, st);
        }
    }
}

static int find(const uint8_t *mac) {
    for (int i = 0; i < npeers; i++) if (!memcmp(peers[i].peer_addr, mac, 6)) return i;
    return -1;
}

esp_err_t esp_now_init(void) {
    if (!started) {
        ksim_warn("esp_now_init: el Wi-Fi no está encendido; hace falta esp_wifi_start (o WiFi.mode en Arduino) antes");
        return ESP_ERR_ESPNOW_INTERNAL;
    }
    now_on = 1;
    if (!task_on) {
        task_on = 1;
        ksim_task_create(wifi_task, "wifi", 23, NULL);
    }
    return ESP_OK;
}
esp_err_t esp_now_deinit(void) {
    now_on = npeers = njobs = 0;
    on_recv = NULL; on_send = NULL; on_send_mac = NULL;
    memset(waiting, 0, sizeof waiting);
    return ESP_OK;
}
esp_err_t esp_now_get_version(uint32_t *v) { if (!v) return ESP_ERR_ESPNOW_ARG; *v = 1; return ESP_OK; }

#define NEED_ON() do { if (!now_on) return ESP_ERR_ESPNOW_NOT_INIT; } while (0)

esp_err_t esp_now_register_recv_cb(esp_now_recv_cb_t cb) { NEED_ON(); on_recv = cb; return ESP_OK; }
esp_err_t esp_now_unregister_recv_cb(void) { NEED_ON(); on_recv = NULL; return ESP_OK; }
esp_err_t ksim_now_send_cb(esp_now_send_cb_t cb) { NEED_ON(); on_send = cb; on_send_mac = NULL; return ESP_OK; }
esp_err_t ksim_now_send_cb_mac(ksim_send_mac_cb_t cb) { NEED_ON(); on_send_mac = cb; on_send = NULL; return ESP_OK; }
esp_err_t esp_now_unregister_send_cb(void) { NEED_ON(); on_send = NULL; on_send_mac = NULL; return ESP_OK; }

static int encrypted(void) {
    int n = 0;
    for (int i = 0; i < npeers; i++) n += peers[i].encrypt;
    return n;
}

esp_err_t esp_now_add_peer(const esp_now_peer_info_t *p) {
    NEED_ON();
    if (!p || p->channel > 14) return ESP_ERR_ESPNOW_ARG;
    if (find(p->peer_addr) >= 0) return ESP_ERR_ESPNOW_EXIST;
    if (npeers == ESP_NOW_MAX_TOTAL_PEER_NUM || (p->encrypt && encrypted() == ESP_NOW_MAX_ENCRYPT_PEER_NUM))
        return ESP_ERR_ESPNOW_FULL;
    peers[npeers++] = *p;
    return ESP_OK;
}
esp_err_t esp_now_del_peer(const uint8_t *mac) {
    NEED_ON();
    if (!mac) return ESP_ERR_ESPNOW_ARG;
    int i = find(mac);
    if (i < 0) return ESP_ERR_ESPNOW_NOT_FOUND;
    memmove(&peers[i], &peers[i + 1], (size_t)(--npeers - i) * sizeof peers[0]);
    return ESP_OK;
}
esp_err_t esp_now_mod_peer(const esp_now_peer_info_t *p) {
    NEED_ON();
    if (!p) return ESP_ERR_ESPNOW_ARG;
    int i = find(p->peer_addr);
    if (i < 0) return ESP_ERR_ESPNOW_NOT_FOUND;
    peers[i] = *p;
    return ESP_OK;
}
esp_err_t esp_now_get_peer(const uint8_t *mac, esp_now_peer_info_t *p) {
    NEED_ON();
    if (!mac || !p) return ESP_ERR_ESPNOW_ARG;
    int i = find(mac);
    if (i < 0) return ESP_ERR_ESPNOW_NOT_FOUND;
    *p = peers[i];
    return ESP_OK;
}
esp_err_t esp_now_fetch_peer(bool from_head, esp_now_peer_info_t *p) {
    NEED_ON();
    if (!p) return ESP_ERR_ESPNOW_ARG;
    if (from_head) fetch_at = 0;
    while (fetch_at < npeers) {                     /* solo las direcciones de una placa, no las de grupo */
        const esp_now_peer_info_t *it = &peers[fetch_at++];
        if (!(it->peer_addr[0] & 1)) { *p = *it; return ESP_OK; }
    }
    return ESP_ERR_ESPNOW_NOT_FOUND;
}
bool esp_now_is_peer_exist(const uint8_t *mac) { return now_on && mac && find(mac) >= 0; }
esp_err_t esp_now_get_peer_num(esp_now_peer_num_t *n) {
    NEED_ON();
    if (!n) return ESP_ERR_ESPNOW_ARG;
    n->total_num = npeers;
    n->encrypt_num = encrypted();
    return ESP_OK;
}
esp_err_t esp_now_set_pmk(const uint8_t *pmk) { NEED_ON(); return pmk ? ESP_OK : ESP_ERR_ESPNOW_ARG; }
esp_err_t esp_now_set_wake_window(uint16_t w) { (void)w; NEED_ON(); return ESP_OK; }

static void key_of(const esp_now_peer_info_t *p, char *out) {
    if (!p || !p->encrypt) { strcpy(out, "-"); return; }
    for (int i = 0; i < ESP_NOW_KEY_LEN; i++) sprintf(out + 2 * i, "%02x", p->lmk[i]);
}

static esp_err_t send_one(const esp_now_peer_info_t *p, const uint8_t *data, size_t len) {
    if (!started || !has_if(p->ifidx)) {
        ksim_warn("esp_now_send: el par usa la interfaz %s, que no está encendida",
                  p->ifidx == WIFI_IF_AP ? "de punto de acceso" : "de estación");
        return ESP_ERR_ESPNOW_IF;
    }
    if (p->channel && p->channel != channel) {
        ksim_warn("esp_now_send: el par está en el canal %d y el Wi-Fi en el %d", p->channel, channel);
        return ESP_ERR_ESPNOW_CHAN;
    }
    tx_t *w = NULL;
    for (int i = 0; i < QUEUE && !w; i++) if (!waiting[i].sent) w = &waiting[i];
    if (!w) return ESP_ERR_ESPNOW_NO_MEM;
    /* A 1 Mbps, la velocidad de fábrica: 192 us de preámbulo más 8 us por byte (43 de cabeceras y control). */
    uint64_t t = ksim_now_ns(), begin = free_ns > t ? free_ns : t;
    uint64_t air = 192000ULL + (43 + len) * 8000ULL;
    free_ns = begin + air;
    char head[128], key[2 * ESP_NOW_KEY_LEN + 1];
    const uint8_t *s = macs[p->ifidx], *d = p->peer_addr;
    key_of(p, key);
    snprintf(head, sizeof head, "%d/%02x%02x%02x%02x%02x%02x/%02x%02x%02x%02x%02x%02x/%s", channel, s[0], s[1], s[2],
             s[3], s[4], s[5], d[0], d[1], d[2], d[3], d[4], d[5], key);
    int all = !memcmp(d, ALL, 6);
    w->sent = 1;
    memcpy(w->src, s, 6);
    memcpy(w->dst, d, 6);
    w->due_ns = free_ns + (all ? 0 : ANSWER_NS);
    w->id = ksim_air_send("ESP-NOW", free_ns - t, !all, head, data, len);
    ksim_preempt_if(ksim_wake_waiters(&kick, 1));
    return ESP_OK;
}

esp_err_t esp_now_send(const uint8_t *mac, const uint8_t *data, size_t len) {
    NEED_ON();
    if (!data || !len || len > ESP_NOW_MAX_DATA_LEN) return ESP_ERR_ESPNOW_ARG;
    if (!mac) {                                     /* sin dirección: a todos los pares dados de alta */
        if (!npeers) return ESP_ERR_ESPNOW_NOT_FOUND;
        esp_err_t r = ESP_OK;
        for (int i = 0; i < npeers; i++) {
            esp_err_t one = send_one(&peers[i], data, len);
            if (one != ESP_OK) r = one;
        }
        return r;
    }
    int i = find(mac);
    if (i < 0) {
        ksim_warn("esp_now_send: falta esp_now_add_peer para %02x:%02x:%02x:%02x:%02x:%02x", mac[0], mac[1], mac[2],
                  mac[3], mac[4], mac[5]);
        return ESP_ERR_ESPNOW_NOT_FOUND;
    }
    return send_one(&peers[i], data, len);
}

/* ---- lo que llega del aire (desde el planificador, con el programa parado) ------ */

void ksim_now_heard(unsigned id, int ok) {
    for (int i = 0; i < QUEUE; i++)
        if (waiting[i].sent && waiting[i].id == id) {
            finish_tx(&waiting[i], ok);
            ksim_wake_waiters(&kick, 1);
        }
}

int ksim_now_hear(const char *head, const uint8_t *data, size_t n) {
    int ch;
    char src[13], dst[13], key[64], own[2 * ESP_NOW_KEY_LEN + 1];
    if (sscanf(head, "%d/%12[0-9a-f]/%12[0-9a-f]/%63s", &ch, src, dst, key) != 4) return 0;
    if (!started || ch != channel || n > ESP_NOW_MAX_DATA_LEN) return 0;
    uint8_t s[6], d[6];
    unsigned v;
    for (int i = 0; i < 6; i++) {
        sscanf(src + 2 * i, "%2x", &v); s[i] = (uint8_t)v;
        sscanf(dst + 2 * i, "%2x", &v); d[i] = (uint8_t)v;
    }
    if (memcmp(d, ALL, 6) && !(has_if(WIFI_IF_STA) && !memcmp(d, macs[0], 6)) &&
        !(has_if(WIFI_IF_AP) && !memcmp(d, macs[1], 6)))
        return 0;
    /* El propio Wi-Fi confirma lo que va a su MAC, aunque el programa no use ESP-NOW. */
    if (!now_on) return 1;
    int i = find(s);
    key_of(i >= 0 ? &peers[i] : NULL, own);
    if (strcmp(own, key)) {
        ksim_warn("ESP-NOW: llegó un paquete cifrado con otra clave (lmk) y se descarta");
        return 1;
    }
    job_t *j = new_job();
    if (!j) return 1;
    j->is_rx = 1;
    j->len = (int)n;
    memcpy(j->src, s, 6);
    memcpy(j->dst, d, 6);
    memcpy(j->data, data, n);
    ksim_wake_waiters(&kick, 1);
    return 1;
}
