/* See shim.h. Built by _build.py against a static libmgba. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The library's feature flags must be seen first: struct mCore has fields
 * that exist only under USE_DEBUGGERS and others. */
#include <mgba/flags.h>

#include <mgba/core/core.h>
#include <mgba/core/log.h>
#include <mgba/debugger/debugger.h>
#include <mgba/internal/arm/arm.h>
#include <mgba/internal/arm/isa-inlines.h>
#include <mgba/internal/gba/gba.h>
#include <mgba/gba/core.h>
#include <mgba-util/vfs.h>

#include "shim.h"

#define MAX_BREAKPOINTS 64

struct emu {
	struct mCore* core;
	color_t* video;
	/* Debugger, attached on first breakpoint. */
	struct mDebugger* dbg;
	uint32_t bp_addr[MAX_BREAKPOINTS];
	ssize_t bp_id[MAX_BREAKPOINTS];
	int bp_count;
	uint32_t hit_addr;
	int in_frame;
	uint32_t frame_start;
};

/* ---- logging: keep WARN and worse in a buffer Python can read ---- */

#define LOG_CAP 8192
static char g_log[LOG_CAP];
static size_t g_log_len;
static char g_log_out[LOG_CAP];

static void _log(struct mLogger* logger, int category, enum mLogLevel level, const char* format, va_list args) {
	(void) logger;
	if (!(level & (mLOG_WARN | mLOG_ERROR | mLOG_FATAL))) {
		return;
	}
	char line[512];
	int n = snprintf(line, sizeof(line), "%s: ", mLogCategoryName(category));
	if (n < 0) {
		return;
	}
	vsnprintf(line + n, sizeof(line) - n, format, args);
	size_t len = strlen(line);
	if (g_log_len + len + 2 < LOG_CAP) {
		memcpy(g_log + g_log_len, line, len);
		g_log_len += len;
		g_log[g_log_len++] = '\n';
		g_log[g_log_len] = '\0';
	}
}

static struct mLogger g_logger = { .log = _log, .filter = NULL };

const char* emu_log(void) {
	memcpy(g_log_out, g_log, g_log_len + 1);
	g_log_len = 0;
	g_log[0] = '\0';
	return g_log_out;
}

/* ---- lifecycle ---- */

emu_t* emu_open(const char* rom_path) {
	mLogSetDefaultLogger(&g_logger);
	struct VFile* vf = VFileOpen(rom_path, O_RDONLY);
	if (!vf) {
		return NULL;
	}
	struct mCore* core = GBACoreCreate();
	if (!core || !core->init(core)) {
		vf->close(vf);
		return NULL;
	}
	mCoreInitConfig(core, NULL);
	unsigned w, h;
	core->desiredVideoDimensions(core, &w, &h);
	color_t* video = calloc((size_t) w * h, sizeof(color_t));
	core->setVideoBuffer(core, video, w);
	if (!core->loadROM(core, vf)) {
		core->deinit(core);
		free(video);
		return NULL;
	}
	core->reset(core);
	emu_t* e = calloc(1, sizeof(*e));
	e->core = core;
	e->video = video;
	return e;
}

void emu_close(emu_t* e) {
	if (!e) {
		return;
	}
	if (e->dbg) {
		e->core->detachDebugger(e->core);
		free(e->dbg);
	}
	mCoreConfigDeinit(&e->core->config);
	e->core->deinit(e->core);
	free(e->video);
	free(e);
}

void emu_reset(emu_t* e) {
	e->core->reset(e->core);
}

/* ---- savestates ---- */

size_t emu_state_size(emu_t* e) {
	return e->core->stateSize(e->core);
}

int emu_load_state(emu_t* e, const void* buf, size_t len) {
	if (len != e->core->stateSize(e->core)) {
		return 0;
	}
	return e->core->loadState(e->core, buf) ? 1 : 0;
}

int emu_save_state(emu_t* e, void* out, size_t len) {
	if (len != e->core->stateSize(e->core)) {
		return 0;
	}
	return e->core->saveState(e->core, out) ? 1 : 0;
}

/* ---- execution ---- */

void emu_run_frame(emu_t* e) {
	e->core->runFrame(e->core);
}

void emu_set_keys(emu_t* e, uint32_t keys) {
	e->core->setKeys(e->core, keys);
}

uint32_t emu_frame_counter(emu_t* e) {
	return e->core->frameCounter(e->core);
}

/* ---- memory (segment -1: whatever bank is mapped) ---- */

uint32_t emu_read8(emu_t* e, uint32_t a) { return e->core->rawRead8(e->core, a, -1); }
uint32_t emu_read16(emu_t* e, uint32_t a) { return e->core->rawRead16(e->core, a, -1); }
uint32_t emu_read32(emu_t* e, uint32_t a) { return e->core->rawRead32(e->core, a, -1); }
void emu_write8(emu_t* e, uint32_t a, uint8_t v) { e->core->rawWrite8(e->core, a, -1, v); }
void emu_write16(emu_t* e, uint32_t a, uint16_t v) { e->core->rawWrite16(e->core, a, -1, v); }
void emu_write32(emu_t* e, uint32_t a, uint32_t v) { e->core->rawWrite32(e->core, a, -1, v); }

