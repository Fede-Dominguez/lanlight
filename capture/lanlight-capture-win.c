// lanlight-capture-win — rate-limited screen sampler for the ambilight (Windows).
//
// The Windows counterpart of lanlight-capture.c, with the same output so the
// Python side reads both the same way: raw RGB24 frames of width*height*3
// bytes on stdout, at most --fps per second.
//
// Built for the lowest possible cost while gaming:
//   * DXGI Desktop Duplication: the compositor's own copy of the desktop, the
//     same path OBS / Prismatik use. Works with borderless and (on Windows
//     10/11 with fullscreen optimizations) most fullscreen games.
//   * A frame is only acquired --fps times a second (default 12), not on every
//     refresh like a recorder would.
//   * The frame never leaves the GPU at full size: it is copied into a
//     mip-mapped texture, the GPU box-filters it down (GenerateMips) and only
//     a tiny mip level (160x90 to 240x135, 56-130 KB) is read back. A
//     full-resolution readback (what GDI / screenshot libraries do) is
//     ~8-33 MB per frame.
//   * Our GPU work runs at a lowered GPU thread priority, so the game's own
//     rendering wins any contention.
//
// Usage: lanlight-capture-win [--output primary|N|DISPLAY2] [--fps 12]
//                             [--width 64] [--height 36]
//        lanlight-capture-win --list
//   --output takes "primary", a 0-based index from --list, or (part of) the
//   GDI device name, e.g. "DISPLAY2" or "\\.\DISPLAY2".
//
// Build (MinGW-w64 / MSYS2):
//   gcc -O2 -o lanlight-capture.exe lanlight-capture-win.c -ld3d11 -ldxgi

#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <initguid.h>
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <fcntl.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// samples per axis inside each output cell (on the already GPU-averaged mip)
#define SUB 2
#define MAX_OUTPUTS 16
// GPU thread priority for our device, -7..7 (0 = normal). Slightly below
// normal so a GPU-bound game is never kept waiting by our tiny copy.
#define GPU_PRIORITY (-3)

struct out_info {
	IDXGIAdapter1 *adapter;
	IDXGIOutput *output;
	char name[64];
	int width, height;
	int primary;
};

static struct out_info outs[MAX_OUTPUTS];
static int n_outs;

// capture state
static ID3D11Device *dev;
static ID3D11DeviceContext *ctx;
static IDXGIOutputDuplication *dupl;
static DXGI_MODE_ROTATION rotation;
static ID3D11Texture2D *mip_tex;      // full-size copy with a mip chain
static ID3D11ShaderResourceView *mip_srv;
static ID3D11Texture2D *staging;      // CPU-readable copy of one small mip
static UINT tex_w, tex_h, mip_level, mip_w, mip_h;

static int out_w = 64, out_h = 36;

#define SAFE_RELEASE(p) do { if (p) { IUnknown_Release((IUnknown *)(p)); (p) = NULL; } } while (0)

static void die(const char *msg)
{
	fprintf(stderr, "lanlight-capture: %s\n", msg);
	exit(1);
}

static double now_ms(void)
{
	static LARGE_INTEGER freq;
	LARGE_INTEGER t;
	if (!freq.QuadPart)
		QueryPerformanceFrequency(&freq);
	QueryPerformanceCounter(&t);
	return (double)t.QuadPart * 1000.0 / (double)freq.QuadPart;
}

// ---- output enumeration --------------------------------------------------

static void free_outputs(void)
{
	for (int i = 0; i < n_outs; i++) {
		SAFE_RELEASE(outs[i].output);
		SAFE_RELEASE(outs[i].adapter);
	}
	n_outs = 0;
}

