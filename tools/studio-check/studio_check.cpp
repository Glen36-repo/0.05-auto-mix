// 0.05 STUDIO 192 CHECK: can AUTO MIX follow the Studio 192 the way it follows the 24R?
// Finds what Universal Control offers on this PC and the network, reads the settings and listens while faders are moved by hand.
// It only listens. There is no code in here that changes a setting. Access codes are dropped, never saved. See README.md.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <iphlpapi.h>
#include <tlhelp32.h>
#include <zlib.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

typedef std::string Str;
static const int DISCOVERY = 47809;
static FILE* report = nullptr;

static void say(const char* f, ...) {
    va_list a;
    va_start(a, f); vprintf(f, a); va_end(a);
    fflush(stdout);
    if (report) { va_start(a, f); vfprintf(report, f, a); va_end(a); fflush(report); }
}
static void note(const char* f, ...) {  // report only
    if (!report) return;
    va_list a;
    va_start(a, f); vfprintf(report, f, a); va_end(a);
}
static Str lower(Str s) { for (auto& c : s) c = (char)tolower((unsigned char)c); return s; }
static bool secret(const Str& key) {
    Str k = lower(key);
    if (k.rfind("permissions", 0) == 0 || k.find("/permissions") != Str::npos) return true;
    for (const char* w : {"passw", "passcode", "access_code", "accesscode", "pincode", "token", "wifi", "ssid", "wpa"}) if (k.find(w) != Str::npos) return true;
    return false;
}
static Str printable(const Str& s) { Str o; for (unsigned char c : s) o += c < 32 || c == 127 ? '.' : (char)c; return o; }

// ---------- packets ----------
static Str packet(const char* code, const Str& data) {
    uint16_t n = (uint16_t)(6 + data.size());
    Str p("UC\0\1", 4);
    p += (char)(n & 255); p += (char)(n >> 8);
    p.append(code, 2);
    p.append("\x68\0\x65\0", 4);
    return p + data;
}
static Str json_packet(const Str& j) {
    Str d;
    d += (char)(j.size() & 255); d += (char)(j.size() >> 8); d += '\0'; d += '\0';
    return packet("JM", d + j);
}
static uint32_t u32(const Str& s, size_t i) { uint32_t v = 0; if (i + 4 <= s.size()) memcpy(&v, &s[i], 4); return v; }
static uint16_t u16(const Str& s, size_t i) { uint16_t v = 0; if (i + 2 <= s.size()) memcpy(&v, &s[i], 2); return v; }

struct Splitter {
    Str buf;
    std::vector<std::pair<Str, Str>> feed(const char* d, int n) {
        buf.append(d, n);
        std::vector<std::pair<Str, Str>> out;
        const Str magic("UC\0\1", 4);
        while (buf.size() >= 6) {
            if (buf.compare(0, 4, magic)) {
                size_t i = buf.find(magic, 1);
                if (i == Str::npos) { buf = buf.substr(buf.size() - 3); break; }
                buf = buf.substr(i);
                continue;
            }
            size_t len = 6 + u16(buf, 4);
            if (buf.size() < len) break;
            if (len >= 12) out.push_back({buf.substr(6, 2), buf.substr(12, len - 12)});
            buf = buf.substr(len);
        }
        return out;
    }
};

