/* nRF24L01+ visto por SPI: registros, colas, CE, IRQ, confirmación automática y reenvíos.
 * Fuente: «nRF24L01+ Product Specification v1.0» de Nordic. Capítulos 6.1 (modos y tiempos), 7 (paquetes y
 * confirmaciones), 8.3.1 (órdenes SPI), 8.4 (colas), 8.5 (IRQ) y 9 (registros).
 * No está modelado: portadora continua, reutilizar el último paquete, y MultiCeiver con varios emisores a la vez. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "ksim_air.h"
#include "ksim_spi.h"

enum { CONFIG = 0x00, EN_AA, EN_RXADDR, SETUP_AW, SETUP_RETR, RF_CH, RF_SETUP, STATUS, OBSERVE_TX, RPD, RX_ADDR_P0,
       RX_ADDR_P1, RX_ADDR_P2, TX_ADDR = 0x10, RX_PW_P0, FIFO_STATUS = 0x17, DYNPD = 0x1c, FEATURE = 0x1d };
#define PRIM_RX 0x01
#define PWR_UP 0x02
#define CRCO 0x04
#define EN_CRC 0x08
#define MAX_RT 0x10
#define TX_DS 0x20
#define RX_DR 0x40
#define EN_DYN_ACK 0x01
#define EN_ACK_PAY 0x02
#define EN_DPL 0x04

#define T_POWER_UP 1500000ULL       /* Tpd2stby con cristal */
#define T_SETTLE 130000ULL          /* Tstby2a */
#define T_CE_MIN 10000ULL           /* Thce */
#define NO_WORLD 5000000ULL         /* nadie en la mesa contesta: cuenta como sin confirmación */

typedef struct { uint8_t data[32]; int len, pipe, no_ack; } item_t;
typedef struct { item_t it[3]; int n; } fifo_t;
typedef struct nrf {
    ksim_spi_chip_t *chip;
    uint8_t reg[0x20], addr[3][5];  /* addr: RX_ADDR_P0, RX_ADDR_P1 y TX_ADDR, el byte bajo primero */
    fifo_t tx, rx;
    int ce, irq;
    uint64_t ready_ns, ce_ns, rx_ns;
    /* la orden SPI en curso */
    int at, got;
    uint8_t cmd, buf[32];
    /* el envío en curso */
    enum { IDLE, ON_AIR, WAIT_ACK, RETRY } st;
    int one_shot, tries, pid, acked, ack_n;
    unsigned air_id;
    uint64_t end_ns;
    uint8_t ack_data[32];
    void *alarm;
    int last_pid[6], last_len[6];
    uint8_t last[6][32];
    struct nrf *next;
} nrf_t;
static nrf_t *all;

static void step(nrf_t *r);
static void fire(void *owner) { step(owner); }

static void pop(fifo_t *f, int i) {
    memmove(&f->it[i], &f->it[i + 1], (size_t)(--f->n - i) * sizeof f->it[0]);
}

static uint8_t status(const nrf_t *r) {
    return (uint8_t)((r->reg[STATUS] & 0x70) | (r->rx.n ? r->rx.it[0].pipe : 7) << 1 | (r->tx.n == 3));
}

static void irq(nrf_t *r) {
    int level = !(r->reg[STATUS] & 0x70 & ~r->reg[CONFIG]);
    if (level == r->irq) return;
    r->irq = level;
    if (r->chip->irq >= 0) ksim_gpio_own_input(r->chip->irq, level);
}

static void raise_(nrf_t *r, int bits) { r->reg[STATUS] |= (uint8_t)bits; irq(r); }