static int enum_outputs(void)
{
	IDXGIFactory1 *factory = NULL;
	free_outputs();
	if (FAILED(CreateDXGIFactory1(&IID_IDXGIFactory1, (void **)&factory)))
		return 0;
	IDXGIAdapter1 *adapter;
	for (UINT a = 0; IDXGIFactory1_EnumAdapters1(factory, a, &adapter) != DXGI_ERROR_NOT_FOUND; a++) {
		IDXGIOutput *output;
		for (UINT o = 0; IDXGIAdapter1_EnumOutputs(adapter, o, &output) != DXGI_ERROR_NOT_FOUND; o++) {
			DXGI_OUTPUT_DESC d;
			if (n_outs >= MAX_OUTPUTS || FAILED(IDXGIOutput_GetDesc(output, &d)) ||
			    !d.AttachedToDesktop) {
				IDXGIOutput_Release(output);
				continue;
			}
			struct out_info *oi = &outs[n_outs++];
			IDXGIAdapter1_AddRef(adapter);
			oi->adapter = adapter;
			oi->output = output;
			WideCharToMultiByte(CP_UTF8, 0, d.DeviceName, -1, oi->name,
					    sizeof(oi->name), NULL, NULL);
			oi->width = d.DesktopCoordinates.right - d.DesktopCoordinates.left;
			oi->height = d.DesktopCoordinates.bottom - d.DesktopCoordinates.top;
			oi->primary = d.DesktopCoordinates.left == 0 && d.DesktopCoordinates.top == 0;
		}
		IDXGIAdapter1_Release(adapter);
	}
	IDXGIFactory1_Release(factory);
	return n_outs;
}

static int find_output(const char *want)
{
	if (!want || !*want || !_stricmp(want, "primary") || !_stricmp(want, "auto")) {
		for (int i = 0; i < n_outs; i++)
			if (outs[i].primary)
				return i;
		return n_outs ? 0 : -1;
	}
	char *end;
	long idx = strtol(want, &end, 10);
	if (*end == '\0')
		return (idx >= 0 && idx < n_outs) ? (int)idx : -1;
	for (int i = 0; i < n_outs; i++)
		if (!_stricmp(outs[i].name, want))
			return i;
	for (int i = 0; i < n_outs; i++) {
		// substring, case-insensitive: "DISPLAY2" matches "\\.\DISPLAY2"
		char a[64], b[64];
		snprintf(a, sizeof(a), "%s", outs[i].name);
		snprintf(b, sizeof(b), "%s", want);
		_strupr(a);
		_strupr(b);
		if (strstr(a, b))
			return i;
	}
	return -1;
}

// ---- capture setup -------------------------------------------------------

static void release_textures(void)
{
	SAFE_RELEASE(staging);
	SAFE_RELEASE(mip_srv);
	SAFE_RELEASE(mip_tex);
	tex_w = tex_h = 0;
}

static void teardown(void)
{
	release_textures();
	SAFE_RELEASE(dupl);
	SAFE_RELEASE(ctx);
	SAFE_RELEASE(dev);
	free_outputs();
}

// returns 1 on success; on failure everything is torn down again
static int setup(const char *want, int verbose)
{
	if (!enum_outputs()) {
		if (verbose)
			fprintf(stderr, "lanlight-capture: no displays found\n");
		return 0;
	}
	int i = find_output(want);
	if (i < 0) {
		if (verbose)
			fprintf(stderr, "lanlight-capture: output '%s' not found (see --list)\n", want);
		teardown();
		return 0;
	}

	// the device has to live on the adapter that drives this output
	D3D_FEATURE_LEVEL fl;
	HRESULT hr = D3D11CreateDevice((IDXGIAdapter *)outs[i].adapter, D3D_DRIVER_TYPE_UNKNOWN,
				       NULL, 0, NULL, 0, D3D11_SDK_VERSION, &dev, &fl, &ctx);
	if (FAILED(hr)) {
		if (verbose)
			fprintf(stderr, "lanlight-capture: D3D11CreateDevice failed (0x%08lx)\n", hr);
		teardown();
		return 0;
	}

	IDXGIDevice *dxgi_dev = NULL;
	if (SUCCEEDED(ID3D11Device_QueryInterface(dev, &IID_IDXGIDevice, (void **)&dxgi_dev))) {
		IDXGIDevice_SetGPUThreadPriority(dxgi_dev, GPU_PRIORITY);
		IDXGIDevice_Release(dxgi_dev);
	}

	IDXGIOutput1 *out1 = NULL;
	hr = IDXGIOutput_QueryInterface(outs[i].output, &IID_IDXGIOutput1, (void **)&out1);
	if (SUCCEEDED(hr)) {
		hr = IDXGIOutput1_DuplicateOutput(out1, (IUnknown *)dev, &dupl);
		IDXGIOutput1_Release(out1);
	}
	if (FAILED(hr)) {
		// E_ACCESSDENIED: secure desktop (UAC / lock screen), retried later.
		// DXGI_ERROR_NOT_CURRENTLY_AVAILABLE: too many duplication clients.
		if (verbose)
			fprintf(stderr, "lanlight-capture: DuplicateOutput failed (0x%08lx)\n", hr);
		teardown();
		return 0;
	}

	DXGI_OUTDUPL_DESC dd;
	IDXGIOutputDuplication_GetDesc(dupl, &dd);
	rotation = dd.Rotation;
	if (verbose)
		fprintf(stderr, "lanlight-capture: capturing %s (%dx%d)\n",
			outs[i].name, outs[i].width, outs[i].height);
	return 1;
}

