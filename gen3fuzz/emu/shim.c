/* See shim.h. Built by _build.py against a static libmgba. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <mgba/core/core.h>
#include <mgba/core/log.h>
#include <mgba/gba/core.h>
#include <mgba-util/vfs.h>

#include "shim.h"

struct emu {
	struct mCore* core;
	color_t* video;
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
