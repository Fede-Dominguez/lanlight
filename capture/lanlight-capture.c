// lanlight-capture — rate-limited screen sampler for the ambilight.
//
// Streams downscaled RGB24 frames of one output to stdout at a fixed rate,
// using ext-image-copy-capture-v1.
//
// Why this exists: general-purpose recorders (wf-recorder & co) ask the
// compositor for a new frame on *every* compositor frame — their framerate
// flags only throttle the encoder's output. At 165 Hz that is a full
// framebuffer readback per refresh, and it knocks a fullscreen game off its
// direct-scanout/tearing path. This asks for a frame `--fps` times a second
// and never touches more than the pixels it samples: no scaling pass, no
// intermediate file, no per-frame process spawn.
//
// Usage: lanlight-capture --output DP-1 [--fps 30] [--width 64] [--height 36]
// Output: raw RGB24 frames, width*height*3 bytes each, on stdout.

#define _GNU_SOURCE  // memfd_create
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>

#include "ext-image-capture-source-v1-client-protocol.h"
#include "ext-image-copy-capture-v1-client-protocol.h"

#define MAX_OUTPUTS 16
// samples per axis inside each output cell; 2x2 takes the edge off aliasing
// without costing anything measurable
#define SUB 2

struct output {
	struct wl_output *wl;
	char *name;
};

struct state {
	struct wl_shm *shm;
	struct ext_output_image_capture_source_manager_v1 *source_mgr;
	struct ext_image_copy_capture_manager_v1 *capture_mgr;
	struct output outputs[MAX_OUTPUTS];
	int n_outputs;

	// negotiated buffer
	uint32_t buf_w, buf_h, format;
	bool have_size, have_format, session_done, session_stopped;
	struct wl_buffer *buffer;
	uint8_t *pixels;
	size_t pixels_size;

	// per-frame
	bool frame_ready, frame_failed;

	// output geometry
	int out_w, out_h;
};

static void die(const char *msg)
{
	fprintf(stderr, "lanlight-capture: %s\n", msg);
	exit(1);
}

// ---- output name ---------------------------------------------------------

static void output_name(void *data, struct wl_output *wl, const char *name)
{
	struct output *o = data;
	(void)wl;
	free(o->name);
	o->name = strdup(name);
}
static void output_geometry(void *d, struct wl_output *w, int32_t x, int32_t y,
			    int32_t pw, int32_t ph, int32_t sub, const char *make,
			    const char *model, int32_t tr)
{
	(void)d; (void)w; (void)x; (void)y; (void)pw; (void)ph; (void)sub;
	(void)make; (void)model; (void)tr;
}
static void output_mode(void *d, struct wl_output *w, uint32_t f, int32_t width,
			int32_t height, int32_t refresh)
{
	(void)d; (void)w; (void)f; (void)width; (void)height; (void)refresh;
}
static void output_done(void *d, struct wl_output *w) { (void)d; (void)w; }
static void output_scale(void *d, struct wl_output *w, int32_t s)
{
	(void)d; (void)w; (void)s;
}
static void output_description(void *d, struct wl_output *w, const char *desc)
{
	(void)d; (void)w; (void)desc;
}

static const struct wl_output_listener output_listener = {
	.geometry = output_geometry,
	.mode = output_mode,
	.done = output_done,
	.scale = output_scale,
	.name = output_name,
	.description = output_description,
};

// ---- registry ------------------------------------------------------------

static void registry_global(void *data, struct wl_registry *reg, uint32_t id,
			    const char *iface, uint32_t version)
{
	struct state *s = data;
	if (strcmp(iface, wl_shm_interface.name) == 0) {
		s->shm = wl_registry_bind(reg, id, &wl_shm_interface, 1);
	} else if (strcmp(iface, ext_output_image_capture_source_manager_v1_interface.name) == 0) {
		s->source_mgr = wl_registry_bind(
			reg, id, &ext_output_image_capture_source_manager_v1_interface, 1);
	} else if (strcmp(iface, ext_image_copy_capture_manager_v1_interface.name) == 0) {
		s->capture_mgr = wl_registry_bind(
			reg, id, &ext_image_copy_capture_manager_v1_interface, 1);
	} else if (strcmp(iface, wl_output_interface.name) == 0) {
		if (s->n_outputs >= MAX_OUTPUTS || version < 4)
			return;  // the name event we match on needs wl_output v4
		struct output *o = &s->outputs[s->n_outputs++];
		o->wl = wl_registry_bind(reg, id, &wl_output_interface, 4);
		wl_output_add_listener(o->wl, &output_listener, o);
	}
}
static void registry_global_remove(void *d, struct wl_registry *r, uint32_t id)
{
	(void)d; (void)r; (void)id;
}
static const struct wl_registry_listener registry_listener = {
	.global = registry_global,
	.global_remove = registry_global_remove,
};

// ---- capture session -----------------------------------------------------

