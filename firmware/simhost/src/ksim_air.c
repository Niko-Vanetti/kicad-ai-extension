/* Entrada y salida de paquetes de radio en modo en vivo (ver ksim_air.h). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "ksim_air.h"

static void to_hex(char *out, const uint8_t *data, size_t n) {
    if (!n) { strcpy(out, "-"); return; }
    for (size_t i = 0; i < n; i++) sprintf(out + 2 * i, "%02x", data[i]);
}

static size_t from_hex(const char *s, uint8_t *out) {
    size_t n = 0;
    unsigned v;
    while (n < AIR_MAX && s[0] && s[1] && sscanf(s, "%2x", &v) == 1) { out[n++] = (uint8_t)v; s += 2; }
    return n;
}

unsigned ksim_air_send(const char *how, uint64_t air_ns, int wants_ack, const char *head, const uint8_t *data, size_t n) {
    static unsigned id;
    char hex[2 * AIR_MAX + 2];
    to_hex(hex, data, n > AIR_MAX ? AIR_MAX : n);
    ksim_event("air %u %s %llu %d %s %s", ++id, how, (unsigned long long)air_ns, wants_ack, head, hex);
    return id;
}

/* Órdenes X y K, ya sin la letra ni el tiempo. */
void ksim_air_command(char kind, const char *args) {
    char how[16], head[128], hex[2 * AIR_MAX + 4];
    uint8_t data[AIR_MAX], back[AIR_MAX];
    size_t n, back_n = 0;
    if (kind == 'K') {
        unsigned id;
        int ok;
        if (sscanf(args, "%u %d %515s", &id, &ok, hex) != 3) return;
        n = from_hex(hex, data);
        ksim_now_heard(id, ok);
        ksim_nrf24_heard(id, ok, data, n);
        return;
    }
    int ok = 0;
    if (sscanf(args, "%15s %127s %515s", how, head, hex) == 3) {
        n = from_hex(hex, data);
        if (!strcmp(how, "ESP-NOW")) ok = ksim_now_hear(head, data, n);
        else if (!strcmp(how, "nRF24")) ok = ksim_nrf24_hear(head, data, n, back, &back_n);
    }
    to_hex(hex, back, back_n);
    ksim_event("heard %d %s", ok, hex);
}
