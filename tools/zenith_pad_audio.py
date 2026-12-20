"""【模块职责】把本地练习已确认命中交给显式选定的 SDL 音频设备。
【上游入口与下游输出】pad 活动窗口和已验证本地 DSP；输出 48 kHz PCM16。
【线程模型与不变量】主线单写；SDL 至多排队 100ms，失败只停声。
【安全修改指南】不接游戏 FMOD、全局输入或网络；虚拟设备不证明物理播放。
"""

from contextlib import contextmanager
import ctypes as ct
from math import hypot, pi, sin, tau
from struct import pack

from zenith_audio_native import Events, MODES, RATE, bind as bind_mixer, encode, ensure
from zenith_duel_axes import world_xyz
from zenith_duel_caption_view import pinned, score_changes
from zenith_duel_sound import LIBRARY_LIMIT, SAMPLES_PER_TICK, scene_event
from zenith_pad_sdl import bind

AUDIO = 0x10
S16LE = 0x8010
SILENT = bytes(SAMPLES_PER_TICK * 4)
LIMIT = RATE * 4 // 10
ERRORS = (OSError, RuntimeError, ValueError, AttributeError, OverflowError)


def warning_pcm():
    # 独立居中提示：两频率短钟只进入已有混音器的背景 PCM，不触发击中或修改空间总线。
    output = bytearray()
    for index in range(SAMPLES_PER_TICK):
        moment = index / RATE
        envelope = sin(pi * index / (SAMPLES_PER_TICK - 1)) ** 2
        mixed = sin(tau * 880 * moment) + .35 * sin(tau * 1320 * moment)
        sample = round(3200 * envelope * mixed)
        output.extend(pack("<hh", sample, sample))
    return bytes(output)


WARNING = warning_pcm()


class Spec(ct.Structure):
    _fields_ = [("freq", ct.c_int), ("format", ct.c_uint16), ("channels", ct.c_uint8),
                ("silence", ct.c_uint8), ("samples", ct.c_uint16), ("padding", ct.c_uint16),
                ("size", ct.c_uint32), ("callback", ct.c_void_p), ("userdata", ct.c_void_p)]


def audio_api(lib):
    u32, integer, ptr, string = ct.c_uint32, ct.c_int, ct.c_void_p, ct.c_char_p
    signature = ct.POINTER(Spec)
    bind(lib, "GetNumAudioDevices", integer, integer)
    bind(lib, "GetAudioDeviceName", string, integer, integer)
    bind(lib, "GetCurrentAudioDriver", string)
    bind(lib, "OpenAudioDevice", u32, string, integer, signature, signature, integer)
    bind(lib, "PauseAudioDevice", None, u32, integer)
    bind(lib, "CloseAudioDevice", None, u32)
    bind(lib, "GetQueuedAudioSize", u32, u32)
    bind(lib, "GetAudioDeviceStatus", integer, u32)
    bind(lib, "ClearQueuedAudio", None, u32)
    bind(lib, "QueueAudio", integer, u32, ptr, u32)


def open_device(lib, name):
    encoded = name.encode("utf-8")
    count = lib.SDL_GetNumAudioDevices(0)
    ensure(1 <= count <= 256 and 1 <= len(encoded) <= 512 and b"\0" not in encoded,
           "select a named SDL playback device")
    matches = sum(lib.SDL_GetAudioDeviceName(index, 0) == encoded for index in range(count))
    ensure(matches == 1, "selected SDL playback device is unavailable or ambiguous")
    wanted = Spec(freq=RATE, format=S16LE, channels=2, samples=512)
    actual = Spec()
    device = lib.SDL_OpenAudioDevice(encoded, 0, ct.byref(wanted), ct.byref(actual), 0)
    ensure(device, "SDL could not open the selected device")
    if (actual.freq, actual.format, actual.channels) != (RATE, S16LE, 2):
        lib.SDL_CloseAudioDevice(device)
        raise ValueError("SDL refused 48 kHz stereo PCM16")
    return device


