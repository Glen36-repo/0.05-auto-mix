// 0.05 LATENCY TEST: how long the 24R's or Studio 192's USB takes, there and back, and whether it drops out.
// Plays quiet noise out of one USB channel, finds it coming back in, and times it.
// It never talks to the desk itself: no faders, no settings. See README.md.
#include "asio_min.h"

#include <atomic>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>
#include <vector>

static const char* VERSION = "1.1";
static const int MAX_DELAY = 9600;   // longest delay looked for, in samples (200 ms at 48 kHz)
static const int WINDOW = 2048;      // how much sound is compared to find it
static const double LEVEL = 0.05;    // noise peak: -26 dBFS

// ---------- printing to the window and the report ----------
static FILE* report = nullptr;
static void say(const char* f, ...) {
    va_list a;
    va_start(a, f);
    vprintf(f, a);
    va_end(a);
    fflush(stdout);
    if (report) {
        va_start(a, f);
        vfprintf(report, f, a);
        va_end(a);
        fflush(report);
    }
}

// ---------- the noise: the same for a given sample number every time, so it can be recognised anywhere ----------
static inline float noise(int64_t i) {
    if (i < 0) return 0;
    uint64_t z = (uint64_t)i * 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    z ^= z >> 31;
    return (float)(((double)(z & 0xFFFFFF) / 0x7FFFFF - 1.0) * LEVEL);
}

// ---------- sample formats ----------
static int width(long t) {
    switch (t) {
        case 16: return 2;
        case 17: return 3;
        case 18: case 19: case 24: case 25: case 26: case 27: return 4;
        case 20: return 8;
    }
    return 0;
}
static double full_scale(long t) {  // the 32-bit ones that hold fewer bits
    return t == 24 ? 32768.0 : t == 25 ? 131072.0 : t == 26 ? 524288.0 : t == 27 ? 8388608.0 : 2147483648.0;
}
static float get(const void* p, long t, long i) {
    switch (t) {
        case 16: return ((const int16_t*)p)[i] / 32768.f;
        case 17: {
            const uint8_t* b = (const uint8_t*)p + 3 * i;
            return (float)((int32_t)((uint32_t)b[0] << 8 | (uint32_t)b[1] << 16 | (uint32_t)b[2] << 24) / 2147483648.0);
        }
        case 19: return ((const float*)p)[i];
        case 20: return (float)((const double*)p)[i];
        default: return (float)(((const int32_t*)p)[i] / full_scale(t));
    }
}
static void put(void* p, long t, long i, float v) {
    switch (t) {
        case 16: ((int16_t*)p)[i] = (int16_t)lrint(v * 32767); break;
        case 17: {
            int32_t x = (int32_t)lrint(v * 8388607.0);
            uint8_t* b = (uint8_t*)p + 3 * i;
            b[0] = (uint8_t)x; b[1] = (uint8_t)(x >> 8); b[2] = (uint8_t)(x >> 16);
            break;
        }
        case 19: ((float*)p)[i] = v; break;
        case 20: ((double*)p)[i] = v; break;
        default: ((int32_t*)p)[i] = (int32_t)llrint(v * (full_scale(t) - 1)); break;
    }
}

// ---------- the running stream ----------
static const int64_t RING = 1 << 19;  // about 11 s for each channel listened to
struct Stream {
    std::vector<AsioBufferInfo> bufs;
    std::vector<long> types;
    int ins = 0;                      // the first `ins` of bufs are inputs, the rest is the one output
    long size = 0;
    std::vector<std::vector<float>> ring;
    std::atomic<int64_t> done{0};     // samples so far
    std::atomic<int> overloads{0}, resets{0}, late{0};
    double busy = 0, freq = 1;        // seconds of pretend plugin work per buffer
    int64_t last = 0;
    bool ready = false;
    IAsio* drv = nullptr;
};
static Stream S;