void *ksim_nrf24_new(ksim_spi_chip_t *chip) {
    nrf_t *r = calloc(1, sizeof *r);
    r->chip = chip;
    r->reg[CONFIG] = EN_CRC;
    r->reg[EN_AA] = 0x3f;
    r->reg[EN_RXADDR] = 0x03;
    r->reg[SETUP_AW] = 0x03;
    r->reg[SETUP_RETR] = 0x03;
    r->reg[RF_CH] = 0x02;
    r->reg[RF_SETUP] = 0x0e;
    for (int i = 0; i < 4; i++) r->reg[RX_ADDR_P2 + i] = (uint8_t)(0xc3 + i);
    memset(r->addr[0], 0xe7, 5);
    memset(r->addr[1], 0xc2, 5);
    memset(r->addr[2], 0xe7, 5);
    for (int i = 0; i < 6; i++) r->last_pid[i] = -1;
    r->alarm = ksim_alarm_new(1, fire, r);
    r->next = all;
    all = r;
    r->irq = -1;
    irq(r);
    return r;
}

/* ---- el aire ------------------------------------------------------------------------ */

static int width(const nrf_t *r) { int aw = r->reg[SETUP_AW] & 3; return aw ? aw + 2 : 5; }
static int bps(const nrf_t *r) { return r->reg[RF_SETUP] & 0x20 ? 250000 : r->reg[RF_SETUP] & 0x08 ? 2000000 : 1000000; }
static int crc(const nrf_t *r) {
    if (!(r->reg[CONFIG] & EN_CRC) && !r->reg[EN_AA]) return 0;
    return r->reg[CONFIG] & CRCO ? 2 : 1;
}
static int enhanced(const nrf_t *r) { return r->reg[EN_AA] || (r->reg[SETUP_RETR] & 0x0f); }
static int dynamic(const nrf_t *r, int pipe) {
    return (r->reg[FEATURE] & EN_DPL) && (r->reg[DYNPD] >> pipe & 1) && (r->reg[EN_AA] >> pipe & 1);
}
static uint64_t on_air(const nrf_t *r, int len) {
    int bits = 8 * (1 + width(r) + len + crc(r)) + (enhanced(r) ? 9 : 0);
    return (uint64_t)bits * 1000000000ULL / (uint64_t)bps(r);
}
static int listening(const nrf_t *r) {
    return r->ce && (r->reg[CONFIG] & (PWR_UP | PRIM_RX)) == (PWR_UP | PRIM_RX) && ksim_now_ns() >= r->rx_ns;
}

static void transmit(nrf_t *r) {
    const item_t *p = &r->tx.it[0];
    int wants = (r->reg[EN_AA] & 1) && !p->no_ack;
    char head[96], to[11];
    int aw = width(r);
    for (int i = 0; i < aw; i++) sprintf(to + 2 * i, "%02x", r->addr[2][i]);
    snprintf(head, sizeof head, "%d/%d/%s/%d/%d/%d/%d/%d", r->reg[RF_CH] & 0x7f, bps(r), to, crc(r), enhanced(r), dynamic(r, 0),
             r->pid, !wants);
    uint64_t t = ksim_now_ns(), start = (r->ready_ns > t ? r->ready_ns : t) + T_SETTLE;
    r->end_ns = start + on_air(r, p->len);
    r->acked = -1;
    r->st = ON_AIR;
    r->air_id = ksim_air_send("nRF24", r->end_ns - t, wants, head, p->data, (size_t)p->len);
    ksim_alarm_arm(r->alarm, r->end_ns, 0);
}

static void maybe_send(nrf_t *r) {
    if (r->st != IDLE || !(r->reg[CONFIG] & PWR_UP) || (r->reg[CONFIG] & PRIM_RX) || !r->tx.n) return;
    if (!r->ce && !r->one_shot) return;
    if (r->reg[STATUS] & MAX_RT) return;            /* hay que borrarlo para seguir */
    r->one_shot = 0;
    r->pid = (r->pid + 1) & 3;
    r->tries = 0;
    r->reg[OBSERVE_TX] &= 0xf0;
    transmit(r);
}

static void done(nrf_t *r) {
    pop(&r->tx, 0);
    r->st = IDLE;
    raise_(r, TX_DS);
    maybe_send(r);
}