// ---------- the settings: a tree of "children" and "values" ----------
struct Tree {
    const Str& b;
    size_t i = 0;
    std::map<Str, Str> out;
    Str id;
    explicit Tree(const Str& s) : b(s) {}
    [[noreturn]] void bad(const char* w) { char m[96]; snprintf(m, sizeof m, "%s at %u of %u", w, (unsigned)i, (unsigned)b.size()); throw std::runtime_error(m); }
    unsigned char at() { if (i >= b.size()) bad("cut short"); return (unsigned char)b[i]; }
    uint64_t big(int n) { if (i + n > b.size()) bad("cut short"); uint64_t v = 0; while (n--) v = v << 8 | (unsigned char)b[i++]; return v; }
    double num(bool& whole) {
        whole = true;
        switch (at()) {
            case 'i': i++; return (int8_t)big(1);
            case 'U': i++; return (double)big(1);
            case 'I': i++; return (int16_t)big(2);
            case 'l': i++; return (int32_t)big(4);
            case 'L': i++; return (double)(int64_t)big(8);
            case 'd': { i++; whole = false; uint32_t v = (uint32_t)big(4); float f; memcpy(&f, &v, 4); return f; }
            case 'D': { i++; whole = false; uint64_t v = big(8); double f; memcpy(&f, &v, 8); return f; }
        }
        bad("unknown type");
    }
    Str text() { bool w; double n = num(w); if (n < 0 || i + (size_t)n > b.size()) bad("bad text"); Str s = b.substr(i, (size_t)n); i += (size_t)n; return s; }
    void keep(const Str& key, const Str& v) { if (!key.empty() && !secret(key)) out[key] = v; }
    // where: the key so far. kind: 0 a node, 1 inside "children", 2 inside "values", 3 anything else
    void value(const Str& where, int kind, int deep = 0) {
        if (deep > 60) bad("too deep");
        unsigned char t = at();
        if (t == '{') {
            i++;
            while (at() != '}') {
                Str k = text();
                if (kind == 0 && k == "children") value(where, 1, deep + 1);
                else if (kind == 0 && k == "values") value(where, 2, deep + 1);
                else if (kind == 0 && where.empty() && k == "id" && at() == 'S') { i++; id = text(); }
                else if (kind == 0) value(where + "{" + k + "}", 3, deep + 1);
                else value(where.empty() ? k : where + "/" + k, kind == 1 ? 0 : 3, deep + 1);
            }
            i++;
        } else if (t == '[') {
            i++;
            for (int n = 0; at() != ']'; n++) { char s[16]; snprintf(s, sizeof s, "[%d]", n); value(where + s, 3, deep + 1); }
            i++;
        } else if (t == 'S') { i++; keep(where, "\"" + printable(text()) + "\""); }
        else if (t == 'T' || t == 'F' || t == 'Z') { i++; keep(where, t == 'T' ? "true" : t == 'F' ? "false" : "none"); }
        else { bool w; double v = num(w); char s[40]; snprintf(s, sizeof s, w ? "%.0f" : "%.5f", v); keep(where, s); }
    }
};
// The same tree as plain JSON text.
struct Json {
    const Str& b;
    size_t i = 0;
    Tree& t;
    Json(const Str& s, Tree& into) : b(s), t(into) {}
    [[noreturn]] void bad(const char* w) { char m[96]; snprintf(m, sizeof m, "%s at %u of %u", w, (unsigned)i, (unsigned)b.size()); throw std::runtime_error(m); }
    char at() { while (i < b.size() && isspace((unsigned char)b[i])) i++; if (i >= b.size()) bad("text cut short"); return b[i]; }
    Str text() {
        if (at() != '"') bad("expected a name");
        Str o;
        for (i++; i < b.size() && b[i] != '"'; i++) {
            if (b[i] == '\\' && i + 1 < b.size()) {
                char c = b[++i];
                if (c == 'u') { o += '?'; i += 4; } else o += c == 'n' || c == 't' || c == 'r' ? ' ' : c;
            } else o += b[i];
        }
        if (i >= b.size()) bad("text cut short");
        i++;
        return o;
    }
    void value(const Str& where, int kind, int deep = 0) {  // where and kind as in Tree::value
        if (deep > 60) bad("too deep");
        char c = at();
        if (c == '{') {
            i++;
            while (at() != '}') {
                Str k = text();
                if (at() != ':') bad("expected :");
                i++;
                if (kind == 0 && k == "children") value(where, 1, deep + 1);
                else if (kind == 0 && k == "values") value(where, 2, deep + 1);
                else if (kind == 0 && where.empty() && k == "id" && at() == '"') t.id = text();
                else if (kind == 0) value(where + "{" + k + "}", 3, deep + 1);
                else value(where.empty() ? k : where + "/" + k, kind == 1 ? 0 : 3, deep + 1);
                if (at() == ',') i++;
            }
            i++;
        } else if (c == '[') {
            i++;
            for (int n = 0; at() != ']'; n++) { value(where + "[" + std::to_string(n) + "]", 3, deep + 1); if (at() == ',') i++; }
            i++;
        } else if (c == '"') t.keep(where, "\"" + printable(text()) + "\"");
        else {
            size_t a = i;
            while (i < b.size() && !strchr(",]} \r\n\t", b[i])) i++;
            if (i == a) bad("unexpected text");
            t.keep(where, printable(b.substr(a, i - a)));
        }
    }
};
static Str unpack(const Str& z) {
    Str out;
    z_stream s = {};
    if (inflateInit(&s) != Z_OK) throw std::runtime_error("can't unpack");
    s.next_in = (Bytef*)z.data(); s.avail_in = (uInt)z.size();
    std::vector<char> b(1 << 16);
    int r = Z_OK;
    while (r == Z_OK && out.size() < (64u << 20)) {
        s.next_out = (Bytef*)b.data(); s.avail_out = (uInt)b.size();
        r = inflate(&s, Z_NO_FLUSH);
        out.append(b.data(), b.size() - s.avail_out);
        if (r == Z_BUF_ERROR) break;
    }
    inflateEnd(&s);
    if (r != Z_STREAM_END) throw std::runtime_error("the settings didn't unpack");
    return out;
}