static int64_t ticks() {
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return t.QuadPart;
}
static void on_buffer(long half, long) {
    int64_t t0 = ticks(), at = S.done.load(std::memory_order_relaxed);
    for (int c = 0; c < S.ins; c++)
        for (long i = 0; i < S.size; i++)
            S.ring[c][(at + i) & (RING - 1)] = get(S.bufs[c].buffers[half], S.types[c], i);
    for (long i = 0; i < S.size; i++) put(S.bufs[S.ins].buffers[half], S.types[S.ins], i, noise(at + i));
    S.done.store(at + S.size, std::memory_order_release);
    while ((ticks() - t0) / S.freq < S.busy) YieldProcessor();  // where the plugins would be working
    if (S.ready) S.drv->outputReady();
}
static void* on_buffer_time(void*, long half, long direct) { on_buffer(half, direct); return nullptr; }
static void on_rate(double) { S.resets++; }
static long on_message(long selector, long value, void*, double*) {
    switch (selector) {
        case 1: return value == 2 || value == 3 || value == 5 || value == 6 || value == 15;
        case 2: return 2;
        case 3: S.resets++; return 1;
        case 5: S.overloads++; return 1;
        case 6: return 1;
        case 15: S.overloads++; return 1;
    }
    return 0;
}
static AsioCallbacks CB = {on_buffer, on_rate, on_message, on_buffer_time};

static void wait_ms(int ms) {  // some drivers need their window messages passed on
    DWORD end = GetTickCount() + ms;
    for (;;) {
        MSG m;
        while (PeekMessageA(&m, nullptr, 0, 0, PM_REMOVE)) { TranslateMessage(&m); DispatchMessageA(&m); }
        int left = (int)(end - GetTickCount());
        if (left <= 0) return;
        MsgWaitForMultipleObjects(0, nullptr, FALSE, left < 20 ? left : 20, QS_ALLINPUT);
    }
}

// ---------- the driver ----------
struct Found { std::string name; CLSID id; };
static std::vector<Found> drivers() {
    std::vector<Found> out;
    HKEY k;
    if (RegOpenKeyExA(HKEY_LOCAL_MACHINE, "SOFTWARE\\ASIO", 0, KEY_READ, &k)) return out;
    char name[256];
    for (DWORD i = 0, n; n = sizeof name, !RegEnumKeyExA(k, i, name, &n, nullptr, nullptr, nullptr, nullptr); i++) {
        HKEY d;
        if (RegOpenKeyExA(k, name, 0, KEY_READ, &d)) continue;
        wchar_t id[64] = {0};
        DWORD len = sizeof id - 2;
        CLSID c;
        if (!RegQueryValueExW(d, L"CLSID", nullptr, nullptr, (BYTE*)id, &len) && CLSIDFromString(id, &c) == S_OK) out.push_back({name, c});
        RegCloseKey(d);
    }
    RegCloseKey(k);
    return out;
}
static IAsio* open_driver(const Found& f) {
    IAsio* a = nullptr;
    HRESULT h = CoCreateInstance(f.id, nullptr, CLSCTX_INPROC_SERVER, f.id, (void**)&a);
    if (h != S_OK || !a) { say("Can't load %s (0x%08lx).\n", f.name.c_str(), (unsigned long)h); return nullptr; }
    if (!a->init(GetDesktopWindow())) {
        char why[256] = {0};
        a->getErrorMessage(why);
        say("%s won't start: %s\nIs the desk on and plugged in by USB? Is another program using it?\n", f.name.c_str(), why[0] ? why : "no reason given");
        a->Release();
        return nullptr;
    }
    return a;
}
static bool begin(IAsio* a, const std::vector<int>& ins, int out, long size, double rate, double load) {
    S.bufs.clear(); S.types.clear();
    for (int c : ins) S.bufs.push_back({1, c, {nullptr, nullptr}});
    S.bufs.push_back({0, out, {nullptr, nullptr}});
    for (auto& b : S.bufs) {
        AsioChannelInfo ci = {};
        ci.channel = b.channel; ci.isInput = b.isInput;
        if (a->getChannelInfo(&ci) || !width(ci.type)) { say("The driver uses a sound format this tool doesn't know (%ld).\n", ci.type); return false; }
        S.types.push_back(ci.type);
    }
    S.ins = (int)ins.size(); S.size = size; S.drv = a; S.ready = false;
    S.ring.assign(ins.size(), std::vector<float>(RING, 0.f));
    S.done = 0; S.overloads = 0; S.resets = 0;
    LARGE_INTEGER f;
    QueryPerformanceFrequency(&f);
    S.freq = (double)f.QuadPart;
    S.busy = load * size / rate;
    if (long e = a->createBuffers(S.bufs.data(), (long)S.bufs.size(), size, &CB)) { say("The driver refused %ld samples (error %ld).\n", size, e); return false; }
    for (size_t i = 0; i < S.bufs.size(); i++)
        for (int h = 0; h < 2; h++) memset(S.bufs[i].buffers[h], 0, (size_t)size * width(S.types[i]));
    S.ready = a->outputReady() == 0;
    if (long e = a->start()) { say("The driver didn't start (error %ld).\n", e); a->disposeBuffers(); return false; }
    return true;
}
static void end(IAsio* a) { a->stop(); a->disposeBuffers(); }