def paired_api(native):
    number, integer = ct.c_double, ct.c_uint
    native.kz_start_pair.argtypes = [integer]
    native.kz_start_pair.restype = ct.c_int
    native.kz_strike_at.argtypes = [integer, number, number, number, number, number,
                                   integer, number, integer, integer]
    native.kz_strike_at.restype = ct.c_int


def reflection_api(native):
    integer, number = ct.c_uint, ct.c_double
    native.kz_start_reflection.argtypes = [integer]
    native.kz_start_reflection.restype = ct.c_int
    native.kz_reflect_at.argtypes = [integer, number, number, number, number, integer, number, integer]
    native.kz_reflect_at.restype = ct.c_int


def local_listener(actor):
    # 固定作者听者位于 (0,1.6,-3)，面向 +Z，因此左为 -X。
    x, y, z = world_xyz(actor["position"])
    direction = [z + 3., -x, y - 1.6]
    return dict(direction=direction, meters=hypot(*direction), speed=0.)


class LiveAudio:
    def __init__(self, lib, mixer, report, pair=False, occlusion=False, reflection_face=None):
        self.lib = lib
        self.mixer = mixer
        self.report = report
        self.device = 0
        self.started = False
        self.events = Events(mixer, None, "intel-eco")
        self.pair = pair
        self.occlusion = occlusion
        self.reflection_face = reflection_face

    def reset(self):
        if self.device:
            self.lib.SDL_ClearQueuedAudio(self.device)
        if self.started:
            self.mixer.kz_stop()
            self.started = False

    def close(self):
        self.reset()
        if self.device:
            self.lib.SDL_CloseAudioDevice(self.device)
            self.device = 0

    def paired_hit(self, current, changes, camera):
        listeners = []
        if camera is not None:
            listeners = [camera.listener(current, target, self.occlusion, self.reflection_face)
                         for target, _ in changes]
        camera_used = bool(listeners) and all(scene is not None for scene in listeners)
        has_occlusion = (self.occlusion and camera_used
                         and all(scene.get("occluded") is not None for scene in listeners))
        for index, (target, damage) in enumerate(changes):
            actor = current["actors"][target]
            # 同一帧只能使用同一个听者坐标系，不拼接实况与固定观察位。
            scene = local_listener(actor)
            if camera_used:
                scene = listeners[index]
            impulse = damage / 300.
            if has_occlusion and scene["occluded"]:
                # Strike::tune 使用 g(I)=.18 I/(2+I)，此解仅将 g 减半；不改方向、延迟或音高。
                impulse = 2. * impulse / (4. + impulse)
                self.report["occludedStrikes"] += 1
            ensure(self.mixer.kz_strike_at(target, *scene["direction"], scene["meters"], scene["speed"],
                   0, impulse, actor["fields"]["combo"], 0), "native paired impact refused")
        if camera_used:
            self.reflected_hits(current, changes, listeners)
            self.report.setdefault("cameraHitTicks", []).append(current["tick"])
        self.report["pairedStrikes"] += len(changes)
        self.report["pairedSimultaneousTicks"] += int(len(changes) == 2)
        return bool(changes)

    def reflected_hits(self, current, changes, speakers):
        for (target, damage), scene in zip(changes, speakers, strict=True):
            path = scene.get("reflection")
            if path is None:
                continue
            impulse = damage / 300.
            # 反射振幅系数 0.35 为作者材质预设，不能从三角形推断真实材料。
            reduced = .7 * impulse / (2. + .65 * impulse)
            combo = current["actors"][target]["fields"]["combo"]
            ensure(self.mixer.kz_reflect_at(target, *path["direction"], path["meters"], 0, reduced, combo),
                   "Native reflected impact refused")
            self.report["submittedReflections"] += 1

    def hit(self, previous, current, camera=None):
        changes = score_changes(previous, current)
        if self.pair:
            return self.paired_hit(current, changes, camera)
        if len(changes) > 1:
            self.report["sharedBusSimultaneousTicks"] += 1
        if len(changes) != 1:
            return False
        target, damage = changes[0]
        actor = current["actors"][target]
        listener = camera.listener(current, target) if camera is not None else None
        if listener is not None:
            self.events.apply(listener)
            self.report.setdefault("cameraHitTicks", []).append(current["tick"])
        else:
            self.events.apply(scene_event(actor, 0))
        self.events.apply(dict(frame=0, op="strike", surface="body", impulse=damage / 300,
                               combo=actor["fields"]["combo"], breaking=False))
        return True

    def submit(self, previous, current, warning=False, camera=None):
        if not self.started:
            if self.reflection_face is not None:
                ensure(self.mixer.kz_start_reflection(RATE), "native reflection mixer unavailable")
            elif self.pair:
                ensure(self.mixer.kz_start_pair(RATE), "native paired mixer unavailable")
            else:
                ensure(self.mixer.kz_start(MODES.index("impact"), RATE), "native mixer unavailable")
            self.started = True
        ensure(self.lib.SDL_GetAudioDeviceStatus(self.device) == 1, "SDL device stopped")
        hit = self.hit(previous, current, camera)
        pcm = encode(self.mixer, WARNING if warning else SILENT, SAMPLES_PER_TICK, 2)
        ensure(self.mixer.kz_read(2) == self.mixer.kz_read(3) == 0, "native mixer refused live feedback")
        # The native spatial delay can defer audible PCM, but the hit entered the mixer this tick.
        self.report["hitTicks"] += int(hit)
        # Tick the DSP through silence, but do not let empty PCM delay the next real strike.
        if pcm == SILENT:
            return
        queued = self.lib.SDL_GetQueuedAudioSize(self.device)
        ensure(queued + len(pcm) <= LIMIT, "live audio queue exceeded 100ms")
        ensure(self.lib.SDL_QueueAudio(self.device, pcm, len(pcm)) == 0, "SDL live audio transfer failed")
        self.report["queuedFrames"] += SAMPLES_PER_TICK
        self.report["maxQueuedBytesBound"] = max(self.report["maxQueuedBytesBound"], queued + len(pcm))
        if warning:
            self.report.setdefault("warningTicks", []).append(current["tick"])

    def frame(self, previous, current, enabled, warning=False, camera=None):
        if not self.device:
            return
        if not enabled:
            self.reset()
            return
        try:
            self.submit(previous, current, warning, camera)
        except ERRORS as error:
            self.report["disabledReason"] = str(error)
            self.close()


