# 【职责】按 60 Hz 采集专属 SDL 手柄，处理焦点、设备退出和每席重开边沿。
# 【输入输出】活动窗口与已选择设备 → 练习循环逐帧事件；不产生系统按键。
# 【不变量】一到两席独立；断连、失步和课次换手不自动换设备。
# 【修改指南】保持初始物理快照与事件顺序；用现有焦点、双扳机、序列回归核对。
import time
from zenith_pad_mount import LEFT_STICK
from zenith_pad_practice import RESTART
from zenith_pad_sdl import START, Disconnected, poll_devices
from zenith_pad_window import capture_seats, neutral_seats

def start_seats(devices, window):
    poll_devices(devices, window)
    return tuple(device.state(window) for device in devices)


class StartEdges:
    def __init__(self, devices):
        self.held = [True] * len(devices)
        for device in devices:
            device.restart_enabled = True

    def filter(self, batches):
        fresh = False
        cleaned = []
        for seat, batch in enumerate(batches):
            reset = any(event == ("focus", False) for event in batch)
            if reset:
                self.held[seat] = True
            commands = []
            for event in batch:
                if event[0] == "restart":
                    down = event[1]
                    fresh |= down and not self.held[seat] and not reset
                    self.held[seat] = down
                else:
                    commands.append(event)
            cleaned.append(commands)
        return tuple(cleaned), fresh


def course_neutral_epoch(device, window, descriptor):
    epoch = window.focus_epoch
    if "stopped" in descriptor or not window.focused() or window.last_focus_gained_epoch != epoch:
        return None
    try:
        state = device.state(window)
    except Disconnected:
        descriptor["stopped"] = "controller-disconnected-or-remapped"
        return None
    if state[-1] == ("focus", True) and not any(event[-1] for event in state[1:-1]):
        # Start 没启用绑定时仍检查实际按住；不能将新课误判为闲置。
        start = device.lib.SDL_GameControllerGetButton(device.handle, START)
        if not start and window.focused() and window.focus_epoch == epoch:
            return epoch
    return None


def focused_snapshots(devices, window, descriptor):
    epoch = window.focus_epoch
    if not window.focused():
        return None
    try:
        samples = tuple(seat.state(window) for seat in devices)
    except Disconnected:
        descriptor["stopped"] = "controller-disconnected-or-remapped"
        return None
    if not window.focused() or window.focus_epoch != epoch:
        return None
    if any(sample[-1] != ("focus", True) for sample in samples):
        return None
    return samples


def released_branch_controls(devices, window, restart, descriptor):
    samples = focused_snapshots(devices, window, descriptor)
    if samples is None:
        return None
    # A partially unfocused scan must not release START on either seat.
    batches, _ = restart.filter(samples)
    if any(event[-1] for batch in batches for event in batch[1:-1]) or any(restart.held):
        return None
    return batches


def branch_interrupted(branch, window, descriptor):
    if not branch or (not window.focus_lost and window.focused() and "stopped" not in descriptor):
        return False
    descriptor.setdefault("stopped", "branch-focus-lost")
    return True


def start_branch(descriptor, branch, fresh, index):
    if not branch or not fresh or index < branch or "branchTriggered" in descriptor:
        return False
    descriptor["branchTriggered"] = True
    return True


def scheduled_frames(ticks):
    start = time.perf_counter_ns()
    for index in range(ticks):
        scheduled = start + index * 1_000_000_000 // 60
        remaining = scheduled - time.perf_counter_ns()
        if remaining > 0:
            time.sleep(remaining / 1e9)
        if time.perf_counter_ns() - scheduled > 250_000_000:
            raise RuntimeError("practice clock overrun")
        yield index


def capture_frame(window, devices, descriptor, initial, complete):
    changes = capture_seats(window, devices, descriptor)
    if complete and (window.focus_lost or not window.focused() or "stopped" in descriptor):
        raise ValueError("local practice interrupted: no tape or score")
    if "stopped" in descriptor:
        return changes
    return tuple(fresh + change for fresh, change in zip(initial, changes, strict=True))


def update_mount(mount, device, window, descriptor):
    if mount is None:
        return
    focused = window.focused() and not window.focus_lost and "stopped" not in descriptor
    down = focused and bool(device.lib.SDL_GameControllerGetButton(device.handle, LEFT_STICK))
    mount.toggle_button(down, focused)


def reset_display(window, mount):
    if hasattr(window, "frame_data"):
        window.frame_data.clear()
    if mount is not None:
        mount.toggle_button(False, False)


def enable_practice_buttons(devices, descriptor):
    if descriptor.get("parryShoulder", False):
        for seat in devices:
            seat.parry_enabled = True


def restart_frame(batches, restart, devices, window, descriptor, branch, index, complete):
    """Return controls and an explicitly accepted restart, never a partially read one."""
    if restart is None:
        return batches, None
    batches, fresh = restart.filter(batches)
    if start_branch(descriptor, branch, fresh, index):
        return batches, "branch"
    if branch or not fresh or not index or not window.focused() or "stopped" in descriptor:
        return batches, None

    samples = focused_snapshots(devices, window, descriptor)
    if samples is not None:
        controls, _ = restart.filter(samples)
        return controls, "current"
    if complete:
        raise ValueError("local practice interrupted: no tape or score")
    controls, _ = restart.filter(neutral_seats(devices))
    return controls, None


def live(device, ticks, window, descriptor, arena=False, *, opponent=None):
    devices = (device, opponent) if opponent is not None else (device,)
    mount_switch = getattr(window, "mount_switch", None)
    branch = descriptor.get("branchOnStart")
    restart = StartEdges(devices) if descriptor.get("restartOnStart") or branch else None
    handoff = False
    enable_practice_buttons(devices, descriptor)
    initial = start_seats(devices, window)
    complete = descriptor.get("complete_local_match", False)
    total = 0
    for index in scheduled_frames(ticks):
        batches = capture_frame(window, devices, descriptor, initial, complete)
        if not arena and index % 15 == 0:
            window.tick(index + 1, ticks)
        initial = tuple([] for _ in devices)
        total += sum(map(len, batches))
        if total > 50000 or any(len(batch) > 4096 for batch in batches):
            raise ValueError("live recording limit reached")
        update_mount(mount_switch, device, window, descriptor)
        if branch_interrupted(branch, window, descriptor):
            break
        if handoff:
            batches = released_branch_controls(devices, window, restart, descriptor)
            if batches is None:
                continue
            handoff = False
        batches, accepted = restart_frame(batches, restart, devices, window, descriptor, branch, index, complete)
        if accepted == "branch":
            handoff = True
            yield RESTART, 0
            continue
        if accepted == "current":
            reset_display(window, mount_switch)
            yield RESTART, 0
        other = batches[1] if opponent is not None else 0
        if descriptor.get("defenseCourse"):
            other = course_neutral_epoch(device, window, descriptor)
            if "stopped" in descriptor:
                batches = ([("focus", False)],)
        yield batches[0], other
        if "stopped" in descriptor:
            break