// (re)create the mip chain and staging textures for a frame of w x h
static int ensure_textures(UINT w, UINT h, DXGI_FORMAT fmt)
{
	if (mip_tex && w == tex_w && h == tex_h)
		return 1;
	release_textures();

	// smallest mip level that still has >= SUB samples per output cell on
	// both axes (e.g. 160x90 for 1440p, 240x135 for 1080p/4K); a bigger
	// level would only mean more bytes to read back. The texture is in the
	// panel's native orientation, so a 90/270 rotated output swaps the axes.
	int rotated = rotation == DXGI_MODE_ROTATION_ROTATE90 ||
		      rotation == DXGI_MODE_ROTATION_ROTATE270;
	UINT need_w = (UINT)((rotated ? out_h : out_w) * SUB);
	UINT need_h = (UINT)((rotated ? out_w : out_h) * SUB);
	UINT level = 0;
	while ((w >> (level + 1)) >= need_w && (h >> (level + 1)) >= need_h)
		level++;

	D3D11_TEXTURE2D_DESC td = {0};
	td.Width = w;
	td.Height = h;
	td.MipLevels = level + 1;
	td.ArraySize = 1;
	td.Format = fmt;
	td.SampleDesc.Count = 1;
	td.Usage = D3D11_USAGE_DEFAULT;
	td.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
	td.MiscFlags = D3D11_RESOURCE_MISC_GENERATE_MIPS;
	if (FAILED(ID3D11Device_CreateTexture2D(dev, &td, NULL, &mip_tex)))
		return 0;
	if (FAILED(ID3D11Device_CreateShaderResourceView(dev, (ID3D11Resource *)mip_tex, NULL, &mip_srv)))
		return 0;

	mip_level = level;
	mip_w = w >> level;
	mip_h = h >> level;
	if (!mip_w) mip_w = 1;
	if (!mip_h) mip_h = 1;

	D3D11_TEXTURE2D_DESC sd = {0};
	sd.Width = mip_w;
	sd.Height = mip_h;
	sd.MipLevels = 1;
	sd.ArraySize = 1;
	sd.Format = fmt;
	sd.SampleDesc.Count = 1;
	sd.Usage = D3D11_USAGE_STAGING;
	sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
	if (FAILED(ID3D11Device_CreateTexture2D(dev, &sd, NULL, &staging)))
		return 0;

	tex_w = w;
	tex_h = h;
	return 1;
}