// ---------- the sums ----------
// Best match for `got`, whose first sample is number `at`. Returns how alike (0 to 1); the delay and level come back too.
static double match(const float* got, int64_t at, int& delay, double& gain) {
    double energy = 0;
    for (int i = 0; i < WINDOW; i++) energy += (double)got[i] * got[i];
    if (energy < 1e-9 * WINDOW * LEVEL * LEVEL) return 0;
    std::vector<float> n(WINDOW + MAX_DELAY);
    for (int i = 0; i < WINDOW + MAX_DELAY; i++) n[i] = noise(at - MAX_DELAY + i);
    double best = 0;
    for (int d = 0; d < MAX_DELAY; d++) {
        const float* e = &n[MAX_DELAY - d];
        float xy = 0, yy = 0;
        for (int i = 0; i < WINDOW; i++) { xy += got[i] * e[i]; yy += e[i] * e[i]; }
        double r = yy > 0 ? fabs(xy) / sqrt(energy * yy) : 0;
        if (r > best) { best = r; delay = d; gain = xy / yy; }
    }
    return best;
}
// A cable loop comes back filtered by the converters. Learn that filter from 3 s of it, so dropouts still stand out.
static const int PRE = 24, TAPS = 96;
struct Shape { std::vector<float> h; int delay = 0; double left = 1; };  // left: share of the sound it can't explain
static double expect(const Shape& s, int64_t i) {
    if (s.h.size() == 1) return s.h[0] * noise(i - s.delay);
    double y = 0;
    for (int k = 0; k < TAPS; k++) y += s.h[k] * noise(i - s.delay + PRE - k);
    return y;
}
static void predict(const Shape& s, int64_t at, int n, float* to) {
    if (s.h.size() == 1) { for (int i = 0; i < n; i++) to[i] = (float)expect(s, at + i); return; }
    std::vector<float> x(n + TAPS);
    for (int i = 0; i < n + TAPS; i++) x[i] = noise(at - s.delay + PRE - TAPS + 1 + i);
    for (int i = 0; i < n; i++) {
        float y = 0;
        for (int k = 0; k < TAPS; k++) y += s.h[k] * x[i + TAPS - 1 - k];
        to[i] = y;
    }
}
static Shape learn(const std::vector<float>& got, int64_t at, int delay) {
    Shape s;
    s.delay = delay;
    s.h.assign(TAPS, 0.f);
    int n = (int)got.size();
    std::vector<float> x(n + TAPS), res(got), p(n);
    for (int i = 0; i < n + TAPS; i++) x[i] = noise(at - delay + PRE - TAPS + 1 + i);
    double power = LEVEL * LEVEL / 3, all = 0, left = 0;
    for (int go = 0; go < 4; go++) {  // each go mops up what the last one left
        std::vector<float> add(TAPS);
        for (int k = 0; k < TAPS; k++) {
            float xy = 0;
            const float* e = &x[TAPS - 1 - k];
            for (int i = 0; i < n; i++) xy += res[i] * e[i];
            add[k] = (float)(xy / (n * power));
        }
        for (int k = 0; k < TAPS; k++) s.h[k] += add[k];
        predict(s, at, n, p.data());
        for (int i = 0; i < n; i++) res[i] = got[i] - p[i];
    }
    for (int i = 0; i < n; i++) { all += (double)got[i] * got[i]; left += (double)res[i] * res[i]; }
    s.left = left / all;
    return s;
}
static void copy(int c, int64_t at, int n, float* to) { for (int i = 0; i < n; i++) to[i] = S.ring[c][(at + i) & (RING - 1)]; }