static void session_buffer_size(void *data, struct ext_image_copy_capture_session_v1 *sess,
				uint32_t w, uint32_t h)
{
	struct state *s = data;
	(void)sess;
	s->buf_w = w;
	s->buf_h = h;
	s->have_size = true;
}

static void session_shm_format(void *data, struct ext_image_copy_capture_session_v1 *sess,
			       uint32_t format)
{
	struct state *s = data;
	(void)sess;
	// take the first format we know how to read; all four are 4 bytes per
	// pixel and differ only in channel order
	if (s->have_format)
		return;
	switch (format) {
	case WL_SHM_FORMAT_XRGB8888:
	case WL_SHM_FORMAT_ARGB8888:
	case WL_SHM_FORMAT_XBGR8888:
	case WL_SHM_FORMAT_ABGR8888:
		s->format = format;
		s->have_format = true;
		break;
	default:
		break;
	}
}

static void session_dmabuf_device(void *d, struct ext_image_copy_capture_session_v1 *s,
				  struct wl_array *dev)
{
	(void)d; (void)s; (void)dev;  // shm only
}
static void session_dmabuf_format(void *d, struct ext_image_copy_capture_session_v1 *s,
				  uint32_t fmt, struct wl_array *mods)
{
	(void)d; (void)s; (void)fmt; (void)mods;
}
static void session_done(void *data, struct ext_image_copy_capture_session_v1 *sess)
{
	struct state *s = data;
	(void)sess;
	s->session_done = true;
}
static void session_stopped(void *data, struct ext_image_copy_capture_session_v1 *sess)
{
	struct state *s = data;
	(void)sess;
	s->session_stopped = true;
}

static const struct ext_image_copy_capture_session_v1_listener session_listener = {
	.buffer_size = session_buffer_size,
	.shm_format = session_shm_format,
	.dmabuf_device = session_dmabuf_device,
	.dmabuf_format = session_dmabuf_format,
	.done = session_done,
	.stopped = session_stopped,
};

// ---- frame ---------------------------------------------------------------

static void frame_transform(void *d, struct ext_image_copy_capture_frame_v1 *f, uint32_t t)
{
	(void)d; (void)f; (void)t;
}
static void frame_damage(void *d, struct ext_image_copy_capture_frame_v1 *f, int32_t x,
			 int32_t y, int32_t w, int32_t h)
{
	(void)d; (void)f; (void)x; (void)y; (void)w; (void)h;
}
static void frame_presentation_time(void *d, struct ext_image_copy_capture_frame_v1 *f,
				    uint32_t hi, uint32_t lo, uint32_t nsec)
{
	(void)d; (void)f; (void)hi; (void)lo; (void)nsec;
}
static void frame_ready(void *data, struct ext_image_copy_capture_frame_v1 *f)
{
	struct state *s = data;
	(void)f;
	s->frame_ready = true;
}
static void frame_failed(void *data, struct ext_image_copy_capture_frame_v1 *f, uint32_t reason)
{
	struct state *s = data;
	(void)f; (void)reason;
	s->frame_failed = true;
}

static const struct ext_image_copy_capture_frame_v1_listener frame_listener = {
	.transform = frame_transform,
	.damage = frame_damage,
	.presentation_time = frame_presentation_time,
	.ready = frame_ready,
	.failed = frame_failed,
};

// ---- shm buffer ----------------------------------------------------------

