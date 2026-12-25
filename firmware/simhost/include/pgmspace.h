/* En el ESP32 la flash se lee como memoria normal. */
#ifndef KSIM_PGMSPACE_H
#define KSIM_PGMSPACE_H
#include <stdint.h>
#include <string.h>
#define PROGMEM
#define PGM_P const char *
#define PSTR(s) (s)
#define F(s) (s)
#define pgm_read_byte(p) (*(const uint8_t *)(p))
#define pgm_read_word(p) (*(const uint16_t *)(p))
#define pgm_read_dword(p) (*(const uint32_t *)(p))
#define pgm_read_float(p) (*(const float *)(p))
#define pgm_read_ptr(p) (*(void *const *)(p))
#define memcpy_P memcpy
#define strcpy_P strcpy
#define strlen_P strlen
#define sprintf_P sprintf
#define snprintf_P snprintf
#endif
