# 【模块职责】向本机 ALSA PCM 串行提交真实双耳混音，不读取游戏设备或进程。
# 【上游入口与下游输出】audio 的显式 --device 选项打开设备；接收小端 PCM16，正常结束才 drain。
# 【线程模型与不变量】单写者、固定双声道/48kHz；每次处理实际接收的帧数，失败不宣称已播完。
# 【安全修改指南】默认保持文件渲染；不接任意 ALSA 名称，不加载游戏模块，先用 null 做烟测。

from contextlib import contextmanager
import ctypes as ct
import errno
import sys

from zenith_audio_native import RATE, ensure


class Playback:
    def __init__(self, device):
        ensure(sys.platform.startswith("linux") and device in ("default", "null"),
               "audio device playback requires Linux ALSA default or null")
        self.api = ct.CDLL("libasound.so.2")
        self.handle = ct.c_void_p()
        self.device = device
        self.frames = 0
        self.channels = 2
        self.length = 0
        self.signature("snd_strerror", ct.c_char_p, ct.c_int)
        self.signature("snd_pcm_open", ct.c_int, ct.POINTER(ct.c_void_p), ct.c_char_p, ct.c_int, ct.c_int)
        self.signature("snd_pcm_set_params", ct.c_int, ct.c_void_p, ct.c_int, ct.c_int,
                       ct.c_uint, ct.c_uint, ct.c_int, ct.c_uint)
        self.signature("snd_pcm_writei", ct.c_long, ct.c_void_p, ct.c_void_p, ct.c_ulong)
        self.signature("snd_pcm_recover", ct.c_int, ct.c_void_p, ct.c_int, ct.c_int)
        for operation in ("drain", "drop", "close"):
            self.signature("snd_pcm_" + operation, ct.c_int, ct.c_void_p)

    def signature(self, name, result, *arguments):
        entry = getattr(self.api, name)
        entry.restype = result
        entry.argtypes = list(arguments)

    def check(self, result, operation):
        if result < 0:
            message = self.api.snd_strerror(result).decode("utf-8", errors="replace")
            raise OSError(-result, f"ALSA {operation}: {message}")
        return result

    def setparams(self, parameters):
        channels, sample_width, rate, length, compression, _ = parameters
        ensure((channels, sample_width, rate, compression) == (self.channels, 2, RATE, "NONE"),
               "unexpected mixer output")
        self.length = length
        # SND_PCM_FORMAT_S16_LE=2; SND_PCM_ACCESS_RW_INTERLEAVED=3.
        self.check(self.api.snd_pcm_set_params(self.handle, 2, 3, self.channels, RATE, 0, 100000),
                   "set 48 kHz PCM16")

    def writeframesraw(self, data):
        ensure(len(data) % 4 == 0 and 0 < len(data) <= 4096, "unexpected PCM block length")
        buffer = ct.create_string_buffer(data)
        count = len(data) // 4
        offset = 0
        recoveries = 0
        while offset < count:
            address = ct.byref(buffer, offset * 4)
            written = self.api.snd_pcm_writei(self.handle, address, count - offset)
            allowed = (-errno.EPIPE, -errno.ESTRPIPE, -errno.EINTR)
            if written in allowed and recoveries < 3:
                recoveries += 1
                self.check(self.api.snd_pcm_recover(self.handle, int(written), 1), "write recovery")
                continue
            self.check(written, "write")
            ensure(0 < written <= count - offset, "ALSA write did not progress")
            offset += written
            self.frames += written

    @contextmanager
    def stream(self):
        # Playback stream, blocking transfer; no raw device or executable supplied by the user.
        self.check(self.api.snd_pcm_open(ct.byref(self.handle), self.device.encode("ascii"), 0, 0), "open")
        try:
            yield self
            ensure(self.frames == self.length, "device lost frames")
            self.check(self.api.snd_pcm_drain(self.handle), "drain")
        except BaseException:
            self.api.snd_pcm_drop(self.handle)
            raise
        finally:
            self.api.snd_pcm_close(self.handle)