static bool alloc_buffer(struct state *s)
{
	if (s->buffer) {
		wl_buffer_destroy(s->buffer);
		munmap(s->pixels, s->pixels_size);
		s->buffer = NULL;
	}
	size_t stride = (size_t)s->buf_w * 4;
	s->pixels_size = stride * s->buf_h;

	int fd = memfd_create("lanlight-capture", MFD_CLOEXEC);
	if (fd < 0 || ftruncate(fd, s->pixels_size) < 0)
		return false;
	s->pixels = mmap(NULL, s->pixels_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (s->pixels == MAP_FAILED) {
		close(fd);
		return false;
	}
	struct wl_shm_pool *pool = wl_shm_create_pool(s->shm, fd, s->pixels_size);
	s->buffer = wl_shm_pool_create_buffer(pool, 0, s->buf_w, s->buf_h, stride, s->format);
	wl_shm_pool_destroy(pool);
	close(fd);
	return s->buffer != NULL;
}

// ---- downsample ----------------------------------------------------------

// Sample the captured frame into a small RGB24 grid. We never read the whole
// buffer: SUB*SUB samples per output cell is all the ambilight needs, and it
// keeps this at a fraction of a millisecond regardless of screen resolution.
static void downsample(const struct state *s, uint8_t *out, int ow, int oh)
{
	int ri, gi, bi;
	switch (s->format) {
	case WL_SHM_FORMAT_XRGB8888:
	case WL_SHM_FORMAT_ARGB8888:
		bi = 0; gi = 1; ri = 2;  // little-endian: B G R X
		break;
	default:
		ri = 0; gi = 1; bi = 2;  // XBGR/ABGR: R G B X
		break;
	}
	size_t stride = (size_t)s->buf_w * 4;
	for (int oy = 0; oy < oh; oy++) {
		for (int ox = 0; ox < ow; ox++) {
			unsigned r = 0, g = 0, b = 0;
			for (int sy = 0; sy < SUB; sy++) {
				uint32_t y = ((uint32_t)oy * SUB + sy) * s->buf_h / (oh * SUB);
				const uint8_t *row = s->pixels + y * stride;
				for (int sx = 0; sx < SUB; sx++) {
					uint32_t x = ((uint32_t)ox * SUB + sx) * s->buf_w / (ow * SUB);
					const uint8_t *p = row + (size_t)x * 4;
					r += p[ri];
					g += p[gi];
					b += p[bi];
				}
			}
			uint8_t *o = out + ((size_t)oy * ow + ox) * 3;
			o[0] = r / (SUB * SUB);
			o[1] = g / (SUB * SUB);
			o[2] = b / (SUB * SUB);
		}
	}
}

// ---- main ----------------------------------------------------------------

static int64_t now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

int main(int argc, char **argv)
{
	const char *want_output = NULL;
	int fps = 30, ow = 64, oh = 36;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--output") && i + 1 < argc)
			want_output = argv[++i];
		else if (!strcmp(argv[i], "--fps") && i + 1 < argc)
			fps = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--width") && i + 1 < argc)
			ow = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--height") && i + 1 < argc)
			oh = atoi(argv[++i]);
		else {
			fprintf(stderr, "usage: %s --output NAME [--fps N] "
					"[--width N] [--height N]\n", argv[0]);
			return 1;
		}
	}
	if (fps < 1 || fps > 240 || ow < 4 || oh < 4)
		die("invalid arguments");

	struct state s = {0};
	struct wl_display *display = wl_display_connect(NULL);
	if (!display)
		die("cannot connect to the Wayland display");
	struct wl_registry *reg = wl_display_get_registry(display);
	wl_registry_add_listener(reg, &registry_listener, &s);
	wl_display_roundtrip(display);  // globals
	wl_display_roundtrip(display);  // output names

	if (!s.shm || !s.source_mgr || !s.capture_mgr)
		die("compositor does not support ext-image-copy-capture-v1");

	struct output *target = NULL;
	for (int i = 0; i < s.n_outputs; i++) {
		if (!want_output || (s.outputs[i].name &&
				     !strcmp(s.outputs[i].name, want_output))) {
			target = &s.outputs[i];
			break;
		}
	}
	if (!target)
		die("output not found");

	struct ext_image_capture_source_v1 *source =
		ext_output_image_capture_source_manager_v1_create_source(s.source_mgr, target->wl);
	struct ext_image_copy_capture_session_v1 *session =
		ext_image_copy_capture_manager_v1_create_session(s.capture_mgr, source, 0);
	ext_image_copy_capture_session_v1_add_listener(session, &session_listener, &s);

	while (!s.session_done && !s.session_stopped) {
		if (wl_display_dispatch(display) < 0)
			die("disconnected while negotiating the capture session");
	}
	if (!s.have_size || !s.have_format)
		die("compositor offered no usable shm format");
	if (!alloc_buffer(&s))
		die("cannot allocate the shared buffer");

	uint8_t *out = malloc((size_t)ow * oh * 3);
	if (!out)
		die("out of memory");

	const int64_t interval = 1000 / fps;
	int64_t next = now_ms();
	while (!s.session_stopped) {
		int64_t wait = next - now_ms();
		if (wait > 0) {
			struct timespec ts = {wait / 1000, (wait % 1000) * 1000000};
			nanosleep(&ts, NULL);
		}
		next = now_ms() + interval;

		// the session renegotiates on resolution changes
		if (s.have_size && ((uint32_t)s.buf_w * 4 * s.buf_h) != s.pixels_size &&
		    !alloc_buffer(&s))
			die("cannot reallocate the shared buffer");

		s.frame_ready = s.frame_failed = false;
		struct ext_image_copy_capture_frame_v1 *frame =
			ext_image_copy_capture_session_v1_create_frame(session);
		ext_image_copy_capture_frame_v1_add_listener(frame, &frame_listener, &s);
		ext_image_copy_capture_frame_v1_attach_buffer(frame, s.buffer);
		ext_image_copy_capture_frame_v1_damage_buffer(frame, 0, 0, s.buf_w, s.buf_h);
		ext_image_copy_capture_frame_v1_capture(frame);

		while (!s.frame_ready && !s.frame_failed && !s.session_stopped) {
			if (wl_display_dispatch(display) < 0)
				die("disconnected while capturing");
		}
		ext_image_copy_capture_frame_v1_destroy(frame);

		if (s.frame_ready) {
			downsample(&s, out, ow, oh);
			if (fwrite(out, 1, (size_t)ow * oh * 3, stdout) != (size_t)ow * oh * 3)
				return 0;  // consumer went away
			fflush(stdout);
		}
	}
	return 0;
}
