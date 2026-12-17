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

/* Execution breakpoints (M2). Addresses are instruction addresses without
 * the Thumb bit. The first call attaches mGBA's ARM debugger; with no
 * breakpoints set it runs at full speed, with any set it single-steps.
 * emu_set_breakpoint returns 1 if added (0 if already set). */
int emu_set_breakpoint(emu_t* e, uint32_t addr);
int emu_clear_breakpoint(emu_t* e, uint32_t addr);
void emu_clear_breakpoints(emu_t* e);

/* Run until a breakpoint is reached (returns 1, *pc = its address, the
 * instruction not yet executed) or the current frame ends (returns 0).
 * Calling again after a hit resumes from that instruction. */
int emu_run_until_break(emu_t* e, uint32_t* pc);

/* r0-r15 as the CPU holds them (r15 is the pipelined PC); 16 = CPSR. */
uint32_t emu_read_reg(emu_t* e, int n);

/* Set r0-r14, or r15 to an instruction address (no Thumb bit; the pipeline
 * is refilled in the CPU's current mode). Other n are ignored. */
void emu_write_reg(emu_t* e, int n, uint32_t value);

/* The last frame as 0xXXBBGGRR pixels (240x160), row by row. Returns the
 * number of bytes written, 0 if len is too small. */
size_t emu_screen(emu_t* e, uint8_t* out, size_t len);

#endif