struct Result { long size; bool ok = false, clean = false, cable = false; double ms = 0, secs = 0, level = 0; int samples = 0, drops = 0, slips = 0, overloads = 0; long said = 0; bool reset = false; };

// Listen on one input for `secs`: time it, then count every block that doesn't come back as it was sent.
static Result listen(IAsio* a, int in, int out, long size, double rate, double load, double secs, bool soak) {
    Result r;
    r.size = size;
    if (!begin(a, {in}, out, size, rate, load)) return r;
    long li = 0, lo = 0;
    if (!a->getLatencies(&li, &lo)) r.said = li + lo;
    DWORD t0 = GetTickCount();
    while (S.done < MAX_DELAY + WINDOW + (int64_t)rate && GetTickCount() - t0 < 6000) wait_ms(20);
    int64_t at = S.done - WINDOW;
    if (at < MAX_DELAY) { end(a); say("  No sound came through the driver.\n"); return r; }
    std::vector<float> x(WINDOW);
    copy(0, at, WINDOW, x.data());
    int delay = 0;
    double gain = 0, alike = match(x.data(), at, delay, gain);
    if (alike < 0.5) { end(a); say("  Lost the noise at %ld samples.\n", size); return r; }
    r.ok = true; r.samples = delay; r.ms = 1000.0 * delay / rate; r.level = 20 * log10(fabs(gain)); r.clean = alike > 0.999;
    Shape shape;
    shape.delay = delay;
    shape.h = {(float)gain};
    double limit = 0.01;
    if (!r.clean) {
        r.cable = true;
        int n = (int)(3 * rate);
        std::vector<float> long_x(n);
        DWORD t1 = GetTickCount();
        while (S.done < MAX_DELAY + n + (int64_t)rate && GetTickCount() - t1 < 6000) wait_ms(20);
        int64_t from = S.done - n;
        copy(0, from, n, long_x.data());
        shape = learn(long_x, from, delay);
        limit = shape.left * 4 > 0.05 ? shape.left * 4 : 0.05;
        r.clean = shape.left < 0.05;
    }
    if (!r.clean) { end(a); r.overloads = S.overloads; return r; }
    const int B = 256;
    float y[B], want[B];
    int bad_run = 0;
    int64_t from = S.done.load(), pos = from, total = (int64_t)(secs * rate), told = 0;
    int64_t minute = (int64_t)(60 * rate), stuck = pos;
    DWORD moved = GetTickCount();
    while (pos - from < total) {
        int64_t have = S.done.load(std::memory_order_acquire);
        if (have != stuck) { stuck = have; moved = GetTickCount(); }
        else if (GetTickCount() - moved > 3000) { say("  The sound stopped after %.0f seconds.\n", (pos - from) / rate); r.drops++; break; }
        if (have - pos > RING - 65536) pos = have - 65536;  // this program fell behind, not the driver
        while (have - pos >= B && pos - from < total) {
            copy(0, pos, B, y);
            predict(shape, pos, B, want);
            double err = 0, sig = 0;
            for (int i = 0; i < B; i++) {
                double e = want[i];
                err += (y[i] - e) * (y[i] - e);
                sig += e * e;
            }
            if (err > limit * sig) {
                if (!bad_run) {
                    r.drops++;
                    if (soak) say("  %7.1f min: dropout %d\n", (pos - from) / rate / 60, r.drops);
                }
                if (++bad_run >= 16 && bad_run % 16 == 0) {  // not a click: has the timing moved?
                    copy(0, pos - WINDOW + B, WINDOW, x.data());
                    int d = 0;
                    double g = 0;
                    if (match(x.data(), pos - WINDOW + B, d, g) > (r.cable ? 0.5 : 0.99) && d != delay) {
                        r.slips++;
                        say("  Timing moved from %.2f to %.2f ms.\n", 1000.0 * delay / rate, 1000.0 * d / rate);
                        delay = d; shape.delay = d; bad_run = 0;
                        if (!r.cable) shape.h[0] = (float)g;
                        if (1000.0 * d / rate > r.ms) { r.samples = d; r.ms = 1000.0 * d / rate; }
                    }
                }
            } else bad_run = 0;
            pos += B;
        }
        if (soak && (pos - from) / minute > told) {
            told = (pos - from) / minute;
            if (told % 5 == 0 || told == 1) say("  %7lld min: %d dropouts\n", (long long)told, r.drops);
        }
        if (S.resets) { r.reset = true; break; }
        wait_ms(10);
    }
    r.secs = (pos - from) / rate;
    r.overloads = S.overloads;
    end(a);
    return r;
}