void emu_read_block(emu_t* e, uint32_t addr, uint8_t* out, size_t len) {
	for (size_t i = 0; i < len; ++i) {
		out[i] = (uint8_t) e->core->rawRead8(e->core, addr + (uint32_t) i, -1);
	}
}

void emu_write_block(emu_t* e, uint32_t addr, const uint8_t* buf, size_t len) {
	for (size_t i = 0; i < len; ++i) {
		e->core->rawWrite8(e->core, addr + (uint32_t) i, -1, buf[i]);
	}
}

/* ---- breakpoints ---- */

/* mDebugger has no user pointer; keep the emu alongside it. */
struct shim_debugger {
	struct mDebugger d;
	emu_t* e;
};

static void _on_entered(struct mDebugger* d, enum mDebuggerEntryReason reason, struct mDebuggerEntryInfo* info) {
	struct shim_debugger* sd = (struct shim_debugger*) d;
	if (reason == DEBUGGER_ENTER_BREAKPOINT && info) {
		sd->e->hit_addr = info->address;
	}
}

static void _attach(emu_t* e) {
	if (e->dbg) {
		return;
	}
	struct shim_debugger* sd = calloc(1, sizeof(*sd));
	sd->e = e;
	sd->d.type = DEBUGGER_CUSTOM;
	sd->d.entered = _on_entered;
	e->dbg = &sd->d;
	mDebuggerAttach(e->dbg, e->core);
	e->dbg->state = DEBUGGER_RUNNING;
}

int emu_set_breakpoint(emu_t* e, uint32_t addr) {
	_attach(e);
	for (int i = 0; i < e->bp_count; ++i) {
		if (e->bp_addr[i] == addr) {
			return 0;
		}
	}
	if (e->bp_count == MAX_BREAKPOINTS) {
		return 0;
	}
	struct mBreakpoint bp = {
		.address = addr,
		.segment = -1,
		.type = BREAKPOINT_HARDWARE,
	};
	ssize_t id = e->dbg->platform->setBreakpoint(e->dbg->platform, &bp);
	if (id < 0) {
		return 0;
	}
	e->bp_addr[e->bp_count] = addr;
	e->bp_id[e->bp_count] = id;
	++e->bp_count;
	return 1;
}

int emu_clear_breakpoint(emu_t* e, uint32_t addr) {
	for (int i = 0; i < e->bp_count; ++i) {
		if (e->bp_addr[i] == addr) {
			e->dbg->platform->clearBreakpoint(e->dbg->platform, e->bp_id[i]);
			e->bp_addr[i] = e->bp_addr[e->bp_count - 1];
			e->bp_id[i] = e->bp_id[e->bp_count - 1];
			--e->bp_count;
			return 1;
		}
	}
	return 0;
}

void emu_clear_breakpoints(emu_t* e) {
	while (e->bp_count) {
		emu_clear_breakpoint(e, e->bp_addr[0]);
	}
}

int emu_run_until_break(emu_t* e, uint32_t* pc) {
	if (!e->dbg || !e->bp_count) {
		/* Nothing to stop at: plain frame, full speed. */
		if (e->in_frame) {
			while (e->core->frameCounter(e->core) == e->frame_start) {
				e->core->runLoop(e->core);
			}
			e->in_frame = 0;
		} else {
			e->core->runFrame(e->core);
		}
		return 0;
	}
	if (!e->in_frame) {
		e->in_frame = 1;
		e->frame_start = e->core->frameCounter(e->core);
	}
	e->dbg->state = DEBUGGER_RUNNING;
	while (1) {
		mDebuggerRun(e->dbg);
		if (e->dbg->state == DEBUGGER_PAUSED) {
			e->dbg->state = DEBUGGER_RUNNING;
			if (pc) {
				*pc = e->hit_addr;
			}
			return 1;
		}
		if (e->core->frameCounter(e->core) != e->frame_start) {
			e->in_frame = 0;
			return 0;
		}
	}
}

uint32_t emu_read_reg(emu_t* e, int n) {
	struct GBA* gba = e->core->board;
	if (n >= 0 && n < 16) {
		return (uint32_t) gba->cpu->gprs[n];
	}
	if (n == 16) {
		return (uint32_t) gba->cpu->cpsr.packed;
	}
	return 0;
}

void emu_write_reg(emu_t* e, int n, uint32_t value) {
	struct GBA* gba = e->core->board;
	struct ARMCore* cpu = gba->cpu;
	if (n >= 0 && n < 15) {
		cpu->gprs[n] = (int32_t) value;
	} else if (n == 15) {
		cpu->gprs[ARM_PC] = (int32_t) value;
		if (cpu->executionMode == MODE_THUMB) {
			ThumbWritePC(cpu);
		} else {
			ARMWritePC(cpu);
		}
	}
}

size_t emu_screen(emu_t* e, uint8_t* out, size_t len) {
	unsigned w, h;
	e->core->desiredVideoDimensions(e->core, &w, &h);
	size_t need = (size_t) w * h * sizeof(color_t);
	if (len < need) {
		return 0;
	}
	memcpy(out, e->video, need);
	return need;
}
