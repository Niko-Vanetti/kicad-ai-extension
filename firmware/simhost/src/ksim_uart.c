/* Entrada serie del simulador: lo que la persona teclea en la consola llega
 * en modo en vivo con la orden "S <puerto> <hex>" y queda en un búfer por
 * puerto, que leen uart_read_bytes y Serial.read de Arduino. */
#include <stdio.h>
#include <string.h>
#include "ksim.h"
#include "driver/uart.h"

#define RXBUF 4096

typedef struct {
    uint8_t buf[RXBUF];
    size_t head, count;
    int installed;
    char wait;
} rx_t;

static rx_t rx[UART_NUM_MAX];

void ksim_uart_feed(int port, const uint8_t *data, size_t n) {
    if (port < 0 || port >= UART_NUM_MAX) return;
    rx_t *r = &rx[port];
    for (size_t i = 0; i < n; i++) {
        if (r->count == RXBUF) {
            ksim_warn("UART%d: se llenó el búfer de entrada; se pierden bytes", port);
            break;
        }
        r->buf[(r->head + r->count) % RXBUF] = data[i];
        r->count++;
    }
    ksim_wake_waiters(&r->wait, 1);
}

int ksim_uart_available(int port) { return port >= 0 && port < UART_NUM_MAX ? (int)rx[port].count : 0; }

int ksim_uart_peek(int port) {
    if (port < 0 || port >= UART_NUM_MAX || !rx[port].count) return -1;
    return rx[port].buf[rx[port].head];
}

int ksim_uart_read(int port) {
    int c = ksim_uart_peek(port);
    if (c >= 0) {
        rx[port].head = (rx[port].head + 1) % RXBUF;
        rx[port].count--;
    }
    return c;
}

/* Espera hasta que haya algo o venza el plazo (en ns de tiempo virtual). */
int ksim_uart_wait(int port, uint64_t deadline_ns) {
    if (port < 0 || port >= UART_NUM_MAX) return 0;
    while (!rx[port].count) {
        if (ksim_now_ns() >= deadline_ns) return 0;
        if (!ksim_block_on(&rx[port].wait, deadline_ns) && !rx[port].count) return 0;
    }
    return 1;
}

esp_err_t uart_driver_install(uart_port_t port, int rx_size, int tx_size, int queue_size,
                              QueueHandle_t *queue, int flags) {
    (void)rx_size; (void)tx_size; (void)flags;
    if (port < 0 || port >= UART_NUM_MAX) return ESP_ERR_INVALID_ARG;
    if (queue_size && queue) {
        ksim_warn("uart_driver_install: la cola de eventos de UART no está modelada");
        *queue = NULL;
    }
    rx[port].installed = 1;
    return ESP_OK;
}

esp_err_t uart_driver_delete(uart_port_t port) {
    if (port < 0 || port >= UART_NUM_MAX) return ESP_ERR_INVALID_ARG;
    rx[port].installed = 0;
    return ESP_OK;
}

bool uart_is_driver_installed(uart_port_t port) {
    return port >= 0 && port < UART_NUM_MAX && rx[port].installed;
}

esp_err_t uart_param_config(uart_port_t port, const uart_config_t *cfg) {
    return port >= 0 && port < UART_NUM_MAX && cfg ? ESP_OK : ESP_ERR_INVALID_ARG;
}

esp_err_t uart_set_pin(uart_port_t port, int tx, int rx_pin, int rts, int cts) {
    (void)tx; (void)rx_pin; (void)rts; (void)cts;
    return port >= 0 && port < UART_NUM_MAX ? ESP_OK : ESP_ERR_INVALID_ARG;
}

int uart_read_bytes(uart_port_t port, void *buf, uint32_t length, TickType_t wait) {
    if (port < 0 || port >= UART_NUM_MAX || !buf) return -1;
    if (!rx[port].installed) {
        ksim_warn("uart_read_bytes: falta uart_driver_install en UART%d", port);
        return -1;
    }
    uint64_t deadline = ksim_deadline(wait);
    uint8_t *out = buf;
    uint32_t got = 0;
    /* Como el driver: devuelve en cuanto tiene `length` bytes o vence el plazo. */
    while (got < length) {
        if (!rx[port].count && !ksim_uart_wait(port, deadline)) break;
        out[got++] = (uint8_t)ksim_uart_read(port);
    }
    return (int)got;
}

int uart_write_bytes(uart_port_t port, const void *src, size_t size) {
    if (port < 0 || port >= UART_NUM_MAX || !src) return -1;
    if (port == UART_NUM_0) {
        fwrite(src, 1, size, stdout);
    } else {
        printf("[UART%d] ", port);
        fwrite(src, 1, size, stdout);
    }
    return (int)size;
}

esp_err_t uart_get_buffered_data_len(uart_port_t port, size_t *size) {
    if (port < 0 || port >= UART_NUM_MAX || !size) return ESP_ERR_INVALID_ARG;
    *size = rx[port].count;
    return ESP_OK;
}

esp_err_t uart_flush_input(uart_port_t port) {
    if (port < 0 || port >= UART_NUM_MAX) return ESP_ERR_INVALID_ARG;
    rx[port].count = rx[port].head = 0;
    return ESP_OK;
}

esp_err_t uart_flush(uart_port_t port) { return uart_flush_input(port); }

esp_err_t uart_wait_tx_done(uart_port_t port, TickType_t wait) {
    (void)wait;
    fflush(stdout);
    return port >= 0 && port < UART_NUM_MAX ? ESP_OK : ESP_ERR_INVALID_ARG;
}