static void step(nrf_t *r) {
    uint64_t t = ksim_now_ns();
    if (r->st == ON_AIR) {
        if (!(r->reg[EN_AA] & 1) || r->tx.it[0].no_ack) { done(r); return; }
        r->st = WAIT_ACK;
        if (r->acked < 0) { ksim_alarm_arm(r->alarm, t + NO_WORLD, 0); return; }
    }
    if (r->st == WAIT_ACK) {
        /* La respuesta vuelve a TX_ADDR: el tubo 0 tiene que estar abierto con esa misma dirección. */
        int mine = (r->reg[EN_RXADDR] & 1) && !memcmp(r->addr[0], r->addr[2], (size_t)width(r));
        if (r->acked > 0 && !mine)
            ksim_warn("nRF24: el otro confirma, pero RX_ADDR_P0 no es igual a TX_ADDR y la confirmación se pierde");
        if (r->acked > 0 && mine) {
            if (r->ack_n && r->rx.n < 3) {
                item_t *in = &r->rx.it[r->rx.n++];
                memcpy(in->data, r->ack_data, (size_t)r->ack_n);
                in->len = r->ack_n;
                in->pipe = 0;
                raise_(r, RX_DR);
            }
            done(r);
            return;
        }
        if (r->tries >= (r->reg[SETUP_RETR] & 0x0f)) {
            r->st = IDLE;
            if (r->reg[OBSERVE_TX] < 0xf0) r->reg[OBSERVE_TX] += 0x10;
            raise_(r, MAX_RT);
            return;
        }
        r->st = RETRY;
        uint64_t again = r->end_ns + 250000ULL * (uint64_t)((r->reg[SETUP_RETR] >> 4) + 1);
        ksim_alarm_arm(r->alarm, again > t ? again : t, 0);
        return;
    }
    if (r->st == RETRY) {
        r->tries++;
        r->reg[OBSERVE_TX] = (uint8_t)((r->reg[OBSERVE_TX] & 0xf0) | r->tries);
        transmit(r);
    }
}

void ksim_nrf24_heard(unsigned id, int ok, const uint8_t *back, size_t n) {
    for (nrf_t *r = all; r; r = r->next) {
        if (r->air_id != id || (r->st != ON_AIR && r->st != WAIT_ACK)) continue;
        r->acked = ok;
        r->ack_n = ok ? (int)(n > 32 ? 32 : n) : 0;
        memcpy(r->ack_data, back, (size_t)r->ack_n);
        uint64_t t = ksim_now_ns(), at = r->end_ns + (ok ? T_SETTLE + on_air(r, r->ack_n) : 0);
        r->st = WAIT_ACK;
        ksim_alarm_arm(r->alarm, at > t ? at : t, 0);
    }
}

