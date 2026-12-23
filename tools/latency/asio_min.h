// Just enough of the ASIO driver interface to open one. Written for this tool; checked against Steinberg's own header in build.sh.
#pragma once
#include <windows.h>
#include <unknwn.h>

#pragma pack(push, 4)
struct AsioChannelInfo { long channel, isInput, isActive, group, type; char name[32]; };
struct AsioBufferInfo { long isInput, channel; void* buffers[2]; };
struct AsioCallbacks {
    void (*bufferSwitch)(long half, long direct);
    void (*sampleRateDidChange)(double rate);
    long (*asioMessage)(long selector, long value, void* message, double* opt);
    void* (*bufferSwitchTimeInfo)(void* time, long half, long direct);
};
#pragma pack(pop)

struct IAsio : public IUnknown {
    virtual long init(void* window) = 0;
    virtual void getDriverName(char* name) = 0;
    virtual long getDriverVersion() = 0;
    virtual void getErrorMessage(char* text) = 0;
    virtual long start() = 0;
    virtual long stop() = 0;
    virtual long getChannels(long* ins, long* outs) = 0;
    virtual long getLatencies(long* in, long* out) = 0;
    virtual long getBufferSize(long* lo, long* hi, long* preferred, long* step) = 0;
    virtual long canSampleRate(double rate) = 0;
    virtual long getSampleRate(double* rate) = 0;
    virtual long setSampleRate(double rate) = 0;
    virtual long getClockSources(void* clocks, long* count) = 0;
    virtual long setClockSource(long ref) = 0;
    virtual long getSamplePosition(void* pos, void* stamp) = 0;
    virtual long getChannelInfo(AsioChannelInfo* info) = 0;
    virtual long createBuffers(AsioBufferInfo* infos, long count, long size, AsioCallbacks* cb) = 0;
    virtual long disposeBuffers() = 0;
    virtual long controlPanel() = 0;
    virtual long future(long selector, void* opt) = 0;
    virtual long outputReady() = 0;
};
