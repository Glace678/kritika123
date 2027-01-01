// 【模块职责】定义自有 48 kHz 混音 DLL 的十六个 C 入口及回调类型。
// 【上下游】原生宿主与 callback.cpp 共用；只传调用方的采样缓冲，不查找游戏模块。
// 【不变量】旧控制入口用 C 调用约定；Win32 的宿主回调和四个房间入口用 stdcall。
// 【复核】同时编译 C 宿主与 C++ DLL，分开在 Windows 32 位和 64 位加载、绑定、回调、解绑。
#pragma once

#include <stdint.h>

#ifdef _WIN32
#define KZ_AUDIO_CALLBACK __stdcall
#else
#define KZ_AUDIO_CALLBACK
#endif

#ifdef __cplusplus
#define KZ_AUDIO_NOEXCEPT noexcept
extern "C" {
#else
#define KZ_AUDIO_NOEXCEPT
#endif

typedef void (KZ_AUDIO_CALLBACK *KzAudioReadPcm)(const float*, float*, uint32_t, int, int);
typedef void (KZ_AUDIO_CALLBACK *KzAudioRegistrar)(KzAudioReadPcm);

int kz_start(unsigned mode, unsigned rate) KZ_AUDIO_NOEXCEPT;
int kz_attach(KzAudioRegistrar registrar) KZ_AUDIO_NOEXCEPT;
void kz_stop(void) KZ_AUDIO_NOEXCEPT;
int kz_scene(double front, double left, double up, double meters, double speed) KZ_AUDIO_NOEXCEPT;
int kz_strike(unsigned surface, double impulse, unsigned combo, unsigned breaking) KZ_AUDIO_NOEXCEPT;
int kz_accent(void) KZ_AUDIO_NOEXCEPT;
double kz_read(unsigned index) KZ_AUDIO_NOEXCEPT;
int kz_pcm(const float* input, float* output, unsigned frames, int channels) KZ_AUDIO_NOEXCEPT;

int kz_start_pair(unsigned rate) KZ_AUDIO_NOEXCEPT;
int kz_start_reflection(unsigned rate) KZ_AUDIO_NOEXCEPT;
int kz_strike_at(unsigned lane, double front, double left, double up, double meters,
                 double speed, unsigned surface, double impulse, unsigned combo, unsigned breaking) KZ_AUDIO_NOEXCEPT;
int kz_reflect_at(unsigned lane, double front, double left, double up, double meters,
                  unsigned surface, double impulse, unsigned combo) KZ_AUDIO_NOEXCEPT;

int KZ_AUDIO_CALLBACK kz_p18_mesh(const double* xyz, unsigned vertices,
                                  const uint32_t* faces, unsigned triangles) KZ_AUDIO_NOEXCEPT;
int KZ_AUDIO_CALLBACK kz_p18_scene(const double* source, const double* ear, double yaw,
                                   unsigned rays, double aperture) KZ_AUDIO_NOEXCEPT;
int KZ_AUDIO_CALLBACK kz_p18_intensity(double value) KZ_AUDIO_NOEXCEPT;
int KZ_AUDIO_CALLBACK kz_p18_read(double* output, unsigned count) KZ_AUDIO_NOEXCEPT;

#ifdef __cplusplus
}
#endif
#undef KZ_AUDIO_NOEXCEPT