static int hear(nrf_t *r, const char *head, const uint8_t *data, size_t n, uint8_t *back, size_t *back_n) {
    int ch, rate, crc_n, esb, dpl, pid, no_ack;
    char to[11];
    if (sscanf(head, "%d/%d/%10[0-9a-f]/%d/%d/%d/%d/%d", &ch, &rate, to, &crc_n, &esb, &dpl, &pid, &no_ack) != 8) return 0;
    if (!listening(r) || ch != (r->reg[RF_CH] & 0x7f)) return 0;
    r->reg[RPD] = 1;
    int aw = width(r);
    if (rate != bps(r) || (int)strlen(to) != 2 * aw || crc_n != crc(r) || esb != enhanced(r)) return 0;
    for (int pipe = 0; pipe < 6; pipe++) {
        if (!(r->reg[EN_RXADDR] >> pipe & 1)) continue;
        uint8_t mine[5];
        char hex[11];
        memcpy(mine, r->addr[pipe ? 1 : 0], 5);
        if (pipe > 1) mine[0] = r->reg[RX_ADDR_P0 + pipe];
        for (int i = 0; i < aw; i++) sprintf(hex + 2 * i, "%02x", mine[i]);
        if (strcmp(hex, to)) continue;
        int want = r->reg[RX_PW_P0 + pipe] & 0x3f;
        if (dynamic(r, pipe) != dpl || (!dpl && want != (int)n)) {
            ksim_warn("nRF24: llegó un paquete de %d bytes al tubo %d, que espera %s: se descarta", (int)n, pipe,
                      dynamic(r, pipe) ? "tamaño variable" : want ? "otro tamaño" : "0 bytes (falta RX_PW)");
            return 0;
        }
        int acks = esb && (r->reg[EN_AA] >> pipe & 1) && !no_ack;
        int again = esb && r->last_pid[pipe] == pid && r->last_len[pipe] == (int)n && !memcmp(r->last[pipe], data, n);
        if (!again) {
            if (r->rx.n == 3) return 0;                 /* sin sitio no guarda ni confirma */
            item_t *in = &r->rx.it[r->rx.n++];
            memcpy(in->data, data, n);
            in->len = (int)n;
            in->pipe = pipe;
            r->last_pid[pipe] = pid;
            r->last_len[pipe] = (int)n;
            memcpy(r->last[pipe], data, n);
        }
        int bits = again ? 0 : RX_DR;
        if (acks && (r->reg[FEATURE] & EN_ACK_PAY))
            for (int i = 0; i < r->tx.n; i++)
                if (r->tx.it[i].pipe == pipe) {
                    memcpy(back, r->tx.it[i].data, (size_t)r->tx.it[i].len);
                    *back_n = (size_t)r->tx.it[i].len;
                    pop(&r->tx, i);
                    bits |= TX_DS;
                    break;
                }
        if (bits) raise_(r, bits);
        return acks;
    }
    return 0;
}

int ksim_nrf24_hear(const char *head, const uint8_t *data, size_t n, uint8_t *back, size_t *back_n) {
    int ok = 0;
    if (n > 32) return 0;
    for (nrf_t *r = all; r; r = r->next) ok |= hear(r, head, data, n, back, back_n);
    return ok;
}

/* ---- CE y SPI --------------------------------------------------------------------------- */

static void mode_changed(nrf_t *r) {
    if (r->ce && (r->reg[CONFIG] & (PWR_UP | PRIM_RX)) == (PWR_UP | PRIM_RX)) {
        uint64_t t = ksim_now_ns();
        r->rx_ns = (r->ready_ns > t ? r->ready_ns : t) + T_SETTLE;
        r->reg[RPD] = 0;
    }
    maybe_send(r);
}

void ksim_nrf24_ce(void *model, int level) {
    nrf_t *r = model;
    if (r->ce == level) return;
    r->ce = level;
    if (level) {
        r->ce_ns = ksim_now_ns();
        r->one_shot = 1;
        mode_changed(r);
        if (r->st != IDLE || (r->reg[CONFIG] & PRIM_RX)) r->one_shot = 0;
        return;
    }
    r->one_shot = 0;
    if (!(r->reg[CONFIG] & PRIM_RX) && (r->reg[CONFIG] & PWR_UP) && ksim_now_ns() - r->ce_ns < T_CE_MIN)
        ksim_warn("nRF24: CE estuvo en alto menos de 10 us y el chip real puede no enviar el paquete");
}

void ksim_nrf24_select(void *model, int active) {
    nrf_t *r = model;
    if (active) { r->at = r->got = 0; return; }
    if (!r->at) return;
    if ((r->cmd == 0xa0 || r->cmd == 0xb0 || (r->cmd & 0xf8) == 0xa8) && r->got) {
        if (r->cmd == 0xb0 && !(r->reg[FEATURE] & EN_DYN_ACK)) return;
        if ((r->cmd & 0xf8) == 0xa8 && !(r->reg[FEATURE] & EN_ACK_PAY)) return;
        if (r->tx.n == 3) return;
        item_t *p = &r->tx.it[r->tx.n++];
        memcpy(p->data, r->buf, 32);
        p->len = r->got;
        p->no_ack = r->cmd == 0xb0;
        p->pipe = (r->cmd & 0xf8) == 0xa8 ? r->cmd & 7 : -1;
        maybe_send(r);
    } else if (r->cmd == 0x61 && r->got && r->rx.n) {
        pop(&r->rx, 0);                                 /* leído, sale de la cola */
    }
}

