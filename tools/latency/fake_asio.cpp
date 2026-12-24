// A pretend ASIO driver for testing latency-test without a desk. 40 in, 40 out; each out comes back on the same in.
// Set with environment variables: FAKE_DELAY extra samples, FAKE_TYPE sample format, FAKE_DROP a lost buffer every N,
// FAKE_CABLE 1 filters it, moves it half a sample and adds hiss (type 19 only), FAKE_IN the input it comes back on,
// FAKE_SLIP extra delay after 5 s, FAKE_FIXED one buffer size only, FAKE_DEAD no loop, FAKE_SDK built on Steinberg's header.
#ifdef FAKE_SDK
#include <windows.h>
#include <unknwn.h>
#include "asiosys.h"
#include "asio.h"
#include "iasiodrv.h"
typedef IASIO Base;
typedef ASIOChannelInfo Chan;
typedef ASIOBufferInfo Buf;
typedef ASIOCallbacks Calls;
typedef ASIOClockSource* Clocks;
typedef ASIOSamples* Pos;
typedef ASIOTimeStamp* Stamp;
#define TYPE(x) (ASIOSampleType)(x)
#define CHNUM channelNum
#else
#include "asio_min.h"
typedef IAsio Base;
typedef AsioChannelInfo Chan;
typedef AsioBufferInfo Buf;
typedef AsioCallbacks Calls;
typedef void* Clocks;
typedef void* Pos;
typedef void* Stamp;
#define TYPE(x) (x)
#define CHNUM channel
#endif
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static const CLSID ID = {0x05050505, 0x0505, 0x0505, {5, 5, 5, 5, 5, 5, 5, 5}};
static long env(const char* k, long d) { const char* v = getenv(k); return v ? atol(v) : d; }
static int bytes(long t) { return t == 16 ? 2 : t == 17 ? 3 : t == 20 ? 8 : 4; }

struct Fake final : public Base {
    long refs = 1, size = 0, n = 0, type = env("FAKE_TYPE", 18);
    Buf* b = nullptr;
    std::vector<Buf> mine;
    Calls* cb = nullptr;
    HANDLE th = nullptr;
    volatile bool run = false;
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID, void** p) override { *p = this; AddRef(); return S_OK; }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override { long r = --refs; if (!r) delete this; return r; }
    long init(void*) override { return 1; }
    void getDriverName(char* s) override { strcpy(s, "Fake"); }
    long getDriverVersion() override { return 1; }
    void getErrorMessage(char* s) override { s[0] = 0; }
    long getChannels(long* i, long* o) override { *i = *o = 40; return 0; }
    long getLatencies(long* i, long* o) override { *i = *o = size; return 0; }
    long getBufferSize(long* lo, long* hi, long* p, long* g) override {
        if (long f = env("FAKE_FIXED", 0)) { *lo = *hi = *p = f; *g = 0; }
        else { *lo = 32; *hi = 2048; *p = 256; *g = -1; }
        return 0;
    }
    long canSampleRate(double) override { return 0; }
    long getSampleRate(double* r) override { *r = 48000; return 0; }
    long setSampleRate(double) override { return 0; }
    long getClockSources(Clocks, long*) override { return -1000; }
    long setClockSource(long) override { return -1000; }
    long getSamplePosition(Pos, Stamp) override { return -1000; }
    long getChannelInfo(Chan* c) override { c->type = TYPE(type); c->isActive = 0; strcpy(c->name, "ch"); return 0; }
    long createBuffers(Buf* i, long count, long s, Calls* c) override {
        n = count; size = s; cb = c;
        for (long k = 0; k < n; k++) for (int h = 0; h < 2; h++) i[k].buffers[h] = calloc(s, bytes(type));
        mine.assign(i, i + n); b = mine.data();
        return 0;
    }
    long disposeBuffers() override { for (auto& k : mine) for (int h = 0; h < 2; h++) free(k.buffers[h]); mine.clear(); return 0; }
    long controlPanel() override { return 0; }
    long future(long, void*) override { return -1000; }
    long outputReady() override { return -1000; }
    static DWORD WINAPI body(void* p) { ((Fake*)p)->loop(); return 0; }
    long start() override { run = true; th = CreateThread(nullptr, 0, body, this, 0, nullptr); return 0; }
    long stop() override { run = false; if (th) { WaitForSingleObject(th, INFINITE); CloseHandle(th); th = nullptr; } return 0; }
    void loop() {
        long out = -1, w = bytes(type), extra = env("FAKE_DELAY", 100), drop = env("FAKE_DROP", 0), slip = env("FAKE_SLIP", 0), dead = env("FAKE_DEAD", 0), cable = env("FAKE_CABLE", 0), back = env("FAKE_IN", 0);
        for (long k = 0; k < n; k++) if (!b[k].isInput) out = k;
        const long L = 1 << 17;
        std::vector<char> line(L * w, 0);
        LARGE_INTEGER f, t0, t;
        QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t0);
        for (long long k = 0; run; k++) {
            for (;;) {
                QueryPerformanceCounter(&t);
                if ((double)(t.QuadPart - t0.QuadPart) / f.QuadPart * 48000 >= (double)(k + 1) * size || !run) break;
                Sleep(1);
            }
            int h = k & 1;
            long d = 2 * size + extra + (k * size > 5 * 48000 ? slip : 0);
            for (long c = 0; c < n; c++) {
                if (!b[c].isInput) continue;
                bool on = !dead && b[c].CHNUM == (back ? back - 1 : b[out].CHNUM);
                for (long i = 0; i < size; i++) {
                    char* to = (char*)b[c].buffers[h] + i * w;
                    if (on && cable) {
                        static const float t[5] = {0.08f, 0.45f, 0.45f, -0.12f, 0.05f};
                        float y = 0;
                        for (int j = 0; j < 5; j++) y += t[j] * ((float*)line.data())[(k * size + i - d - j + 2 + L) & (L - 1)];
                        *(float*)to = y * 0.7f + ((rand() % 2001) - 1000) * 2e-7f;
                    } else if (on) memcpy(to, &line[((k * size + i - d) & (L - 1)) * w], w); else memset(to, 0, w);
                }
            }
            cb->bufferSwitch(h, (decltype(b[0].isInput))1);
            for (long i = 0; i < size; i++) {
                char* to = &line[((k * size + i) & (L - 1)) * w];
                if (drop && k % drop == drop - 1) memset(to, 0, w); else memcpy(to, (char*)b[out].buffers[h] + i * w, w);
            }
        }
    }
};
struct Factory : public IClassFactory {
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID, void** p) override { *p = this; return S_OK; }
    ULONG STDMETHODCALLTYPE AddRef() override { return 2; }
    ULONG STDMETHODCALLTYPE Release() override { return 1; }
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown*, REFIID, void** p) override { *p = static_cast<Base*>(new Fake); return S_OK; }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL) override { return S_OK; }
};
static Factory F;
extern "C" __declspec(dllexport) HRESULT STDMETHODCALLTYPE DllGetClassObject(REFCLSID c, REFIID, void** p) {
    if (memcmp(&c, &ID, sizeof ID)) return CLASS_E_CLASSNOTAVAILABLE;
    *p = &F;
    return S_OK;
}
extern "C" __declspec(dllexport) HRESULT STDMETHODCALLTYPE DllCanUnloadNow() { return S_FALSE; }
