/* Flat C interface to libmgba for gen3fuzz.
 *
 * Only plain integers, byte buffers and an opaque handle cross the FFI, so
 * the Python side never depends on mGBA's struct layouts. This header is
 * also the cffi cdef: keep it free of preprocessor directives other than
 * the include guard, which _build.py strips.
 */
#ifndef GEN3FUZZ_EMU_SHIM_H
#define GEN3FUZZ_EMU_SHIM_H

typedef struct emu emu_t;

/* Lifecycle. emu_open returns NULL on failure; see emu_log. */
emu_t* emu_open(const char* rom_path);
void emu_close(emu_t* e);
void emu_reset(emu_t* e);

/* Raw (uncompressed) savestates, exactly emu_state_size bytes.
 * Return 1 on success, 0 on failure. */
size_t emu_state_size(emu_t* e);
int emu_load_state(emu_t* e, const void* buf, size_t len);
int emu_save_state(emu_t* e, void* out, size_t len);

/* Execution and input. keys is the GBA KEYINPUT bitmask, 1 = pressed. */
void emu_run_frame(emu_t* e);
void emu_set_keys(emu_t* e, uint32_t keys);
uint32_t emu_frame_counter(emu_t* e);

/* Memory, by GBA address, without side effects on I/O or timing. */
uint32_t emu_read8(emu_t* e, uint32_t addr);
uint32_t emu_read16(emu_t* e, uint32_t addr);
uint32_t emu_read32(emu_t* e, uint32_t addr);
void emu_write8(emu_t* e, uint32_t addr, uint8_t v);
void emu_write16(emu_t* e, uint32_t addr, uint16_t v);
void emu_write32(emu_t* e, uint32_t addr, uint32_t v);
void emu_read_block(emu_t* e, uint32_t addr, uint8_t* out, size_t len);
void emu_write_block(emu_t* e, uint32_t addr, const uint8_t* buf, size_t len);

/* mGBA warnings and errors since the last call, newline-separated.
 * Valid until the next call into the shim. */
const char* emu_log(void);

/* Reserved for M2: execution breakpoints and write watchpoints delivered to
 * a Python callback (labelling Random() callers). */

#endif