// logical (as seen on screen) mip coordinate -> texel in the unrotated texture
static const uint8_t *texel(const D3D11_MAPPED_SUBRESOURCE *m, UINT lx, UINT ly)
{
	UINT tx, ty;
	switch (rotation) {
	case DXGI_MODE_ROTATION_ROTATE90:
		tx = ly;
		ty = mip_h - 1 - lx;
		break;
	case DXGI_MODE_ROTATION_ROTATE180:
		tx = mip_w - 1 - lx;
		ty = mip_h - 1 - ly;
		break;
	case DXGI_MODE_ROTATION_ROTATE270:
		tx = mip_w - 1 - ly;
		ty = lx;
		break;
	default:
		tx = lx;
		ty = ly;
	}
	if (tx >= mip_w) tx = mip_w - 1;
	if (ty >= mip_h) ty = mip_h - 1;
	return (const uint8_t *)m->pData + (size_t)ty * m->RowPitch + (size_t)tx * 4;
}

static void sample(const D3D11_MAPPED_SUBRESOURCE *m, uint8_t *frame)
{
	int rotated = rotation == DXGI_MODE_ROTATION_ROTATE90 ||
		      rotation == DXGI_MODE_ROTATION_ROTATE270;
	UINT lw = rotated ? mip_h : mip_w;   // logical (on-screen) size
	UINT lh = rotated ? mip_w : mip_h;
	uint8_t *p = frame;
	for (int oy = 0; oy < out_h; oy++) {
		for (int ox = 0; ox < out_w; ox++) {
			unsigned r = 0, g = 0, b = 0;
			for (int sy = 0; sy < SUB; sy++) {
				UINT ly = (UINT)(((oy * SUB + sy) * 2 + 1) * (uint64_t)lh / (out_h * SUB * 2));
				for (int sx = 0; sx < SUB; sx++) {
					UINT lx = (UINT)(((ox * SUB + sx) * 2 + 1) * (uint64_t)lw / (out_w * SUB * 2));
					const uint8_t *t = texel(m, lx, ly);   // BGRA
					b += t[0];
					g += t[1];
					r += t[2];
				}
			}
			*p++ = (uint8_t)(r / (SUB * SUB));
			*p++ = (uint8_t)(g / (SUB * SUB));
			*p++ = (uint8_t)(b / (SUB * SUB));
		}
	}
}

// 1: frame written, 0: nothing new, -1: lost the duplication (re-setup)
static int grab(UINT timeout_ms, uint8_t *frame, int have_frame)
{
	DXGI_OUTDUPL_FRAME_INFO fi;
	IDXGIResource *res = NULL;
	HRESULT hr = IDXGIOutputDuplication_AcquireNextFrame(dupl, timeout_ms, &fi, &res);
	if (hr == DXGI_ERROR_WAIT_TIMEOUT)
		return 0;
	if (FAILED(hr))
		return -1;

	int ret = 0;
	// LastPresentTime == 0: only the mouse moved, the image is unchanged
	if (fi.LastPresentTime.QuadPart == 0 && have_frame)
		goto done;

	ID3D11Texture2D *src = NULL;
	if (FAILED(IDXGIResource_QueryInterface(res, &IID_ID3D11Texture2D, (void **)&src))) {
		ret = -1;
		goto done;
	}
	D3D11_TEXTURE2D_DESC sd;
	ID3D11Texture2D_GetDesc(src, &sd);
	if (sd.Format != DXGI_FORMAT_B8G8R8A8_UNORM) {
		ID3D11Texture2D_Release(src);
		IDXGIOutputDuplication_ReleaseFrame(dupl);
		SAFE_RELEASE(res);
		die("unsupported desktop format (expected BGRA8)");
	}
	if (!ensure_textures(sd.Width, sd.Height, sd.Format)) {
		ID3D11Texture2D_Release(src);
		ret = -1;
		goto done;
	}
	ID3D11DeviceContext_CopySubresourceRegion(ctx, (ID3D11Resource *)mip_tex, 0, 0, 0, 0,
						  (ID3D11Resource *)src, 0, NULL);
	ID3D11Texture2D_Release(src);
	ID3D11DeviceContext_GenerateMips(ctx, mip_srv);
	ID3D11DeviceContext_CopySubresourceRegion(ctx, (ID3D11Resource *)staging, 0, 0, 0, 0,
						  (ID3D11Resource *)mip_tex, mip_level, NULL);

	D3D11_MAPPED_SUBRESOURCE m;
	// Map waits for the three GPU commands above (a fraction of a ms)
	if (FAILED(ID3D11DeviceContext_Map(ctx, (ID3D11Resource *)staging, 0, D3D11_MAP_READ, 0, &m))) {
		ret = -1;
		goto done;
	}
	// hand the desktop surface back to the compositor before the CPU work
	IDXGIOutputDuplication_ReleaseFrame(dupl);
	SAFE_RELEASE(res);
	sample(&m, frame);
	ID3D11DeviceContext_Unmap(ctx, (ID3D11Resource *)staging, 0);
	return 1;

done:
	IDXGIOutputDuplication_ReleaseFrame(dupl);
	SAFE_RELEASE(res);
	return ret;
}