// Which input does the noise come back on? -1: none.
static int find_loop(IAsio* a, int ins, int out, long size, double rate) {
    std::vector<int> all;
    for (int i = 0; i < ins; i++) all.push_back(i);
    if (!begin(a, all, out, size, rate, 0)) return -2;
    DWORD t0 = GetTickCount();
    while (S.done < MAX_DELAY + WINDOW + (int64_t)rate && GetTickCount() - t0 < 6000) wait_ms(20);
    int64_t at = S.done - WINDOW;
    std::vector<std::vector<float>> x(ins, std::vector<float>(WINDOW));
    if (at >= MAX_DELAY) for (int c = 0; c < ins; c++) copy(c, at, WINDOW, x[c].data());
    end(a);
    if (at < MAX_DELAY) { say("The driver started but no sound came through.\n"); return -2; }
    int best = -1;
    double most = 0.5;
    if (out < ins) {  // its own channel first: Main or a mix can carry the noise too
        int d; double g;
        if (match(x[out].data(), at, d, g) > 0.999) return out;
    }
    for (int c = 0; c < ins; c++) {
        int d; double g, r = match(x[c].data(), at, d, g);
        if (r > most) { most = r; best = c; }
    }
    return best;
}

static bool allowed(long n, long lo, long hi, long step) {
    if (n < lo || n > hi) return false;
    if (step > 0) return (n - lo) % step == 0;
    if (step < 0) return (n & (n - 1)) == 0;
    return n == lo || n == hi;
}

// ---------- asking ----------
static bool quiet = false;  // --yes: take the default for every question
static std::string ask(const char* q, const char* fallback) {
    printf("%s", q);
    fflush(stdout);
    char line[256];
    if (quiet) { printf("%s\n", fallback); return fallback; }
    if (!fgets(line, sizeof line, stdin)) return fallback;
    std::string s(line);
    while (!s.empty() && isspace((unsigned char)s.back())) s.pop_back();
    return s.empty() ? fallback : s;
}
static int bye(int code) {
    if (!quiet) ask("\nPress Enter to close.", "");
    return code;
}