// ---------- who is out there ----------
struct Place { Str model, serial, host, from; int port = 0; };
static Str hex(const Str& s, size_t n) { Str o; char h[4]; for (size_t i = 0; i < s.size() && i < n; i++) { snprintf(h, sizeof h, "%02x ", (unsigned char)s[i]); o += h; } return o; }

static std::vector<Place> broadcasts(int ms) {
    std::vector<Place> out;
    SOCKET u = socket(AF_INET, SOCK_DGRAM, 0);
    BOOL yes = 1;
    setsockopt(u, SOL_SOCKET, SO_REUSEADDR, (char*)&yes, sizeof yes);
    sockaddr_in a = {};
    a.sin_family = AF_INET; a.sin_port = htons(DISCOVERY);
    if (bind(u, (sockaddr*)&a, sizeof a)) { say("Can't listen for broadcasts (%d). Carrying on.\n", WSAGetLastError()); closesocket(u); return out; }
    DWORD end = GetTickCount() + ms;
    std::set<Str> seen;
    while ((int)(end - GetTickCount()) > 0) {
        fd_set r; FD_ZERO(&r); FD_SET(u, &r);
        timeval tv = {0, 200000};
        if (select(0, &r, nullptr, nullptr, &tv) <= 0) continue;
        char b[4096]; int n = sizeof a;
        int len = recvfrom(u, b, sizeof b, 0, (sockaddr*)&a, &n);
        if (len < 33 || memcmp(b, "UC\0\1", 4)) continue;
        std::vector<Str> f(1);
        for (int i = 32; i < len; i++) { if (b[i]) f.back() += b[i]; else f.emplace_back(); }
        Place p;
        p.model = printable(f[0]); p.serial = f.size() > 2 ? printable(f[2]) : "";
        p.host = inet_ntoa(a.sin_addr); p.port = ntohs(a.sin_port); p.from = "broadcast";
        if (seen.insert(p.model + p.host + std::to_string(p.port)).second) {
            note("  broadcast: \"%s\" kind \"%s\" at %s:%d\n    head: %s\n", p.model.c_str(), f.size() > 1 ? printable(f[1]).c_str() : "", p.host.c_str(), p.port, hex(Str(b, len), 32).c_str());
            for (size_t k = 2; k < f.size() && k < 8; k++) note("    part %d: \"%s\"\n", (int)k + 1, printable(f[k]).c_str());
            int told = (unsigned char)b[4] | (unsigned char)b[5] << 8;  // the port it says it's on; where the packet came from can be a different one
            if (told && told != p.port) { Place q = p; q.port = told; q.from = "the port it gives"; out.push_back(q); }
            out.push_back(p);
        }
    }
    closesocket(u);
    return out;
}
static bool presonus(const Str& exe) {
    Str e = lower(exe);
    for (const char* w : {"presonus", "universal control", "universalcontrol", "uc surface", "ucsurface", "ucnet", "ucdaemon", "fakestudio"}) if (e.find(w) != Str::npos) return true;
    return false;
}
// Doors that PreSonus's own programs have open on this PC. Nobody else's are touched.
static std::vector<Place> local_doors() {
    std::map<DWORD, Str> who;
    HANDLE h = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    PROCESSENTRY32 e;
    e.dwSize = sizeof e;
    for (BOOL ok = Process32First(h, &e); ok; ok = Process32Next(h, &e)) if (presonus(e.szExeFile)) who[e.th32ProcessID] = e.szExeFile;
    CloseHandle(h);
    for (auto& w : who) note("  running: %s\n", w.second.c_str());
    std::vector<Place> out;
    DWORD n = 0;
    GetExtendedTcpTable(nullptr, &n, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
    std::vector<char> b(n + 4096);
    n = (DWORD)b.size();
    if (GetExtendedTcpTable(b.data(), &n, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0) != NO_ERROR) return out;
    auto* t = (MIB_TCPTABLE_OWNER_PID*)b.data();
    for (DWORD k = 0; k < t->dwNumEntries; k++) {
        auto w = who.find(t->table[k].dwOwningPid);
        if (w == who.end()) continue;
        Place p;
        in_addr ad; ad.s_addr = t->table[k].dwLocalAddr;
        p.host = ad.s_addr ? inet_ntoa(ad) : "127.0.0.1";
        p.port = ntohs((u_short)t->table[k].dwLocalPort);
        p.model = w->second; p.from = "this PC";
        note("  open door: %s at %s:%d\n", w->second.c_str(), p.host.c_str(), p.port);
        out.push_back(p);
    }
    return out;
}

// ---------- the listening line ----------
struct Line {
    SOCKET s = INVALID_SOCKET, u = INVALID_SOCKET;
    Splitter split;
    std::map<Str, Str> state, blocks;
    std::map<Str, int> codes;
    std::vector<Str> notes;
    Str chunks, trouble;
    bool open = false;
    DWORD alive = 0;
    std::map<Str, std::vector<uint16_t>> now, peak;     // "levl 0/5" -> values
    struct Change { Str first, last; int n = 0; };
    std::map<Str, Change> changes;

    void send_all(const Str& p) { if (send(s, p.data(), (int)p.size(), 0) != (int)p.size()) open = false; }
    bool dial(const Place& p, int ms, const char* type) {
        s = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in a = {};
        a.sin_family = AF_INET; a.sin_port = htons((u_short)p.port); a.sin_addr.s_addr = inet_addr(p.host.c_str());
        u_long nb = 1;
        ioctlsocket(s, FIONBIO, &nb);
        connect(s, (sockaddr*)&a, sizeof a);
        fd_set w, x; FD_ZERO(&w); FD_SET(s, &w); FD_ZERO(&x); FD_SET(s, &x);
        timeval tv = {ms / 1000, (ms % 1000) * 1000};
        if (select(0, nullptr, &w, &x, &tv) <= 0 || FD_ISSET(s, &x)) return false;
        nb = 0;
        ioctlsocket(s, FIONBIO, &nb);
        sockaddr_in me; int n = sizeof me;
        getsockname(s, (sockaddr*)&me, &n);
        me.sin_port = 0;
        u = socket(AF_INET, SOCK_DGRAM, 0);
        bind(u, (sockaddr*)&me, sizeof me);
        n = sizeof me;
        getsockname(u, (sockaddr*)&me, &n);
        open = true;
        char id[32];
        snprintf(id, sizeof id, "05-check-%08lx", (unsigned long)(GetTickCount() ^ GetCurrentProcessId() << 12));
        send_all(json_packet(Str("{\"id\": \"Subscribe\", \"clientName\": \"UC-Surface\", \"clientInternalName\": \"ucremoteapp\", \"clientType\": \"") + type + "\", "
            "\"clientDescription\": \"0.05 CHECK\", \"clientIdentifier\": \"" + id + "\", \"clientOptions\": \"perm users levl redu rtan\", \"clientEncoding\": 23106}"));
        uint16_t port = ntohs(me.sin_port);
        send_all(packet("UM", Str((char*)&port, 2)));
        return open;
    }
    void changed(const Str& k, const Str& v) {
        if (secret(k)) return;
        auto& in = k.rfind("fader block", 0) ? state : blocks;  // blocks aren't settings, so they aren't counted as such
        auto old = in.find(k);
        auto& c = changes[k];
        if (!c.n++) c.first = old == in.end() ? "?" : old->second;
        c.last = v;
        in[k] = v;
    }
    // Zipped settings, as text or as the desk's own binary. The zip starts a few bytes in: how many depends on the packet.
    void settings(const Str& d) {
        try {
            Str raw;
            for (size_t k = 0; raw.empty() && k <= 16 && k + 2 < d.size(); k++)
                if ((unsigned char)d[k] == 0x78 && !(((unsigned char)d[k] << 8 | (unsigned char)d[k + 1]) % 31)) try { raw = unpack(d.substr(k)); } catch (std::exception&) {}
            if (raw.empty()) throw std::runtime_error("they didn't unzip");
            Tree t(raw);
            size_t first = raw.find_first_not_of(" \r\n\t");
            size_t next = first == Str::npos ? first : raw.find_first_not_of(" \r\n\t", first + 1);
            if (next != Str::npos && raw[first] == '{' && (raw[next] == '"' || raw[next] == '}')) { Json j(raw, t); j.value("", 0); }
            else t.value("", 0);
            for (auto& kv : t.out) state[kv.first] = kv.second;
            notes.push_back("settings: " + std::to_string(t.out.size()) + ", id \"" + t.id + "\"");
        } catch (std::exception& e) { trouble = e.what(); notes.push_back("couldn't open one: " + trouble + ", starts " + hex(d, 24)); }
    }
    void meters(const Str& d) {
        Str kind = d.substr(0, 4);
        size_t n = u16(d, 6), o = 8 + 2 * n;
        if (o >= d.size()) return;
        int rows = (unsigned char)d[o];
        for (int r = 0; r < rows && o + 7 + 6 * r <= d.size(); r++) {
            size_t q = o + 1 + 6 * r;
            int src = (unsigned char)d[q], stage = (unsigned char)d[q + 1];
            size_t off = u16(d, q + 2), count = u16(d, q + 4);
            if (off + count > n) continue;
            std::vector<uint16_t> v(count);
            for (size_t k = 0; k < count; k++) v[k] = u16(d, 8 + 2 * (off + k));
            Str key = kind + " " + std::to_string(src) + "/" + std::to_string(stage);
            if (kind == "fdrs") {
                auto& was = now[key];
                for (size_t k = 0; k < count; k++)
                    if (was.size() == count && was[k] != v[k]) {
                        char s[24]; snprintf(s, sizeof s, "%.5f", v[k] / 65535.0);
                        changed("fader block " + std::to_string(src) + "/" + std::to_string(stage) + " no. " + std::to_string(k + 1), s);
                    }
            }
            now[key] = v;
            auto& p = peak[key];
            p.resize(std::max(p.size(), v.size()));
            for (size_t k = 0; k < v.size(); k++) p[k] = std::max(p[k], v[k]);
        }
    }
    std::map<Str, int> strange;
    void odd(const Str& what, const Str& d) {  // not understood: note its size and first few bytes, three of each kind
        if (strange[what]++ < 3) notes.push_back("not understood: " + printable(what) + ", " + std::to_string(d.size()) + " bytes, starts " + hex(d, 24));
    }
    void packet_in(const Str& code, const Str& d) {
        codes[printable(code)]++;
        if ((code == "ZB" || code == "ZM") && d.size() > 4) settings(d);
        else if (code == "CK" && d.size() > 16) {
            uint32_t off = u32(d, 4), total = u32(d, 8), size = u32(d, 12);
            if (!off) chunks.clear();
            chunks += d.substr(16);
            if (off + size >= total) { settings(chunks); chunks.clear(); }
        } else if (code == "MS") meters(d);
        else if (code == "PV" || code == "PS") {
            size_t z = d.find('\0');
            if (z == Str::npos) { odd(code, d); return; }
            Str k = d.substr(0, z);
            if (code == "PV" && d.size() != z + 7) { if (!secret(k)) odd(code + " " + printable(k), d.substr(z)); return; }
            if (code == "PV" && d.size() == z + 7) { float f; memcpy(&f, &d[z + 3], 4); char s[24]; snprintf(s, sizeof s, "%.5f", f); changed(printable(k), s); }
            else if (code == "PS" && d.size() > z + 3) changed(printable(k), "\"" + printable(d.substr(z + 3)) + "\"");
        } else if (code != "JM" && code != "KA" && code != "UM") odd(code, d);
        else if (code == "JM" && d.size() > 4 && notes.size() < 200) {
            Str j = printable(d.substr(4));
            notes.push_back(secret(j) || lower(j).find("permission") != Str::npos || lower(j).find("code") != Str::npos ? "JM message, left out: it may hold an access code" : "JM " + j.substr(0, 600));
        }
    }
    void listen(int ms) {
        DWORD end = GetTickCount() + ms;
        while (open && (int)(end - GetTickCount()) > 0) {
            if (GetTickCount() - alive > 1000) { alive = GetTickCount(); send_all(packet("KA", "")); }
            fd_set r; FD_ZERO(&r); FD_SET(s, &r); FD_SET(u, &r);
            timeval tv = {0, 50000};
            if (select(0, &r, nullptr, nullptr, &tv) <= 0) continue;
            static char b[65536];
            if (FD_ISSET(s, &r)) {
                int n = recv(s, b, sizeof b, 0);
                if (n <= 0) { open = false; break; }
                for (auto& p : split.feed(b, n)) packet_in(p.first, p.second);
            }
            if (FD_ISSET(u, &r)) {
                int n = recv(u, b, sizeof b, 0);
                if (n >= 12 && !memcmp(b, "UC\0\1", 4)) packet_in(Str(b + 6, 2), Str(b + 12, n - 12));
            }
        }
    }
    void hang_up() {
        if (open) send_all(json_packet("{\"id\": \"Unsubscribe\"}"));
        if (s != INVALID_SOCKET) closesocket(s);
        if (u != INVALID_SOCKET) closesocket(u);
        s = u = INVALID_SOCKET; open = false;
    }
};

static bool quiet = false;
static std::atomic<bool> pressed{false};
static void enter(Line* l, int quiet_ms) {  // wait for Enter, listening all the while
    if (quiet) { if (l) l->listen(quiet_ms); return; }
    pressed = false;
    std::thread t([] { int c; while ((c = getchar()) != '\n' && c != EOF) {} pressed = true; });
    while (!pressed) { if (l && l->open) l->listen(100); else Sleep(50); }
    t.join();
}
static int bye(int code) {
    if (report) { fclose(report); report = nullptr; }
    if (!quiet) { printf("\nPress Enter to close."); enter(nullptr, 0); }
    return code;
}
static double db(uint16_t v) { return v ? 20 * log10(v / 65535.0) : -96; }

int main(int argc, char** argv) {
    Str host;
    int port = 0, step_ms = 3000;
    for (int i = 1; i < argc; i++) {
        Str k = argv[i];
        if (k == "--yes") quiet = true;
        else if (k == "--host" && i + 1 < argc) host = argv[++i];
        else if (k == "--port" && i + 1 < argc) port = atoi(argv[++i]);
        else if (k == "--step" && i + 1 < argc) step_ms = atoi(argv[++i]);
        else { printf("studio-check [--host ADDRESS --port PORT] [--yes] [--step MS]\n"); return 2; }
    }
    WSADATA wd;
    WSAStartup(MAKEWORD(2, 2), &wd);
    char stamp[32], path[MAX_PATH], file[MAX_PATH + 64];
    time_t t = time(nullptr);
    strftime(stamp, sizeof stamp, "%Y-%m-%d %H.%M.%S", localtime(&t));
    GetModuleFileNameA(nullptr, path, MAX_PATH);
    if (char* sl = strrchr(path, '\\')) *sl = 0;
    snprintf(file, sizeof file, "%s\\Studio 192 check %s.txt", path, stamp);
    report = fopen(file, "w");
    if (!report && GetTempPathA(MAX_PATH, path)) { snprintf(file, sizeof file, "%sStudio 192 check %s.txt", path, stamp); report = fopen(file, "w"); }
    say("0.05 STUDIO 192 CHECK 1.1   %s\nThis only listens. It can't change anything.\n\n", stamp);
    if (!quiet) {
        printf("BEFORE YOU START\n  1. Studio 192 on and plugged into this PC.\n  2. Universal Control open, with the Studio 192's mixer window showing.\n  3. Speakers down: you'll be moving faders.\n\nPress Enter when ready.");
        enter(nullptr, 0);
        printf("\n");
    }
    std::vector<Place> places;
    if (!host.empty()) { Place p; p.host = host; p.port = port; p.model = "given"; p.from = "given"; places.push_back(p); }
    else {
        say("Looking (8 seconds)...\n");
        std::vector<Place> heard = broadcasts(8000), doors = local_doors();
        for (auto& p : heard) say("  Heard: %s\n", p.model.c_str());
        if (heard.empty()) say("  Heard nothing on the network.\n");
        say("  Universal Control has %d door%s open on this PC.\n\n", (int)doors.size(), doors.size() == 1 ? "" : "s");
        for (auto& p : heard) if (lower(p.model).find("192") != Str::npos) places.push_back(p);
        for (auto& p : doors) places.push_back(p);
        for (auto& p : heard) if (lower(p.model).find("192") == Str::npos && lower(p.model).find("studiolive") == Str::npos) places.push_back(p);
    }
    Line* l = nullptr;
    std::set<Str> tried;
    for (auto& p : places) {
        if (!tried.insert(p.host + ":" + std::to_string(p.port)).second) continue;
        say("Trying %s (%s)... ", p.model.c_str(), p.from.c_str());
        for (const char* type : {"StudioLive API", "PC"}) {  // the second is how Universal Control itself may sign in
            Line* c = new Line;
            bool answered = c->dial(p, 3000, type);
            if (!answered) say("no answer\n");
            else {
                for (int k = 0; k < 32 && c->open && c->state.empty() && c->trouble.empty(); k++) c->listen(250);
                if (!c->state.empty()) c->listen(1500);  // some come in several pieces
                note("[%s:%d as %s] ", p.host.c_str(), p.port, type);
                if (!c->state.empty()) say("got %d settings\n", (int)c->state.size());
                else if (!c->trouble.empty()) say("settings came, but %s\n", c->trouble.c_str());
                else if (c->codes.empty()) say("it doesn't speak the desk's language\n");
                else say("it answers, but sent no settings\n");
                for (auto& k : c->codes) note("  packets %s: %d\n", k.first.c_str(), k.second);
                for (auto& k : c->notes) note("  %s\n", k.c_str());
                c->notes.clear();
            }
            if (!c->state.empty()) { l = c; break; }
            bool again = answered && !c->codes.empty();
            c->hang_up();
            delete c;
            if (!again) break;
            say("  Asking another way... ");
        }
        if (l) break;
    }
    if (!l) {
        say("\nNOT YET. Couldn't read the Studio 192's settings this way.\nSend the file anyway: it shows what did answer.\n");
        printf("\nSaved: %s\n", report ? file : "nowhere, couldn't write a file");
        return bye(3);
    }
    note("\n===== SETTINGS =====\n");
    for (auto& kv : l->state) note("%s = %s\n", kv.first.c_str(), kv.second.c_str());
    note("===== END OF SETTINGS =====\n\n");

    const char* steps[] = {"Move channel 1's fader in the MAIN mix, up and down.",
                           "Pick another output (a monitor or headphone mix) and move channel 1 up and down in it.",
                           "Mute channel 1, then unmute it.",
                           "Move the MAIN output level.",
                           "Talk or play into channel 1 for a few seconds. Don't touch anything."};
    say("\nNow use Universal Control. Do each one, then press Enter here. Put each one back as you go.\n");
    bool any = false;
    int n = 0;
    for (const char* s : steps) {
        l->listen(300);
        l->changes.clear(); l->peak.clear(); l->codes.clear(); l->notes.clear(); l->strange.clear();
        say("\n%d. %s ", ++n, s);
        enter(l, step_ms);
        say("\n");
        if (!l->open) { say("   The connection closed.\n"); break; }
        int shown = 0;
        for (auto& c : l->changes) {
            if (shown++ < 6) say("   saw: %s  %s -> %s (%d)\n", c.first.c_str(), c.second.first.c_str(), c.second.last.c_str(), c.second.n);
            else note("   saw: %s  %s -> %s (%d)\n", c.first.c_str(), c.second.first.c_str(), c.second.last.c_str(), c.second.n);
        }
        any |= !l->changes.empty();
        if (shown > 6) printf("   and %d more, in the file\n", shown - 6);
        for (auto& k : l->codes) note("   packets %s: %d\n", k.first.c_str(), k.second);
        for (auto& k : l->notes) note("   %s\n", k.c_str());
        if (n < 5 && !shown) say("   saw nothing change\n");
        for (auto& m : l->peak) {
            if (m.first.rfind("levl", 0) && m.first.rfind("redu", 0)) continue;
            note("   peak %s:", m.first.c_str());
            for (auto v : m.second) note(" %.0f", db(v));
            note("\n");
        }
        if (n == 5) {
            double top = -96;
            for (auto& m : l->peak) if (!m.first.rfind("levl", 0)) for (auto v : m.second) top = std::max(top, db(v));
            if (l->peak.empty()) say("   no meters came. Windows Firewall may have blocked them.\n");
            else say("   meters are coming, loudest %.0f dB\n", top);
        }
    }
    l->hang_up();
    say("\n%s\n", any ? "YES. AUTO MIX can follow the Studio 192. Changing its settings is the next test."
                      : "HALF WAY. The settings can be read, but moves didn't show up.");
    printf("\nSaved: %s\nSend that file to Claude.\n", report ? file : "nowhere, couldn't write a file");
    return bye(any ? 0 : 4);
}