@contextmanager
def live_audio(lib, options, descriptor):
    path, digest, name, pair, occlusion, reflection_face = options
    report = dict(device=name, queuedFrames=0, hitTicks=0, sharedBusSimultaneousTicks=0, maxQueuedBytesBound=0)
    if pair:
        report.update(pairedStrikes=0, pairedSimultaneousTicks=0)
    if occlusion:
        report["occludedStrikes"] = 0
    if reflection_face is not None:
        report["submittedReflections"] = 0
    descriptor["liveAudio"] = report
    initialized = False
    audio = None
    try:
        pinned(path, LIBRARY_LIMIT, digest)
        mixer = bind_mixer(path)
        if pair:
            paired_api(mixer)
        if reflection_face is not None:
            reflection_api(mixer)
        audio_api(lib)
        ensure(lib.SDL_InitSubSystem(AUDIO) == 0, "SDL audio initialization failed")
        initialized = True
        audio = LiveAudio(lib, mixer, report, pair, occlusion, reflection_face)
        audio.device = open_device(lib, name)
        report["driver"] = lib.SDL_GetCurrentAudioDriver().decode("ascii", errors="replace")
        lib.SDL_PauseAudioDevice(audio.device, 0)
    except ERRORS as error:
        report["disabledReason"] = str(error)
        if audio is not None:
            audio.close()
    try:
        yield audio
    finally:
        if audio is not None:
            audio.close()
        if initialized:
            lib.SDL_QuitSubSystem(AUDIO)