int main(int argc, char** argv) {
    int channel = 0;
    double load = 0.3, secs = 20, soak = 0;
    long only = 0;
    std::string want;
    for (int i = 1; i < argc; i++) {
        std::string k = argv[i];
        auto next = [&]() { return std::string(i + 1 < argc ? argv[++i] : ""); };
        if (k == "--yes") quiet = true;
        else if (k == "--channel") channel = atoi(next().c_str());
        else if (k == "--load") load = atof(next().c_str()) / 100;
        else if (k == "--seconds") secs = atof(next().c_str());
        else if (k == "--soak") soak = atof(next().c_str());
        else if (k == "--buffer") only = atol(next().c_str());
        else if (k == "--driver") want = next();
        else { printf("latency-test [--channel 26] [--buffer 64] [--seconds 20] [--soak MINUTES] [--load 30] [--driver NAME] [--yes]\n"); return k == "--help" ? 0 : 2; }
    }
    char stamp[32], file[MAX_PATH + 64], path[MAX_PATH];
    time_t now = time(nullptr);
    strftime(stamp, sizeof stamp, "%Y-%m-%d %H.%M.%S", localtime(&now));
    GetModuleFileNameA(nullptr, path, MAX_PATH);
    if (char* slash = strrchr(path, '\\')) *slash = 0;
    snprintf(file, sizeof file, "%s\\Latency result %s.txt", path, stamp);
    report = fopen(file, "w");
    if (!report && GetTempPathA(MAX_PATH, path)) {
        snprintf(file, sizeof file, "%sLatency result %s.txt", path, stamp);
        report = fopen(file, "w");
    }
    say("0.05 LATENCY TEST %s   %s\n\n", VERSION, stamp);

    CoInitialize(nullptr);
    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
    auto found = drivers();
    if (found.empty()) { say("No ASIO driver on this PC. Install Universal Control, then try again.\n"); return bye(1); }
    int pick = -1, fits = 0;
    for (size_t i = 0; i < found.size(); i++) {
        std::string n = found[i].name, w = want.empty() ? "presonus" : want;
        for (auto* s : {&n, &w}) for (auto& ch : *s) ch = (char)tolower((unsigned char)ch);
        if (n.find(w) == std::string::npos && !(want.empty() && (n.find("studiolive") != std::string::npos || n.find("studio 192") != std::string::npos))) continue;
        if (!fits++) pick = (int)i;
    }
    if (fits != 1) {
        printf("Which one are you testing?\n");
        for (size_t i = 0; i < found.size(); i++) printf("  %d. %s\n", (int)i + 1, found[i].name.c_str());
        pick = atoi(ask("Number: ", "0").c_str()) - 1;
        if (pick < 0 || pick >= (int)found.size()) { say("No driver picked.\n"); return bye(1); }
        printf("\n");
    }
    bool desk = found[pick].name.find("192") == std::string::npos;  // the 24R loops inside itself, the Studio 192 needs a cable

    if (!quiet) {
        printf("BEFORE YOU START\n"
               "  1. Amps and speakers OFF. In-ears and headphones OFF your head. This plays noise.\n"
               "  2. Close Capture, Studio One and anything else using its sound.\n");
        if (desk) printf("  3. In Universal Control, on a spare channel (26 unless you say): input source USB,\n"
                         "     Digital Send Options Pre, fader down, muted.\n\n");
        else printf("  3. Run a cable from a line output to a LINE input (3 to 8). 48V off. Turn that input down in its own mixer.\n\n");
        if (!channel) channel = atoi(ask(desk ? "Channel to test on (Enter for 26): " : "Which output is the cable in? (Enter for 3): ", "0").c_str());
        printf("\n  1. Quick test: every buffer size, about 2 minutes\n  2. Long test: one buffer size, looking for dropouts\n");
        if (ask("Number (Enter for 1): ", "1") == "2") {
            only = atol(ask("Buffer size, 32, 64, 128 or 256 (Enter for 64): ", "64").c_str());
            soak = atof(ask("Minutes (Enter for 120): ", "120").c_str());
        }
        ask("\nAmps off and in-ears out? Press Enter to start the noise.", "");
        printf("\n");
    }

    if (!channel) channel = desk ? 26 : 3;
    IAsio* a = open_driver(found[pick]);
    if (!a) return bye(1);
    long ins = 0, outs = 0, lo = 0, hi = 0, pref = 0, step = 0;
    double rate = 0;
    a->getChannels(&ins, &outs);
    a->getBufferSize(&lo, &hi, &pref, &step);
    a->getSampleRate(&rate);
    if (rate < 8000) rate = 48000;
    say("Driver:      %s\nChannels:    %ld in, %ld out\nSample rate: %.1f kHz\nBuffers:     %ld to %ld, set to %ld now\nPlugins:     pretending to use %.0f%% of the time available\n\n",
        found[pick].name.c_str(), ins, outs, rate / 1000, lo, hi, pref, load * 100);
    if (channel < 1 || channel > outs) { say("There is no channel %d.\n", channel); a->Release(); return bye(1); }

    int in = find_loop(a, (int)ins, channel - 1, pref, rate);
    if (in < 0) {
        if (in == -1 && !desk) {
            say("The noise didn't come back from output %d. Check the cable, and that the input isn't turned right down.\nIts outputs, in the driver's order:\n", channel);
            for (long o = 0; o < outs; o++) {
                AsioChannelInfo ci = {};
                ci.channel = o;
                if (!a->getChannelInfo(&ci)) say("  %ld. %.31s\n", o + 1, ci.name);
            }
        } else if (in == -1)
            say("The noise didn't come back. In Universal Control, check channel %d:\n"
                "  - Input source is USB.\n"
                "  - Digital Send Options is Pre, not Analog.\n"
                "  - It's the 24R that is plugged in by USB, and its USB sends are on their normal patching.\n", channel);
        a->Release();
        return bye(1);
    }
    say("Loop found:  out on %d, back on %d\n\n", channel, in + 1);

    std::vector<long> sizes;
    if (only) {
        if (allowed(only, lo, hi, step)) sizes.push_back(only);
        else say("The driver only offers its current size, %ld. To test %ld, set it in Universal Control first.\n\n", pref, only);
    } else
        for (long n : {32L, 64L, 128L, 256L}) if (allowed(n, lo, hi, step)) sizes.push_back(n);
    if (sizes.empty()) sizes.push_back(pref);

    std::vector<Result> all;
    for (long n : sizes) {
        say("Testing %ld samples%s\n", n, soak ? "" : "...");
        Result r;
        for (int go = 0; go < 2; go++) {  // a driver may ask to be reopened after a change of size
            r = listen(a, in, channel - 1, n, rate, load, soak ? soak * 60 : secs, soak > 0);
            if (r.ok && !r.reset) break;
            if (go) break;
            a->Release();
            wait_ms(500);
            if (!(a = open_driver(found[pick]))) return bye(1);
        }
        all.push_back(r);
        wait_ms(200);
    }
    a->Release();

    say("\nBuffer   There and back   Dropouts\n");
    const Result* best = nullptr;
    for (auto& r : all) {
        if (!r.ok) { say("%6ld   didn't work\n", r.size); continue; }
        say("%6ld   %8.2f ms      ", r.size, r.ms);
        if (!r.clean) say("can't tell");
        else {
            say("%d in %.0f %s", r.drops, r.secs >= 120 ? r.secs / 60 : r.secs, r.secs >= 120 ? "min" : "s");
            if (r.reset) say(", cut short: the driver reset");
        }
        say("\n");
        if (r.clean && !r.drops && !r.reset && (!best || r.ms < best->ms)) best = &r;
    }
    bool unclean = false;
    for (auto& r : all) unclean |= r.ok && !r.clean;
    if (unclean) say("\nThe noise came back changed, too much to count dropouts. It may be going through an EQ, a compressor or a very noisy input.\n");
    if (best) {
        say("\nBest: %ld samples, %.2f ms, no dropouts.\n", best->size, best->ms);
        if (best->ms <= 6) say("GOOD. Fast enough for live vocals.\n");
        else if (best->ms <= 10) say("OK for vocals in the PA, as long as the monitors stay on the dry channels.\n");
        else say("SLOW. The PA vocal would be noticeably behind. Try a smaller buffer first.\n");
    } else if (!unclean) say("\nNo size ran clean. Close other programs, plug straight into the PC (no hub), then try again.\n");
    if (all.size() == 1 && !soak && lo == hi) say("The driver only offered one size. Change it in Universal Control and run this again to compare.\n");
    say("Plugins with their own delay add to this.\n");
    bool cable = false;
    for (auto& r : all) cable |= r.cable;
    if (cable) say("Measured through a cable, so this includes the converters both ways.\n");
    if (desk) printf("\nPut channel %d's input source back to what it was.", channel);
    printf("\nSaved: %s\n", report ? file : "nowhere, couldn't write a file");
    if (report) { fclose(report); report = nullptr; }
    return bye(best ? 0 : 3);
}