// ---- main ----------------------------------------------------------------

static void usage(void)
{
	fprintf(stderr,
		"usage: lanlight-capture-win [--output primary|N|NAME] [--fps N] "
		"[--width W] [--height H]\n"
		"       lanlight-capture-win --list\n");
	exit(2);
}

int main(int argc, char **argv)
{
	const char *want = "primary";
	int fps = 12, list = 0;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--list"))
			list = 1;
		else if (i + 1 < argc && !strcmp(argv[i], "--output"))
			want = argv[++i];
		else if (i + 1 < argc && !strcmp(argv[i], "--fps"))
			fps = atoi(argv[++i]);
		else if (i + 1 < argc && !strcmp(argv[i], "--width"))
			out_w = atoi(argv[++i]);
		else if (i + 1 < argc && !strcmp(argv[i], "--height"))
			out_h = atoi(argv[++i]);
		else
			usage();
	}
	if (fps < 1) fps = 1;
	if (fps > 60) fps = 60;
	if (out_w < 1 || out_h < 1 || out_w > 1024 || out_h > 1024)
		die("bad --width/--height");

	// DPI-unaware processes can get a scaled/virtualized view of the outputs
	typedef BOOL(WINAPI * set_ctx_fn)(HANDLE);
	set_ctx_fn set_ctx = (set_ctx_fn)(void *)GetProcAddress(
		GetModuleHandleA("user32.dll"), "SetProcessDpiAwarenessContext");
	if (set_ctx)
		set_ctx((HANDLE)(intptr_t)-4);   // PER_MONITOR_AWARE_V2

	if (list) {
		enum_outputs();
		for (int i = 0; i < n_outs; i++)
			printf("%d\t%s\t%dx%d\t%s\n", i, outs[i].name, outs[i].width,
			       outs[i].height, outs[i].primary ? "primary" : "");
		free_outputs();
		return 0;
	}

	_setmode(_fileno(stdout), _O_BINARY);
	size_t framesize = (size_t)out_w * out_h * 3;
	uint8_t *frame = malloc(framesize);
	if (!frame)
		die("out of memory");

	if (!setup(want, 1)) {
		// a missing output is a config error; anything else may be transient
		if (enum_outputs() && find_output(want) < 0)
			return 1;
		free_outputs();
	}

	double interval = 1000.0 / fps;
	int have_frame = 0, failures = 0;
	for (;;) {
		double t0 = now_ms();
		if (!dupl) {
			// lost the duplication: mode change, UAC prompt, exclusive
			// fullscreen switch, driver reset... keep retrying quietly
			Sleep(failures++ < 4 ? 250 : 1000);
			if (setup(want, failures == 1))
				failures = 0;
			continue;
		}
		int r = grab((UINT)interval, frame, have_frame);
		if (r < 0) {
			teardown();
			continue;
		}
		if (r > 0) {
			have_frame = 1;
			if (fwrite(frame, 1, framesize, stdout) != framesize || fflush(stdout))
				return 0;   // reader went away
		}
		double left = interval - (now_ms() - t0);
		if (left >= 1.0)
			Sleep((DWORD)left);
	}
}