static int wide(int a) { return a == RX_ADDR_P0 ? 0 : a == RX_ADDR_P1 ? 1 : a == TX_ADDR ? 2 : -1; }

static uint8_t read_reg(const nrf_t *r, int a, int i) {
    if (wide(a) >= 0) return i < 5 ? r->addr[wide(a)][i] : 0;
    if (a == STATUS) return status(r);
    if (a == FIFO_STATUS)
        return (uint8_t)((r->tx.n == 3) << 5 | (!r->tx.n) << 4 | (r->rx.n == 3) << 1 | !r->rx.n);
    return r->reg[a];
}

static void write_reg(nrf_t *r, int a, int i, uint8_t v) {
    static const uint8_t mask[0x20] = {[CONFIG] = 0x7f, [EN_AA] = 0x3f, [EN_RXADDR] = 0x3f, [SETUP_AW] = 0x03, [SETUP_RETR] = 0xff,
        [RF_CH] = 0x7f, [RF_SETUP] = 0xbe, [0x0c] = 0xff, [0x0d] = 0xff, [0x0e] = 0xff, [0x0f] = 0xff, [0x11] = 0x3f, [0x12] = 0x3f,
        [0x13] = 0x3f, [0x14] = 0x3f, [0x15] = 0x3f, [0x16] = 0x3f, [DYNPD] = 0x3f, [FEATURE] = 0x07};
    if (wide(a) >= 0) { if (i < 5) r->addr[wide(a)][i] = v; return; }
    if (i) return;
    if (a == STATUS) { r->reg[STATUS] &= (uint8_t)~(v & 0x70); irq(r); maybe_send(r); return; }
    if (!mask[a]) return;
    uint8_t old = r->reg[a];
    r->reg[a] = v & mask[a];
    if (a == RF_CH) r->reg[OBSERVE_TX] &= 0x0f;
    if (a == CONFIG) {
        if (!(old & PWR_UP) && (v & PWR_UP)) r->ready_ns = ksim_now_ns() + T_POWER_UP;
        irq(r);
        if ((old ^ v) & (PWR_UP | PRIM_RX)) mode_changed(r);
    }
}

uint8_t ksim_nrf24_byte(void *model, uint8_t v) {
    nrf_t *r = model;
    int i = r->at++ - 1;
    if (i < 0) {                                        /* con la orden sale STATUS */
        r->cmd = v;
        uint8_t s = status(r);
        if (v == 0xe1) r->tx.n = 0;
        else if (v == 0xe2) r->rx.n = 0;
        else if (v == 0xe3) ksim_warn("nRF24: REUSE_TX_PL no está modelado");
        return s;
    }
    if ((r->cmd & 0xe0) == 0x00) return read_reg(r, r->cmd & 0x1f, i);
    if ((r->cmd & 0xe0) == 0x20) { write_reg(r, r->cmd & 0x1f, i, v); return 0; }
    if (r->cmd == 0x61) {
        r->got++;
        return r->rx.n && i < r->rx.it[0].len ? r->rx.it[0].data[i] : 0;
    }
    if (r->cmd == 0x60) return r->rx.n ? (uint8_t)r->rx.it[0].len : 0;
    if (r->cmd == 0xa0 || r->cmd == 0xb0 || (r->cmd & 0xf8) == 0xa8) {
        if (i < 32) { r->buf[i] = v; r->got = i + 1; }
    }
    return 0;
}
