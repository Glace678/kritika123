#!/usr/bin/env python3
"""Phase 5 S08 Console/Handheld Layered Chord Keymap, Anti-Drift Deadzone & Safe-Viewport Overlay Builder.

Responsibilities:
1. Generates and validates the 6 mainstream controller / Windows handheld layered chord mapping packages
   under config/p5-controller-profiles/ and kritika_test/profiles/console/:
   - Xbox Wireless Controller (xbox-wireless)
   - Sony DualSense PS5 (dualsense-ps5)
   - Nintendo Switch Pro Controller (switch-pro)
   - Valve Steam Deck 1280x800 16:10 (steam-deck)
   - ASUS ROG Ally 1920x1080 120Hz (rog-ally)
   - Lenovo Legion Go 2560x1600 16:10 (legion-go)
2. Computes and verifies anti-drift radial inner-deadzone + outer-saturation non-linear response curves,
   quantifying elimination of JFZR.exe's hardcoded axial cross-snapping deadzone (0x00FE6BD0: 7849/8689).
3. Simulates Main.swf Scaleform Stage (1600x720 NO_SCALE + StageAlign.TL) & Allm.NewConstraints(1920, 1080)
   HUD anchor geometry + Windows DWM High-DPI mouse hotspot offset across 4K, 21:9, 32:9, 16:10, and 16:9.
4. Provides idempotent, non-destructive, atomic patching and byte-exact rollback for local option.xml
   (preserving UTF-16LE BOM and all unrelated nodes) and systemconfig.xml (preserving local credentials).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = REPO_ROOT / "config" / "p5-controller-profiles"
CONSOLE_PROFILES_DIR = REPO_ROOT / "kritika_test" / "profiles" / "console"
JOURNAL_FILENAME = ".p5-console-overlay-journal.json"
MIB = 1 << 20

NATIVE_LEFT_DZ_RAW = 7849
NATIVE_RIGHT_DZ_RAW = 8689
NATIVE_AXIS_MAX = 32767.0


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def no_links(path: Path) -> Path:
    resolved = Path(os.path.abspath(path))
    for candidate in (*reversed(resolved.parents), resolved):
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        require(
            not stat.S_ISLNK(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 0x400),
            f"Symlink or reparse point refused: {candidate}",
        )
    return resolved


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(no_links(path).read_bytes())


# ---------------------------------------------------------------------------
# 1. Hardware Matrix, Chord Keymap Schema & Anti-Drift Deadzone Definitions
# ---------------------------------------------------------------------------

HARDWARE_PROFILES: tuple[dict[str, object], ...] = (
    {
        "id": "xbox-wireless",
        "console_profile_xml": "xbox-wireless-4k-tv.xml",
        "vdf_filename": "steam_input_xbox_wireless.vdf",
        "display_name": "Xbox Wireless Controller (Series X|S / One)",
        "controller_type": "controller_xboxone",
        "usb_vid_pid": ["0x045E:0x02FD", "0x045E:0x0B12", "0x045E:0x028E"],
        "transport_layer": "Native XInput 1.3 (XINPUT1_3.dll) + Steam Input Chord Layer for LB/RB/LT/RT skill chords",
        "glyph_labels": {
            "south": "A",
            "east": "B",
            "west": "X",
            "north": "Y",
            "lb": "LB",
            "rb": "RB",
            "lt": "LT",
            "rt": "RT",
            "select": "View",
            "start": "Menu",
        },
        "stick_sensor_type": "ALPS Potentiometer",
        "deadzone": {
            "left_inner": 0.08,
            "left_outer": 0.94,
            "left_gamma": 1.30,
            "right_inner": 0.08,
            "right_outer": 0.94,
            "right_gamma": 1.40,
            "trigger_threshold_u8": 24,
            "trigger_outer_u8": 245,
        },
        "display_target": {
            "native_width": 3840,
            "native_height": 2160,
            "safe_width": 3840,
            "safe_height": 2160,
            "aspect_label": "16:9 (4K UHD TV)",
            "default_windows_dpi_pct": 150,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 0],
            "camera_fov_deg": 45,
            "recommended_ui_scale": 1.0,
            "max_fps": 120,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 96,
            "anim_cache_mib": 48,
            "tex_cache_mib": 96,
            "fx_cache_mib": 20,
            "map_cache_mib": 24,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 1,
            "bloom": 2,
            "effect_perf": 2,
            "object_qty": 2,
            "render_dist": 1000,
        },
        "extra_hardware_bindings": {},
    },
    {
        "id": "dualsense-ps5",
        "console_profile_xml": "dualsense-ps5-4k-tv.xml",
        "vdf_filename": "steam_input_dualsense_ps5.vdf",
        "display_name": "Sony DualSense Wireless Controller (PS5)",
        "controller_type": "controller_ps5",
        "usb_vid_pid": ["0x054C:0x0CE6", "0x054C:0x0DF2"],
        "transport_layer": "Steam Input HID -> XInput Translation (required because JFZR.exe lacks JoyShockLibrary.dll/hidapi.dll)",
        "glyph_labels": {
            "south": "Cross",
            "east": "Circle",
            "west": "Square",
            "north": "Triangle",
            "lb": "L1",
            "rb": "R1",
            "lt": "L2",
            "rt": "R2",
            "select": "Create",
            "start": "Options",
        },
        "stick_sensor_type": "Potentiometer / DualSense Edge Module",
        "deadzone": {
            "left_inner": 0.07,
            "left_outer": 0.95,
            "left_gamma": 1.30,
            "right_inner": 0.07,
            "right_outer": 0.95,
            "right_gamma": 1.38,
            "trigger_threshold_u8": 20,
            "trigger_outer_u8": 245,
        },
        "display_target": {
            "native_width": 3840,
            "native_height": 2160,
            "safe_width": 3840,
            "safe_height": 2160,
            "aspect_label": "16:9 (4K UHD TV)",
            "default_windows_dpi_pct": 150,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 0],
            "camera_fov_deg": 45,
            "recommended_ui_scale": 1.0,
            "max_fps": 120,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 96,
            "anim_cache_mib": 48,
            "tex_cache_mib": 96,
            "fx_cache_mib": 20,
            "map_cache_mib": 24,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 1,
            "bloom": 2,
            "effect_perf": 2,
            "object_qty": 2,
            "render_dist": 1000,
        },
        "extra_hardware_bindings": {
            "touchpad_left_click": "N (ShowWorldMapWindow)",
            "touchpad_right_click": "ToggleActionSet(TownMenuCursor)",
            "touchpad_surface_in_town": "RelativeMouseCursor",
            "gyro_in_town_cursor": "PrecisionMouseCursor (activated while touching touchpad or holding L2)",
        },
    },
    {
        "id": "switch-pro",
        "console_profile_xml": "switch-pro-1080p.xml",
        "vdf_filename": "steam_input_switch_pro.vdf",
        "display_name": "Nintendo Switch Pro Controller",
        "controller_type": "controller_switch_pro",
        "usb_vid_pid": ["0x057E:0x2009"],
        "transport_layer": "Steam Input HID -> XInput Translation (positional South/East/West/North layout + digital ZL/ZR instant threshold)",
        "glyph_labels": {
            "south": "B (South)",
            "east": "A (East)",
            "west": "Y (West)",
            "north": "X (North)",
            "lb": "L",
            "rb": "R",
            "lt": "ZL",
            "rt": "ZR",
            "select": "Minus (-)",
            "start": "Plus (+)",
        },
        "stick_sensor_type": "Switch Pro Long-Throw Potentiometer (requires 10% inner deadzone for snapback filtering)",
        "deadzone": {
            "left_inner": 0.10,
            "left_outer": 0.92,
            "left_gamma": 1.28,
            "right_inner": 0.10,
            "right_outer": 0.92,
            "right_gamma": 1.35,
            "trigger_threshold_u8": 8,
            "trigger_outer_u8": 255,
        },
        "display_target": {
            "native_width": 1920,
            "native_height": 1080,
            "safe_width": 1920,
            "safe_height": 1080,
            "aspect_label": "16:9 (1080p Monitor / TV)",
            "default_windows_dpi_pct": 100,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 0],
            "camera_fov_deg": 45,
            "recommended_ui_scale": 1.0,
            "max_fps": 60,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 64,
            "anim_cache_mib": 32,
            "tex_cache_mib": 64,
            "fx_cache_mib": 16,
            "map_cache_mib": 16,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 1,
            "bloom": 1,
            "effect_perf": 1,
            "object_qty": 1,
            "render_dist": 900,
        },
        "extra_hardware_bindings": {
            "capture_button": "F9 (ScreenShot)",
            "abxy_positional_mode": "Physical South(B)=Jump/Confirm, East(A)=Dodge/Cancel, West(Y)=NormalAttack, North(X)=SpecialAttack",
        },
    },
    {
        "id": "steam-deck",
        "console_profile_xml": "steam-deck-800p.xml",
        "vdf_filename": "steam_input_steam_deck.vdf",
        "display_name": "Valve Steam Deck / Steam Deck OLED (1280x800 16:10)",
        "controller_type": "controller_neptune",
        "usb_vid_pid": ["0x28DE:0x1205"],
        "transport_layer": "Steam Input Native Neptune Controller (XInput + L4/R4/L5/R5 Paddles + Dual Trackpads)",
        "glyph_labels": {
            "south": "A",
            "east": "B",
            "west": "X",
            "north": "Y",
            "lb": "L1",
            "rb": "R1",
            "lt": "L2",
            "rt": "R2",
            "select": "View",
            "start": "Menu",
        },
        "stick_sensor_type": "Capacitive Touch Thumbsticks",
        "deadzone": {
            "left_inner": 0.07,
            "left_outer": 0.95,
            "left_gamma": 1.25,
            "right_inner": 0.07,
            "right_outer": 0.95,
            "right_gamma": 1.32,
            "trigger_threshold_u8": 20,
            "trigger_outer_u8": 245,
        },
        "display_target": {
            "native_width": 1280,
            "native_height": 800,
            "safe_width": 1280,
            "safe_height": 720,
            "aspect_label": "16:10 Handheld (1280x800 native / 1280x720 safe-16:9 centered @ Y+40)",
            "default_windows_dpi_pct": 100,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 40],
            "camera_fov_deg": 48,
            "recommended_ui_scale": 1.15,
            "max_fps": 90,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 64,
            "anim_cache_mib": 32,
            "tex_cache_mib": 64,
            "fx_cache_mib": 16,
            "map_cache_mib": 16,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 0,
            "bloom": 1,
            "effect_perf": 1,
            "object_qty": 1,
            "render_dist": 800,
        },
        "extra_hardware_bindings": {
            "grip_l4": "Shift (Defence / Instant Dodge without releasing right thumb)",
            "grip_r4": "Space (Jump / Aerial Cancel)",
            "grip_l5": "Tab (DeadlySkillMode / EX Awakening)",
            "grip_r5": "CapsLock (ExpandQuickSlotSwap)",
            "right_trackpad": "1:1 Direct Mouse Cursor (Click = LeftMouse, Hold LT + Click = RightMouse)",
            "left_trackpad": "Touch Menu Quick Access (I Inventory / K Skill / L Quest / N WorldMap)",
        },
    },
    {
        "id": "rog-ally",
        "console_profile_xml": "rog-ally-1080p-120hz.xml",
        "vdf_filename": "steam_input_rog_ally.vdf",
        "display_name": "ASUS ROG Ally / ROG Ally X (1920x1080 120Hz)",
        "controller_type": "controller_xboxone",
        "usb_vid_pid": ["0x0B05:0x1ABE", "0x0B05:0x1B4C"],
        "transport_layer": "Armoury Crate SE Gamepad Mode (XInput 1.3) + Steam Input Chord Layer + M1/M2 Back Paddles",
        "glyph_labels": {
            "south": "A",
            "east": "B",
            "west": "X",
            "north": "Y",
            "lb": "LB",
            "rb": "RB",
            "lt": "LT",
            "rt": "RT",
            "select": "View",
            "start": "Menu",
        },
        "stick_sensor_type": "Handheld Low-Tension ALPS / Hall-Ready Potentiometer",
        "deadzone": {
            "left_inner": 0.08,
            "left_outer": 0.93,
            "left_gamma": 1.32,
            "right_inner": 0.08,
            "right_outer": 0.93,
            "right_gamma": 1.38,
            "trigger_threshold_u8": 22,
            "trigger_outer_u8": 240,
        },
        "display_target": {
            "native_width": 1920,
            "native_height": 1080,
            "safe_width": 1920,
            "safe_height": 1080,
            "aspect_label": "16:9 7-inch 120Hz VRR (Windows default 150% DPI -> requires HIGHDPIAWARE)",
            "default_windows_dpi_pct": 150,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 0],
            "camera_fov_deg": 45,
            "recommended_ui_scale": 1.15,
            "max_fps": 120,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 96,
            "anim_cache_mib": 48,
            "tex_cache_mib": 80,
            "fx_cache_mib": 20,
            "map_cache_mib": 24,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 1,
            "bloom": 1,
            "effect_perf": 1,
            "object_qty": 1,
            "render_dist": 900,
        },
        "extra_hardware_bindings": {
            "macro_m1": "Tab (DeadlySkillMode / EX Awakening)",
            "macro_m2": "Shift (Instant Dodge) or Armoury Crate Secondary Chord",
        },
    },
    {
        "id": "legion-go",
        "console_profile_xml": "legion-go-1600p.xml",
        "vdf_filename": "steam_input_legion_go.vdf",
        "display_name": "Lenovo Legion Go (2560x1600 16:10 144Hz)",
        "controller_type": "controller_xboxone",
        "usb_vid_pid": ["0x17EF:0x6182"],
        "transport_layer": "Legion TrueStrike XInput Mode + Steam Input Chord Layer + Built-in Right Touchpad",
        "glyph_labels": {
            "south": "A",
            "east": "B",
            "west": "X",
            "north": "Y",
            "lb": "LB",
            "rb": "RB",
            "lt": "LT",
            "rt": "RT",
            "select": "Legion-L/View",
            "start": "Legion-R/Menu",
        },
        "stick_sensor_type": "Hall-Effect Magnetic Sensor (ultra-low drift -> 5% inner deadzone)",
        "deadzone": {
            "left_inner": 0.05,
            "left_outer": 0.96,
            "left_gamma": 1.22,
            "right_inner": 0.05,
            "right_outer": 0.96,
            "right_gamma": 1.28,
            "trigger_threshold_u8": 18,
            "trigger_outer_u8": 248,
        },
        "display_target": {
            "native_width": 2560,
            "native_height": 1600,
            "safe_width": 2560,
            "safe_height": 1440,
            "aspect_label": "16:10 8.8-inch QHD+ 144Hz (2560x1600 native / 2560x1440 safe-16:9 centered @ Y+80; Windows 175-200% DPI -> requires HIGHDPIAWARE)",
            "default_windows_dpi_pct": 200,
            "requires_highdpiaware": True,
            "screen_mode": 0,
            "borderless_pos": [0, 80],
            "camera_fov_deg": 48,
            "recommended_ui_scale": 1.10,
            "max_fps": 144,
            "refresh_rate_lock": 0,
        },
        "engine_budget": {
            "warmup_mib": 96,
            "anim_cache_mib": 48,
            "tex_cache_mib": 96,
            "fx_cache_mib": 20,
            "map_cache_mib": 24,
            "physx_hz": 60,
            "physx_iter": 8,
            "shadow": 1,
            "bloom": 1,
            "effect_perf": 1,
            "object_qty": 1,
            "render_dist": 900,
        },
        "extra_hardware_bindings": {
            "back_y1": "Shift (Instant Dodge)",
            "back_y2": "Space (Jump)",
            "back_m2": "Tab (DeadlySkillMode / EX Awakening)",
            "back_m3": "CapsLock (ExpandQuickSlotSwap)",
            "right_touchpad": "Town UI Direct Mouse Cursor",
        },
    },
)

CHORD_KEYMAP_SCHEMA: dict[str, object] = {
    "schema": "kritika.p5.s08.chord_keymap.v1",
    "design_rationale": (
        "JFZR.exe polls XInputGetKeystroke once per frame (0x00FE6F91) and checks modifier fallback strictly against "
        "keyboard VK_SHIFT/VK_CONTROL/VK_MENU (0x00FE7B7E). While Resource/AppleMain/UI2/InputCommandPad.xml natively "
        "defines 3 presets (<set index='0|1|2'>) covering QuickSlot1..QuickSlot8 via PAD_L1/PAD_R1+ABXY, full 25+ slot "
        "ARPG bindings (1-9, Q/E/R/F/Tab, Z/X/C/V/T/G/Y/H, F1-F5), radial anti-drift deadzones, DualSense/Switch Pro "
        "HID translation, and Town Menu Cursor Mode are executed cleanly via Steam Input Action Sets + 4 Instant Chord Action Layers (LB, RB, LT, RT)."
    ),
    "steam_input_left_stick_vs_native_gamepad_note": (
        "In Steam Input VDF Group 1 (mode='dpad'), Steam Input intercepts the physical Left Stick and emits W/A/S/D "
        "keystrokes while masking raw XInput thumbstick pass-through so <Gamepad><enable value='true'/> does NOT cause "
        "double-input; keeping <Gamepad><enable value='true'/> preserves native XInputSetState dual-motor rumble and "
        "AutoTargetAngleExtendRate=1.2 soft-lock. Users who prefer native 360-degree AnalogStickMove may switch Group 1 "
        "to mode='joystick_move' in Steam Input."
    ),
    "action_sets": {
        "InGameCombat": {
            "description": "Default 3D combat & movement layer with 4 instant shoulder/trigger chord layers.",
            "base_bindings": {
                "left_stick": {"output": "W/A/S/D (or native AnalogStickMove when Gamepad/enable=true)", "commands": ["MoveFront", "MoveLeft", "MoveBack", "MoveRight"]},
                "left_stick_click_l3": {"output": "NumLock", "commands": ["RunFastRunToggle"]},
                "right_stick": {"output": "RelativeMouseMove (radial anti-drift curve)", "commands": ["AllMouse"]},
                "right_stick_click_r3": {"output": "MiddleMouse / CameraReset", "commands": ["CameraResetForward"]},
                "button_south_a": {"output": "Space", "commands": ["Jump", "NextDialog"]},
                "button_east_b": {"output": "Shift", "commands": ["Defence", "ShiftMode"]},
                "button_west_x": {"output": "LeftMouse", "commands": ["NormalAttack", "ShowNpcWindow"]},
                "button_north_y": {"output": "RightMouse", "commands": ["SpecialAttack", "RightMouseClickCancel"]},
                "dpad_up": {"output": "F1", "commands": ["QuickSlot17", "OK"]},
                "dpad_left": {"output": "F2", "commands": ["QuickSlot18", "Cancel"]},
                "dpad_right": {"output": "F3", "commands": ["QuickSlot19", "GotoVillage"]},
                "dpad_down": {"output": "F4", "commands": ["QuickSlot20", "RestartStage"]},
                "button_start": {"output": "Esc", "commands": ["SystemMenu", "UseCancel_Clsoe"]},
                "button_select": {"output": "ToggleActionSet(TownMenuCursor) + Ctrl", "commands": ["ShowMouseCursor"]},
                "bumper_lb_hold": {"output": "HoldActionLayer(Chord_LB)", "commands": []},
                "bumper_rb_hold": {"output": "HoldActionLayer(Chord_RB)", "commands": []},
                "trigger_lt_hold": {"output": "HoldActionLayer(Chord_LT)", "commands": []},
                "trigger_rt_hold": {"output": "HoldActionLayer(Chord_RT)", "commands": []},
            },
            "chord_layers": {
                "Chord_LB": {
                    "modifier": "LB (L1 / L)",
                    "role": "Primary Core Skills 1-4 & Special Combos Q/E/R + Interact F",
                    "bindings": {
                        "button_west_x": {"output": "1", "commands": ["QuickSlot1", "RewardSelect1"]},
                        "button_north_y": {"output": "2", "commands": ["QuickSlot2", "RewardSelect2"]},
                        "button_east_b": {"output": "3", "commands": ["QuickSlot3", "RewardSelect3"]},
                        "button_south_a": {"output": "4", "commands": ["QuickSlot4", "RewardSelect4"]},
                        "dpad_left": {"output": "Q", "commands": ["SpecialComboA"]},
                        "dpad_right": {"output": "E", "commands": ["SpecialComboB"]},
                        "dpad_up": {"output": "R", "commands": ["QuickSlot9"]},
                        "dpad_down": {"output": "F", "commands": ["CinematicDialogNextScript"]},
                    },
                },
                "Chord_RB": {
                    "modifier": "RB (R1 / R)",
                    "role": "Extended Skills 5-9 (including Pet 6/7 & Soul 8) + Lower Extended Slots Z/X/C",
                    "bindings": {
                        "button_west_x": {"output": "5", "commands": ["QuickSlot5"]},
                        "button_north_y": {"output": "6", "commands": ["PetSkill"]},
                        "button_east_b": {"output": "7", "commands": ["PetSkill2"]},
                        "button_south_a": {"output": "8", "commands": ["SoulSkill"]},
                        "dpad_up": {"output": "9", "commands": ["QuickSlot8"]},
                        "dpad_left": {"output": "Z", "commands": ["QuickSlot6"]},
                        "dpad_right": {"output": "X", "commands": ["QuickSlot7"]},
                        "dpad_down": {"output": "C", "commands": ["QuickSlot12"]},
                    },
                },
                "Chord_LT": {
                    "modifier": "LT (L2 / ZL)",
                    "role": "Upper-Row Burst Slots T/G/V/Y/H, QuickSlot Bar Swap (CapsLock) & Camera Zoom",
                    "bindings": {
                        "button_west_x": {"output": "T", "commands": ["QuickSlot10"]},
                        "button_north_y": {"output": "G", "commands": ["QuickSlot11"]},
                        "button_east_b": {"output": "V", "commands": ["QuickSlot13"]},
                        "button_south_a": {"output": "Y", "commands": ["QuickSlot14"]},
                        "dpad_left": {"output": "H", "commands": ["QuickSlot15"]},
                        "dpad_right": {"output": "CapsLock", "commands": ["ExpandQuickSlotSwap"]},
                        "dpad_up": {"output": "MouseWheelUp", "commands": ["CameraZoom"]},
                        "dpad_down": {"output": "MouseWheelDown", "commands": ["CameraZoom"]},
                    },
                },
                "Chord_RT": {
                    "modifier": "RT (R2 / ZR)",
                    "role": "EX / Awakening Skill Mode (Tab), Revive (F5), Dialog Submit & Core Panels (I/K/L/N)",
                    "bindings": {
                        "button_north_y": {"output": "Tab", "commands": ["DeadlySkillMode"]},
                        "button_west_x": {"output": "Enter", "commands": ["SubmitFrontMostPopup"]},
                        "button_south_a": {"output": "F5", "commands": ["Revive"]},
                        "button_east_b": {"output": "Esc", "commands": ["UseCancel_Clsoe"]},
                        "dpad_up": {"output": "I", "commands": ["ShowInventoryWindow"]},
                        "dpad_left": {"output": "K", "commands": ["ShowSkillWindow"]},
                        "dpad_right": {"output": "L", "commands": ["ShowQuestWindow"]},
                        "dpad_down": {"output": "N", "commands": ["ShowWorldMapWindow"]},
                    },
                },
            },
        },
        "TownMenuCursor": {
            "description": "Dedicated Scaleform Town UI / Inventory / Enhancement / Shop virtual cursor action set.",
            "bindings": {
                "right_stick": {"output": "VirtualMouseCursor (high precision)", "commands": ["AllMouse"]},
                "left_stick": {"output": "ArrowKeys / ScrollList", "commands": []},
                "button_south_a": {"output": "LeftMouse", "commands": ["ShowNpcWindow"]},
                "button_east_b": {"output": "RightMouse", "commands": ["RightMouseClickCancel", "ContextMenu"]},
                "button_west_x": {"output": "Shift+LeftMouse", "commands": ["ShiftMode"]},
                "button_north_y": {"output": "Alt+LeftMouse", "commands": ["AltMode"]},
                "bumper_lb": {"output": "F1", "commands": ["OK"]},
                "bumper_rb": {"output": "F2", "commands": ["Cancel"]},
                "trigger_lt_hold": {"output": "MouseSpeedDampen_0.35x", "commands": []},
                "trigger_rt_hold": {"output": "LeftMouseDragHold", "commands": []},
                "dpad_up": {"output": "MouseWheelUp", "commands": []},
                "dpad_down": {"output": "MouseWheelDown", "commands": []},
                "dpad_left": {"output": "M", "commands": ["ShowMailboxWindow"]},
                "dpad_right": {"output": "J", "commands": ["ShowDailyMissionPopup"]},
                "button_start": {"output": "Esc", "commands": ["UseCancel_Clsoe", "SystemMenu"]},
                "button_select": {"output": "ToggleActionSet(InGameCombat)", "commands": ["ShowMouseCursor"]},
            },
        },
    },
    "required_key_coverage": [
        "1", "2", "3", "4", "5", "6", "7", "8", "9",
        "Q", "E", "R", "F", "Tab",
        "F1", "F2", "F3", "F4", "F5",
        "CapsLock", "Shift", "Space", "LeftMouse", "RightMouse", "Esc",
    ],
}


# ---------------------------------------------------------------------------
# 2. Anti-Drift Radial Deadzone Math vs Native JFZR.exe Axial Deadzone
# ---------------------------------------------------------------------------

def eval_native_jfzr_axial_deadzone(raw_x: int, raw_y: int, dz_raw: int = NATIVE_LEFT_DZ_RAW) -> tuple[float, float]:
    """Exact replica of JFZR.exe 0x00FE6BD0 axial deadzone filter."""
    if -dz_raw <= raw_x <= dz_raw:
        out_x = 0.0
    else:
        sign_x = dz_raw if raw_x > 0 else -dz_raw
        out_x = (raw_x - sign_x) / (NATIVE_AXIS_MAX - dz_raw)
    if -dz_raw <= raw_y <= dz_raw:
        out_y = 0.0
    else:
        sign_y = dz_raw if raw_y > 0 else -dz_raw
        out_y = -((raw_y - sign_y) / (NATIVE_AXIS_MAX - dz_raw))
    return (out_x, out_y)


def eval_radial_deadzone_curve(
    norm_x: float,
    norm_y: float,
    d_in: float,
    d_out: float,
    gamma: float,
) -> tuple[float, float]:
    """Radial inner-deadzone filtering + outer saturation compensation + power response curve.

    Preserves exact 360-degree vector angle theta = atan2(y, x) while suppressing stick drift
    inside r <= d_in and guaranteeing full 1.0 saturation at r >= d_out.
    """
    require(0.0 <= d_in < d_out <= 1.0, f"Invalid deadzone bounds: d_in={d_in}, d_out={d_out}")
    require(gamma > 0.0, f"Invalid gamma: {gamma}")
    r = math.hypot(norm_x, norm_y)
    if r <= d_in or r == 0.0:
        return (0.0, 0.0)
    if r >= d_out:
        r_mapped = 1.0
    else:
        r_mapped = ((r - d_in) / (d_out - d_in)) ** gamma
    scale = r_mapped / r
    return (norm_x * scale, norm_y * scale)


def build_deadzone_curves_catalog() -> dict[str, object]:
    sample_radii = [round(i * 0.05, 2) for i in range(21)]
    theta_deg = 76.0
    theta_rad = math.radians(theta_deg)
    diag_x = 0.80 * math.cos(theta_rad)
    diag_y = 0.80 * math.sin(theta_rad)
    nat_ox, nat_oy = eval_native_jfzr_axial_deadzone(
        int(round(diag_x * NATIVE_AXIS_MAX)),
        int(round(diag_y * NATIVE_AXIS_MAX)),
        NATIVE_LEFT_DZ_RAW,
    )
    nat_angle_deg = math.degrees(math.atan2(-nat_oy, nat_ox))

    curves: dict[str, object] = {}
    for prof in HARDWARE_PROFILES:
        pid = str(prof["id"])
        dz = dict(prof["deadzone"])  # type: ignore[arg-type]
        l_in, l_out, l_gam = float(dz["left_inner"]), float(dz["left_outer"]), float(dz["left_gamma"])
        r_in, r_out, r_gam = float(dz["right_inner"]), float(dz["right_outer"]), float(dz["right_gamma"])

        left_lut = [
            {
                "r_in": r,
                "r_out": round(math.hypot(*eval_radial_deadzone_curve(r, 0.0, l_in, l_out, l_gam)), 5),
            }
            for r in sample_radii
        ]
        right_lut = [
            {
                "r_in": r,
                "r_out": round(math.hypot(*eval_radial_deadzone_curve(r, 0.0, r_in, r_out, r_gam)), 5),
            }
            for r in sample_radii
        ]
        rad_ox, rad_oy = eval_radial_deadzone_curve(diag_x, diag_y, l_in, l_out, l_gam)
        rad_angle_deg = math.degrees(math.atan2(rad_oy, rad_ox))
        curves[pid] = {
            "sensor_type": prof["stick_sensor_type"],
            "parameters": dz,
            "diagonal_76deg_angle_error_deg": round(abs(rad_angle_deg - theta_deg), 6),
            "left_stick_lut": left_lut,
            "right_stick_lut": right_lut,
        }

    return {
        "schema": "kritika.p5.s08.deadzone_curves.v1",
        "formula": "v_out = 0 if r <= d_in else min(1.0, ((r - d_in) / (d_out - d_in)) ** gamma) * (v / r)",
        "native_jfzr_defect_benchmark": {
            "function_va": "0x00fe6bd0",
            "left_dz_raw": NATIVE_LEFT_DZ_RAW,
            "left_dz_pct": round(NATIVE_LEFT_DZ_RAW / NATIVE_AXIS_MAX * 100.0, 2),
            "right_dz_raw": NATIVE_RIGHT_DZ_RAW,
            "right_dz_pct": round(NATIVE_RIGHT_DZ_RAW / NATIVE_AXIS_MAX * 100.0, 2),
            "test_input_polar": {"r": 0.80, "angle_deg": theta_deg},
            "native_output_vector": [round(nat_ox, 5), round(-nat_oy, 5)],
            "native_output_angle_deg": round(nat_angle_deg, 3),
            "native_angle_snap_error_deg": round(abs(nat_angle_deg - theta_deg), 3),
            "explanation": "At 76 deg (14 deg off North) with 80% stick tilt, raw X=6341 < 7849 is zeroed by 0x00FE6BD0, snapping character movement to 90.0 deg pure North (14.0 deg angular error).",
        },
        "profiles": curves,
    }


# ---------------------------------------------------------------------------
# 3. Scaleform Stage (1600x720 NO_SCALE/TL) + NewConstraints(1920, 1080) & DPI Math
# ---------------------------------------------------------------------------

def simulate_new_constraints_element(
    canvas_w: int,
    canvas_h: int,
    orig_x: float,
    orig_y: float,
    orig_w: float,
    orig_h: float,
    ui_scale: float = 1.0,
) -> dict[str, float | str]:
    """Exact mathematical replica of Main.swf __Packages.Allm.NewConstraints.update (FWS 0x284E43)."""
    base_w, base_h = 1920.0, 1080.0
    rx = canvas_w / base_w
    ry = canvas_h / base_h
    s = min(rx, ry)

    is_fullscreen_bg = (orig_w == base_w and orig_h == base_h)
    eff_u = 1.0 if is_fullscreen_bg else ui_scale

    xscale_pct = s * 100.0 * eff_u
    yscale_pct = s * 100.0 * eff_u
    w1 = orig_w * s
    h1 = orig_h * s
    wu = w1 * eff_u
    hu = h1 * eff_u

    # getAnchor (FWS 0x2856E3): elementX < canvasW - (elementX + elementW) => LEFT else RIGHT
    anchor_h = "LEFT" if orig_x < (base_w - (orig_x + orig_w)) else "RIGHT"
    anchor_v = "TOP" if orig_y < (base_h - (orig_y + orig_h)) else "BOTTOM"

    if is_fullscreen_bg:
        final_x = 0.0
        final_y = 0.0
    else:
        if anchor_h == "LEFT":
            x_base = orig_x * rx
        else:
            x_base = canvas_w - (base_w - (orig_x + orig_w)) * rx - w1
        ratio_x = x_base / (canvas_w - w1) if (canvas_w - w1) != 0 else 0.0
        final_x = float(math.floor(x_base - ratio_x * (wu - w1)))

        if anchor_v == "TOP":
            y_base = orig_y * ry
        else:
            y_base = canvas_h - (base_h - (orig_y + orig_h)) * ry - h1
        ratio_y = y_base / (canvas_h - h1) if (canvas_h - h1) != 0 else 0.0
        final_y = float(math.floor(y_base - ratio_y * (hu - h1)))

    return {
        "anchor": f"{anchor_h}_{anchor_v}",
        "scale_s": round(s, 6),
        "xscale_pct": round(xscale_pct, 3),
        "yscale_pct": round(yscale_pct, 3),
        "x": final_x,
        "y": final_y,
        "rendered_w": round(wu, 2),
        "rendered_h": round(hu, 2),
    }


def simulate_scaleform_viewport_matrix() -> dict[str, object]:
    scenarios = [
        {"id": "4k_tv_150dpi_unfixed", "phys_w": 3840, "phys_h": 2160, "dpi_pct": 150, "highdpiaware": False, "render_w": 3840, "render_h": 2160, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "4k_tv_200dpi_unfixed", "phys_w": 3840, "phys_h": 2160, "dpi_pct": 200, "highdpiaware": False, "render_w": 3840, "render_h": 2160, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "4k_tv_highdpiaware_healed", "phys_w": 3840, "phys_h": 2160, "dpi_pct": 150, "highdpiaware": True, "render_w": 3840, "render_h": 2160, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "ultrawide_21x9_native", "phys_w": 3440, "phys_h": 1440, "dpi_pct": 100, "highdpiaware": True, "render_w": 3440, "render_h": 1440, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "ultrawide_21x9_safe16x9", "phys_w": 3440, "phys_h": 1440, "dpi_pct": 100, "highdpiaware": True, "render_w": 2560, "render_h": 1440, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "super_ultrawide_32x9_native", "phys_w": 5120, "phys_h": 1440, "dpi_pct": 100, "highdpiaware": True, "render_w": 5120, "render_h": 1440, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "super_ultrawide_32x9_safe21x9", "phys_w": 5120, "phys_h": 1440, "dpi_pct": 100, "highdpiaware": True, "render_w": 3440, "render_h": 1440, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "super_ultrawide_32x9_safe16x9", "phys_w": 5120, "phys_h": 1440, "dpi_pct": 100, "highdpiaware": True, "render_w": 2560, "render_h": 1440, "ui_scale": 1.0, "vfov_deg": 45.0},
        {"id": "steam_deck_800p_16x10_native", "phys_w": 1280, "phys_h": 800, "dpi_pct": 100, "highdpiaware": True, "render_w": 1280, "render_h": 800, "ui_scale": 1.15, "vfov_deg": 48.0},
        {"id": "steam_deck_720p_safe16x9", "phys_w": 1280, "phys_h": 800, "dpi_pct": 100, "highdpiaware": True, "render_w": 1280, "render_h": 720, "ui_scale": 1.15, "vfov_deg": 45.0},
        {"id": "rog_ally_1080p_150dpi_healed", "phys_w": 1920, "phys_h": 1080, "dpi_pct": 150, "highdpiaware": True, "render_w": 1920, "render_h": 1080, "ui_scale": 1.15, "vfov_deg": 45.0},
        {"id": "legion_go_1600p_16x10_healed", "phys_w": 2560, "phys_h": 1600, "dpi_pct": 200, "highdpiaware": True, "render_w": 2560, "render_h": 1600, "ui_scale": 1.10, "vfov_deg": 48.0},
        {"id": "legion_go_1440p_safe16x9", "phys_w": 2560, "phys_h": 1600, "dpi_pct": 200, "highdpiaware": True, "render_w": 2560, "render_h": 1440, "ui_scale": 1.10, "vfov_deg": 45.0},
    ]
    results: list[dict[str, object]] = []
    for sc in scenarios:
        pw, ph = int(sc["phys_w"]), int(sc["phys_h"])
        rw, rh = int(sc["render_w"]), int(sc["render_h"])
        dpi_scale = 1.0 if bool(sc["highdpiaware"]) else (int(sc["dpi_pct"]) / 100.0)
        ui_scale = float(sc["ui_scale"])
        vfov_rad = math.radians(float(sc["vfov_deg"]))
        hfov_deg = math.degrees(2.0 * math.atan(math.tan(vfov_rad / 2.0) * (rw / float(rh))))

        hotspot_dx_bottom_right = round(rw * (1.0 - 1.0 / dpi_scale), 2)
        hotspot_dy_bottom_right = round(rh * (1.0 - 1.0 / dpi_scale), 2)

        bg = simulate_new_constraints_element(rw, rh, 0, 0, 1920, 1080, ui_scale)
        skillbar = simulate_new_constraints_element(rw, rh, 560, 960, 800, 110, ui_scale)
        minimap = simulate_new_constraints_element(rw, rh, 1660, 20, 240, 240, ui_scale)

        ideal_center_x = (rw - float(skillbar["rendered_w"])) / 2.0
        skillbar_center_shift_px = round(float(skillbar["x"]) - ideal_center_x, 2)
        unmasked_right_px = round(rw - float(bg["rendered_w"]), 2)
        unmasked_bottom_px = round(rh - float(bg["rendered_h"]), 2)

        results.append(
            {
                **sc,
                "centered_window_offset": [(pw - rw) // 2, (ph - rh) // 2],
                "effective_dwm_scale": dpi_scale,
                "bottom_right_mouse_hotspot_drift_px": [hotspot_dx_bottom_right, hotspot_dy_bottom_right],
                "horizontal_fov_deg": round(hfov_deg, 2),
                "fullscreen_backdrop_1920x1080": bg,
                "unmasked_backdrop_gap_px": {"right": unmasked_right_px, "bottom": unmasked_bottom_px},
                "quickslot_bar_560_960_800x110": skillbar,
                "quickslot_bar_asymmetric_shift_px": skillbar_center_shift_px,
                "minimap_1660_20_240x240": minimap,
            }
        )
    return {
        "schema": "kritika.p5.s08.scaleform_viewport_matrix.v1",
        "swf_header_stage_px": [1600, 720],
        "swf_stage_mode": "Stage.scaleMode = NO_SCALE; Stage.align = TL",
        "new_constraints_canvas_px": [1920, 1080],
        "scenarios": results,
    }


# ---------------------------------------------------------------------------
# 4. Steam Input .vdf & Console KritikaProfile XML Generators
# ---------------------------------------------------------------------------

def render_steam_input_vdf(profile: dict[str, object]) -> str:
    pid = str(profile["id"])
    title = f"Kritika P5 S08 - {profile['display_name']}"
    ctype = str(profile["controller_type"])
    dz = dict(profile["deadzone"])  # type: ignore[arg-type]
    l_in_i = int(round(float(dz["left_inner"]) * 32767))
    l_out_i = int(round(float(dz["left_outer"]) * 32767))
    r_in_i = int(round(float(dz["right_inner"]) * 32767))
    r_out_i = int(round(float(dz["right_outer"]) * 32767))
    trig_min = int(dz["trigger_threshold_u8"])
    trig_max = int(dz["trigger_outer_u8"])

    extra_blocks = ""
    extra_group_bindings = ""
    extra_switch_bindings = ""

    if pid == "steam-deck":
        extra_blocks = (
            '\n\t"group"\n'
            '\t{\n'
            '\t\t"id"\t\t"20"\n'
            '\t\t"mode"\t\t"absolute_mouse"\n'
            '\t\t"description"\t\t"Steam Deck Right Trackpad 1:1 Mouse + Click"\n'
            '\t\t"inputs"\n'
            '\t\t{\n'
            '\t\t\t"click"\n'
            '\t\t\t{\n'
            '\t\t\t\t"activators"\n'
            '\t\t\t\t{\n'
            '\t\t\t\t\t"Full_Press"\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t"bindings"\n'
            '\t\t\t\t\t\t{\n'
            '\t\t\t\t\t\t\t"binding"\t\t"mouse_button LEFT, LeftClick"\n'
            '\t\t\t\t\t\t}\n'
            '\t\t\t\t\t}\n'
            '\t\t\t\t}\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t}\n'
            '\t"group"\n'
            '\t{\n'
            '\t\t"id"\t\t"21"\n'
            '\t\t"mode"\t\t"switches"\n'
            '\t\t"description"\t\t"Steam Deck Back Grip Paddles L4/R4/L5/R5"\n'
            '\t\t"inputs"\n'
            '\t\t{\n'
            '\t\t\t"button_back_left"\t\t{ "binding"\t"key_press LEFT_SHIFT, Dodge" }\n'
            '\t\t\t"button_back_right"\t\t{ "binding"\t"key_press SPACE, Jump" }\n'
            '\t\t\t"button_back_left_upper"\t{ "binding"\t"key_press TAB, DeadlySkillMode" }\n'
            '\t\t\t"button_back_right_upper"\t{ "binding"\t"key_press CAPSLOCK, ExpandQuickSlotSwap" }\n'
            '\t\t}\n'
            '\t}'
        )
        extra_group_bindings = '\n\t\t\t"20"\t\t"right_trackpad active"\n\t\t\t"21"\t\t"switch active"'
    elif pid == "dualsense-ps5":
        extra_blocks = (
            '\n\t"group"\n'
            '\t{\n'
            '\t\t"id"\t\t"20"\n'
            '\t\t"mode"\t\t"absolute_mouse"\n'
            '\t\t"description"\t\t"DualSense Split Touchpad Cursor & WorldMap/TownMode"\n'
            '\t\t"inputs"\n'
            '\t\t{\n'
            '\t\t\t"click"\n'
            '\t\t\t{\n'
            '\t\t\t\t"activators"\n'
            '\t\t\t\t{\n'
            '\t\t\t\t\t"Full_Press"\n'
            '\t\t\t\t\t{\n'
            '\t\t\t\t\t\t"bindings"\n'
            '\t\t\t\t\t\t{\n'
            '\t\t\t\t\t\t\t"binding"\t\t"key_press N, ShowWorldMapWindow"\n'
            '\t\t\t\t\t\t}\n'
            '\t\t\t\t\t}\n'
            '\t\t\t\t}\n'
            '\t\t\t}\n'
            '\t\t}\n'
            '\t}'
        )
        extra_group_bindings = '\n\t\t\t"20"\t\t"center_trackpad active"'
    elif pid == "switch-pro":
        extra_switch_bindings = '\n\t\t\t\t"button_capture"\t\t"key_press F9, ScreenShot"'
    elif pid in ("rog-ally", "legion-go"):
        extra_blocks = (
            '\n\t"group"\n'
            '\t{\n'
            '\t\t"id"\t\t"20"\n'
            '\t\t"mode"\t\t"switches"\n'
            f'\t\t"description"\t\t"{pid} Handheld Rear Macro Paddles"\n'
            '\t\t"inputs"\n'
            '\t\t{\n'
            '\t\t\t"button_back_left"\t\t{ "binding"\t"key_press TAB, DeadlySkillMode" }\n'
            '\t\t\t"button_back_right"\t\t{ "binding"\t"key_press LEFT_SHIFT, Dodge" }\n'
            '\t\t}\n'
            '\t}'
        )
        extra_group_bindings = '\n\t\t\t"20"\t\t"switch active"'

    return f""""controller_mappings"
{{
\t"version"\t\t"3"
\t"revision"\t\t"1"
\t"title"\t\t"{title}"
\t"description"\t\t"Kritika (JFZR.exe) Phase 5 S08 Layered Chord Keymap (1-9, Q/E/R/F/Tab, Potions F1-F4, Awakening & Town Cursor Mode) with Radial Anti-Drift Deadzone."
\t"creator"\t\t"Kritika-P5-S08-Console-Host-Adapt"
\t"controller_type"\t\t"{ctype}"
\t"actions"
\t{{
\t\t"InGameCombat"
\t\t{{
\t\t\t"title"\t\t"In-Game 3D Combat"
\t\t\t"legacy_set"\t\t"1"
\t\t}}
\t\t"TownMenuCursor"
\t\t{{
\t\t\t"title"\t\t"Town UI & Inventory Cursor"
\t\t\t"legacy_set"\t\t"1"
\t\t}}
\t}}
\t"action_layers"
\t{{
\t\t"Chord_LB"
\t\t{{
\t\t\t"title"\t\t"LB Chord: Skills 1-4 & Q/E/R/F"
\t\t\t"legacy_set"\t\t"1"
\t\t\t"parent_set_name"\t\t"InGameCombat"
\t\t}}
\t\t"Chord_RB"
\t\t{{
\t\t\t"title"\t\t"RB Chord: Skills 5-9 & Z/X/C"
\t\t\t"legacy_set"\t\t"1"
\t\t\t"parent_set_name"\t\t"InGameCombat"
\t\t}}
\t\t"Chord_LT"
\t\t{{
\t\t\t"title"\t\t"LT Chord: Upper Slots T/G/V/Y/H, CapsLock Swap & Zoom"
\t\t\t"legacy_set"\t\t"1"
\t\t\t"parent_set_name"\t\t"InGameCombat"
\t\t}}
\t\t"Chord_RT"
\t\t{{
\t\t\t"title"\t\t"RT Chord: Tab Awakening, F5 Revive & Panels I/K/L/N"
\t\t\t"legacy_set"\t\t"1"
\t\t\t"parent_set_name"\t\t"InGameCombat"
\t\t}}
\t\t"TownPrecisionDampen"
\t\t{{
\t\t\t"title"\t\t"Town Cursor Precision Dampen (0.35x Mouse Speed)"
\t\t\t"legacy_set"\t\t"1"
\t\t\t"parent_set_name"\t\t"TownMenuCursor"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"1"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Left Stick Radial Anti-Drift 360 Move"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press W, MoveFront" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press S, MoveBack" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press A, MoveLeft" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press D, MoveRight" }}
\t\t\t"click"\t\t\t{{ "binding"\t"key_press NUMLOCK, RunFastRunToggle" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"requires_click"\t\t"0"
\t\t\t"layout"\t\t"0"
\t\t\t"deadzone_inner_radius"\t\t"{l_in_i}"
\t\t\t"deadzone_outer_radius"\t\t"{l_out_i}"
\t\t\t"deadzone_shape"\t\t"1"
\t\t\t"analog_emulation_active"\t\t"1"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"2"
\t\t"mode"\t\t"joystick_mouse"
\t\t"description"\t\t"Right Stick Radial Anti-Drift Camera & Town Cursor"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"mouse_button MIDDLE, CameraReset" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{r_in_i}"
\t\t\t"deadzone_outer_radius"\t\t"{r_out_i}"
\t\t\t"deadzone_shape"\t\t"1"
\t\t\t"curve_exponent"\t\t"{dz['right_gamma']}"
\t\t\t"sensitivity"\t\t"165"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"3"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"Base Combat ABXY (Jump / Dodge / NormalAttack / SpecialAttack)"
\t\t"inputs"
\t\t{{
\t\t\t"button_a"\t\t{{ "binding"\t"key_press SPACE, Jump" }}
\t\t\t"button_b"\t\t{{ "binding"\t"key_press LEFT_SHIFT, Defence_Dodge" }}
\t\t\t"button_x"\t\t{{ "binding"\t"mouse_button LEFT, NormalAttack" }}
\t\t\t"button_y"\t\t{{ "binding"\t"mouse_button RIGHT, SpecialAttack" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"4"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Base D-Pad Quick Potions F1-F4"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press F1, QuickSlot17_Potion1" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press F2, QuickSlot18_Potion2" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press F3, QuickSlot19_Potion3" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press F4, QuickSlot20_Potion4" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"5"
\t\t"mode"\t\t"trigger"
\t\t"description"\t\t"Left Trigger Hold -> Chord_LT"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"controller_action HOLD_ACTION_LAYER Chord_LT 1" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{trig_min}"
\t\t\t"deadzone_outer_radius"\t\t"{trig_max}"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"6"
\t\t"mode"\t\t"trigger"
\t\t"description"\t\t"Right Trigger Hold -> Chord_RT"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"controller_action HOLD_ACTION_LAYER Chord_RT 1" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{trig_min}"
\t\t\t"deadzone_outer_radius"\t\t"{trig_max}"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"11"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"Chord_LB ABXY -> QuickSlot 1-4"
\t\t"inputs"
\t\t{{
\t\t\t"button_x"\t\t{{ "binding"\t"key_press 1, QuickSlot1" }}
\t\t\t"button_y"\t\t{{ "binding"\t"key_press 2, QuickSlot2" }}
\t\t\t"button_b"\t\t{{ "binding"\t"key_press 3, QuickSlot3" }}
\t\t\t"button_a"\t\t{{ "binding"\t"key_press 4, QuickSlot4" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"12"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Chord_LB D-Pad -> Q / E / R / F"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press Q, SpecialComboA" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press E, SpecialComboB" }}
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press R, QuickSlot9" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press F, Interact_NextDialog" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"13"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"Chord_RB ABXY -> Skills 5, 6(Pet1), 7(Pet2), 8(Soul)"
\t\t"inputs"
\t\t{{
\t\t\t"button_x"\t\t{{ "binding"\t"key_press 5, QuickSlot5" }}
\t\t\t"button_y"\t\t{{ "binding"\t"key_press 6, PetSkill" }}
\t\t\t"button_b"\t\t{{ "binding"\t"key_press 7, PetSkill2" }}
\t\t\t"button_a"\t\t{{ "binding"\t"key_press 8, SoulSkill" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"14"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Chord_RB D-Pad -> 9 / Z / X / C"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press 9, QuickSlot8_Slot9" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press Z, QuickSlot6" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press X, QuickSlot7" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press C, QuickSlot12" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"15"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"Chord_LT ABXY -> Upper Slots T / G / V / Y"
\t\t"inputs"
\t\t{{
\t\t\t"button_x"\t\t{{ "binding"\t"key_press T, QuickSlot10" }}
\t\t\t"button_y"\t\t{{ "binding"\t"key_press G, QuickSlot11" }}
\t\t\t"button_b"\t\t{{ "binding"\t"key_press V, QuickSlot13" }}
\t\t\t"button_a"\t\t{{ "binding"\t"key_press Y, QuickSlot14" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"16"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Chord_LT D-Pad -> H / CapsLock Swap / Wheel Zoom"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press H, QuickSlot15" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press CAPSLOCK, ExpandQuickSlotSwap" }}
\t\t\t"dpad_north"\t\t{{ "binding"\t"mouse_wheel UP, CameraZoomIn" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"mouse_wheel DOWN, CameraZoomOut" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"17"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"Chord_RT ABXY -> Tab Awakening / Enter / F5 Revive / Esc"
\t\t"inputs"
\t\t{{
\t\t\t"button_y"\t\t{{ "binding"\t"key_press TAB, DeadlySkillMode_Awakening" }}
\t\t\t"button_x"\t\t{{ "binding"\t"key_press RETURN, SubmitFrontMostPopup" }}
\t\t\t"button_a"\t\t{{ "binding"\t"key_press F5, Revive" }}
\t\t\t"button_b"\t\t{{ "binding"\t"key_press ESCAPE, ClosePopup" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"18"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"Chord_RT D-Pad -> Inventory(I) / Skill(K) / Quest(L) / WorldMap(N)"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press I, ShowInventoryWindow" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press K, ShowSkillWindow" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press L, ShowQuestWindow" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press N, ShowWorldMapWindow" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"19"
\t\t"mode"\t\t"four_buttons"
\t\t"description"\t\t"TownMenuCursor ABXY -> LClick / RClick / Shift+LeftMouse / Alt+LeftMouse"
\t\t"inputs"
\t\t{{
\t\t\t"button_a"\t\t{{ "binding"\t"mouse_button LEFT, TownLeftClick" }}
\t\t\t"button_b"\t\t{{ "binding"\t"mouse_button RIGHT, TownRightClick" }}
\t\t\t"button_x"
\t\t\t{{
\t\t\t\t"activators"
\t\t\t\t{{
\t\t\t\t\t"Full_Press"
\t\t\t\t\t{{
\t\t\t\t\t\t"bindings"
\t\t\t\t\t\t{{
\t\t\t\t\t\t\t"binding"\t\t"key_press LEFT_SHIFT, ShiftLinkMode"
\t\t\t\t\t\t\t"binding"\t\t"mouse_button LEFT, ShiftLeftClick"
\t\t\t\t\t\t}}
\t\t\t\t\t}}
\t\t\t\t}}
\t\t\t}}
\t\t\t"button_y"
\t\t\t{{
\t\t\t\t"activators"
\t\t\t\t{{
\t\t\t\t\t"Full_Press"
\t\t\t\t\t{{
\t\t\t\t\t\t"bindings"
\t\t\t\t\t\t{{
\t\t\t\t\t\t\t"binding"\t\t"key_press LEFT_ALT, AltIdentifyUnsealMode"
\t\t\t\t\t\t\t"binding"\t\t"mouse_button LEFT, AltLeftClick"
\t\t\t\t\t\t}}
\t\t\t\t\t}}
\t\t\t\t}}
\t\t\t}}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"22"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"TownMenuCursor Left Stick -> ArrowKeys / ScrollList"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"key_press UP_ARROW, ScrollUp" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"key_press DOWN_ARROW, ScrollDown" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press LEFT_ARROW, PageLeft" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press RIGHT_ARROW, PageRight" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{l_in_i}"
\t\t\t"deadzone_outer_radius"\t\t"{l_out_i}"
\t\t\t"deadzone_shape"\t\t"1"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"23"
\t\t"mode"\t\t"dpad"
\t\t"description"\t\t"TownMenuCursor D-Pad -> MouseWheelUp / MouseWheelDown / Mailbox(M) / DailyMission(J)"
\t\t"inputs"
\t\t{{
\t\t\t"dpad_north"\t\t{{ "binding"\t"mouse_wheel UP, ListWheelUp" }}
\t\t\t"dpad_south"\t\t{{ "binding"\t"mouse_wheel DOWN, ListWheelDown" }}
\t\t\t"dpad_west"\t\t{{ "binding"\t"key_press M, ShowMailboxWindow" }}
\t\t\t"dpad_east"\t\t{{ "binding"\t"key_press J, ShowDailyMissionPopup" }}
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"24"
\t\t"mode"\t\t"trigger"
\t\t"description"\t\t"TownMenuCursor Left Trigger Hold -> MouseSpeedDampen_0.35x"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"controller_action HOLD_ACTION_LAYER TownPrecisionDampen 1" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{trig_min}"
\t\t\t"deadzone_outer_radius"\t\t"{trig_max}"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"25"
\t\t"mode"\t\t"trigger"
\t\t"description"\t\t"TownMenuCursor Right Trigger Hold -> LeftMouseDragHold"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"mouse_button LEFT, LeftMouseDragHold" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{trig_min}"
\t\t\t"deadzone_outer_radius"\t\t"{trig_max}"
\t\t}}
\t}}
\t"group"
\t{{
\t\t"id"\t\t"26"
\t\t"mode"\t\t"joystick_mouse"
\t\t"description"\t\t"TownPrecisionDampen Right Stick 0.35x Precision Cursor"
\t\t"inputs"
\t\t{{
\t\t\t"click"\t\t{{ "binding"\t"mouse_button LEFT, PrecisionLeftClick" }}
\t\t}}
\t\t"settings"
\t\t{{
\t\t\t"deadzone_inner_radius"\t\t"{r_in_i}"
\t\t\t"deadzone_outer_radius"\t\t"{r_out_i}"
\t\t\t"deadzone_shape"\t\t"1"
\t\t\t"curve_exponent"\t\t"{dz['right_gamma']}"
\t\t\t"sensitivity"\t\t"58"
\t\t}}
\t}}{extra_blocks}
\t"preset"
\t{{
\t\t"id"\t\t"0"
\t\t"name"\t\t"InGameCombat"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"1"\t\t"joystick active"
\t\t\t"2"\t\t"right_joystick active"
\t\t\t"3"\t\t"button_diamond active"
\t\t\t"4"\t\t"dpad active"
\t\t\t"5"\t\t"left_trigger active"
\t\t\t"6"\t\t"right_trigger active"{extra_group_bindings}
\t\t}}
\t\t"switch_bindings"
\t\t{{
\t\t\t"bindings"
\t\t\t{{
\t\t\t\t"button_escape"\t\t"key_press ESCAPE, SystemMenu"
\t\t\t\t"button_menu"\t\t"controller_action CHANGE_PRESET TownMenuCursor 0, ToggleTownCursor"
\t\t\t\t"left_bumper"\t\t"controller_action HOLD_ACTION_LAYER Chord_LB 1"
\t\t\t\t"right_bumper"\t\t"controller_action HOLD_ACTION_LAYER Chord_RB 1"{extra_switch_bindings}
\t\t\t}}
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"1"
\t\t"name"\t\t"TownMenuCursor"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"22"\t\t"joystick active"
\t\t\t"2"\t\t"right_joystick active"
\t\t\t"19"\t\t"button_diamond active"
\t\t\t"23"\t\t"dpad active"
\t\t\t"24"\t\t"left_trigger active"
\t\t\t"25"\t\t"right_trigger active"
\t\t}}
\t\t"switch_bindings"
\t\t{{
\t\t\t"bindings"
\t\t\t{{
\t\t\t\t"button_escape"\t\t"key_press ESCAPE, CloseWindow"
\t\t\t\t"button_menu"\t\t"controller_action CHANGE_PRESET InGameCombat 0, ReturnToCombat"
\t\t\t\t"left_bumper"\t\t"key_press F1, DialogOK_Repair"
\t\t\t\t"right_bumper"\t\t"key_press F2, DialogCancel"
\t\t\t}}
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"2"
\t\t"name"\t\t"Chord_LB"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"11"\t\t"button_diamond active"
\t\t\t"12"\t\t"dpad active"
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"3"
\t\t"name"\t\t"Chord_RB"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"13"\t\t"button_diamond active"
\t\t\t"14"\t\t"dpad active"
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"4"
\t\t"name"\t\t"Chord_LT"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"15"\t\t"button_diamond active"
\t\t\t"16"\t\t"dpad active"
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"5"
\t\t"name"\t\t"Chord_RT"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"17"\t\t"button_diamond active"
\t\t\t"18"\t\t"dpad active"
\t\t}}
\t}}
\t"preset"
\t{{
\t\t"id"\t\t"6"
\t\t"name"\t\t"TownPrecisionDampen"
\t\t"group_source_bindings"
\t\t{{
\t\t\t"26"\t\t"right_joystick active"
\t\t}}
\t}}
}}
"""


def render_console_profile_xml(profile: dict[str, object]) -> str:
    pid = str(profile["id"])
    xml_stem = str(profile["console_profile_xml"]).removesuffix(".xml")
    disp = dict(profile["display_target"])  # type: ignore[arg-type]
    bud = dict(profile["engine_budget"])  # type: ignore[arg-type]
    dz = dict(profile["deadzone"])  # type: ignore[arg-type]

    anim_b = int(bud["anim_cache_mib"]) * MIB
    tex_b = int(bud["tex_cache_mib"]) * MIB
    fx_b = int(bud["fx_cache_mib"]) * MIB
    map_b = int(bud["map_cache_mib"]) * MIB
    w = int(disp["native_width"])
    h = int(disp["native_height"])
    sw = int(disp["safe_width"])
    sh = int(disp["safe_height"])
    bx, by = disp["borderless_pos"]  # type: ignore[misc]

    return f"""<?xml version='1.0' encoding='utf-8'?>
<KritikaProfile name="{xml_stem}" deviceId="{pid}" warmupMiB="{bud['warmup_mib']}">
  <ConsoleHostAdapt
    steamInputVdf="config/p5-controller-profiles/{profile['vdf_filename']}"
    controllerType="{profile['controller_type']}"
    highDpiAware="{str(bool(disp['requires_highdpiaware'])).lower()}"
    nativeResolution="{w}x{h}"
    safe16x9Resolution="{sw}x{sh}"
    safeBorderlessOffset="{bx},{by}"
    recommendedUiScale="{disp['recommended_ui_scale']}"
    leftRadialDeadzone="{dz['left_inner']}..{dz['left_outer']}@gamma={dz['left_gamma']}"
    rightRadialDeadzone="{dz['right_inner']}..{dz['right_outer']}@gamma={dz['right_gamma']}" />
  <System>
    <Gamepad>
      <enable value="true" />
    </Gamepad>
    <camera>
      <fov value="{disp['camera_fov_deg']}" />
    </camera>
    <Cache>
      <AnimationFormatCacheMemory value="{anim_b}" />
      <SharedTextureCacheMemory value="{tex_b}" />
      <SharedEffectTextureCacheMemory value="{fx_b}" />
      <SharedMapObjectTextureCacheMemory value="{map_b}" />
    </Cache>
    <Graphics>
      <BackgroundLoadMipmap value="true" />
    </Graphics>
    <preload>
      <usemappreload value="true" />
    </preload>
    <dev>
      <emptyworkingset value="false" />
    </dev>
    <Physx>
      <timestepinverse value="{bud['physx_hz']}" />
      <interation value="{bud['physx_iter']}" />
      <gpuHeapSize value="32" />
      <hwPageMax value="256" />
      <hwConvexMax value="2048" />
      <loadstaticobject value="true" />
      <enablevisualization value="false" />
    </Physx>
  </System>
  <Option>
    <Resolution type="int2" value="({w}, {h} )" />
    <ScreenMode type="uint32" value="{disp['screen_mode']}" />
    <FXAAEnable type="uint32" value="1" />
    <ShadowRendering type="uint32" value="{bud['shadow']}" />
    <BlurEffect type="uint32" value="0" />
    <ObjectQuantity type="uint32" value="{bud['object_qty']}" />
    <EffectPerformance type="uint32" value="{bud['effect_perf']}" />
    <RenderingDistance type="float" value="{bud['render_dist']}" />
    <StarFilterQuality type="int32" value="1" />
    <BloomQuality type="int32" value="{bud['bloom']}" />
    <RefreshRateLock type="uint32" value="{disp['refresh_rate_lock']}" />
    <ForegroundMaxFrameRate type="float" value="{disp['max_fps']}" />
    <BackgroundMaxFrameRate type="float" value="30" />
  </Option>
</KritikaProfile>
"""


def render_input_command_pad_template_xml() -> str:
    """Reference InputCommandPad.xml matching real Resource/AppleMain/UI2/InputCommandPad.xml schema."""
    return """<?xml version="1.0" encoding="utf-8"?>
<!-- Reference baseline matching real Resource/AppleMain/UI2/InputCommandPad.xml (<commands><set index="0|1|2"><item id="..."><padKey value="..." /></item>).
     Native client presets cover QuickSlot1..QuickSlot8 via PAD_L1/PAD_R1+ABXY; full 25+ ARPG slots & TownMenuCursor are provided by Steam Input .vdf templates. -->
<commands>
  <set index="0">
    <item id="RightMouseClickMove" />
    <item id="ShiftMode" />
    <item id="CinematicDialogNextScript" />
    <item id="SystemMenu" />
    <item id="Jump" />
    <item id="QuickSlot1" />
    <item id="QuickSlot2" />
    <item id="QuickSlot3" />
    <item id="QuickSlot4" />
    <item id="QuickSlot5" />
    <item id="QuickSlot6" />
    <item id="QuickSlot7" />
    <item id="QuickSlot8" />
    <item id="SpecialAttack" />
    <item id="SpecialComboA" />
    <item id="SpecialComboB" />
    <item id="Defence" />
    <item id="NormalAttack" />
    <item id="CameraResetForward" />
    <item id="CameraResetReverse" />
  </set>
  <set index="1">
    <item id="RightMouseClickMove">
      <padKey value="PAD_Y" />
    </item>
    <item id="ShiftMode">
      <padKey value="PAD_R2" />
    </item>
    <item id="CinematicDialogNextScript">
      <padKey value="PAD_S1" />
    </item>
    <item id="SystemMenu">
      <padKey value="PAD_S2" />
    </item>
    <item id="Jump">
      <padKey value="PAD_L2" />
    </item>
    <item id="QuickSlot1">
      <padKey value="PAD_L1+PAD_X" />
    </item>
    <item id="QuickSlot2">
      <padKey value="PAD_L1+PAD_Y" />
    </item>
    <item id="QuickSlot3">
      <padKey value="PAD_L1+PAD_A" />
    </item>
    <item id="QuickSlot4">
      <padKey value="PAD_L1+PAD_B" />
    </item>
    <item id="QuickSlot5">
      <padKey value="PAD_R1+PAD_X" />
    </item>
    <item id="QuickSlot6">
      <padKey value="PAD_R1+PAD_Y" />
    </item>
    <item id="QuickSlot7">
      <padKey value="PAD_R1+PAD_A" />
    </item>
    <item id="QuickSlot8">
      <padKey value="PAD_R1+PAD_B" />
    </item>
    <item id="SpecialAttack">
      <padKey value="PAD_Y" />
    </item>
    <item id="SpecialComboA">
      <padKey value="PAD_A" />
    </item>
    <item id="SpecialComboB">
      <padKey value="PAD_B" />
    </item>
    <item id="Defence">
      <padKey value="PAD_R2" />
    </item>
    <item id="NormalAttack">
      <padKey value="PAD_X" />
    </item>
    <item id="CameraResetForward">
      <padKey value="PAD_L3_CLICK" />
    </item>
    <item id="CameraResetReverse">
      <padKey value="undefined" />
    </item>
  </set>
  <set index="2">
    <item id="RightMouseClickMove">
      <padKey value="PAD_Y" />
    </item>
    <item id="ShiftMode">
      <padKey value="PAD_R2" />
    </item>
    <item id="CinematicDialogNextScript">
      <padKey value="PAD_S2" />
    </item>
    <item id="SystemMenu">
      <padKey value="PAD_S1" />
    </item>
    <item id="Jump">
      <padKey value="PAD_L2" />
    </item>
    <item id="QuickSlot1">
      <padKey value="PAD_L1+PAD_X" />
    </item>
    <item id="QuickSlot2">
      <padKey value="PAD_L1+PAD_Y" />
    </item>
    <item id="QuickSlot3">
      <padKey value="PAD_L1+PAD_A" />
    </item>
    <item id="QuickSlot4">
      <padKey value="PAD_L1+PAD_B" />
    </item>
    <item id="QuickSlot5">
      <padKey value="PAD_R1+PAD_X" />
    </item>
    <item id="QuickSlot6">
      <padKey value="PAD_R1+PAD_Y" />
    </item>
    <item id="QuickSlot7">
      <padKey value="PAD_R1+PAD_A" />
    </item>
    <item id="QuickSlot8">
      <padKey value="PAD_R1+PAD_B" />
    </item>
    <item id="SpecialAttack">
      <padKey value="PAD_Y" />
    </item>
    <item id="SpecialComboA">
      <padKey value="PAD_A" />
    </item>
    <item id="SpecialComboB">
      <padKey value="PAD_B" />
    </item>
    <item id="Defence">
      <padKey value="PAD_R2" />
    </item>
    <item id="NormalAttack">
      <padKey value="PAD_X" />
    </item>
    <item id="CameraResetForward">
      <padKey value="PAD_L3_CLICK" />
    </item>
    <item id="CameraResetReverse">
      <padKey value="undefined" />
    </item>
  </set>
</commands>
"""


# ---------------------------------------------------------------------------
# 5. Valve KeyValues VDF v3 Recursive Parser & Schema Validator
# ---------------------------------------------------------------------------

def parse_vdf(text: str) -> dict[str, object]:
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|\{|\}', text)
    pos = 0

    def parse_block() -> dict[str, object]:
        nonlocal pos
        node: dict[str, object] = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return node
            require(tok.startswith('"') and tok.endswith('"'), f"Expected quoted VDF key, got: {tok}")
            key = tok[1:-1]
            pos += 1
            require(pos < len(tokens), f"Unexpected EOF after VDF key {key}")
            nxt = tokens[pos]
            if nxt == "{":
                pos += 1
                val: object = parse_block()
            else:
                require(nxt.startswith('"') and nxt.endswith('"'), f"Expected quoted VDF value for {key}, got: {nxt}")
                val = nxt[1:-1]
                pos += 1
            if key in node:
                existing = node[key]
                if isinstance(existing, list):
                    existing.append(val)
                else:
                    node[key] = [existing, val]
            else:
                node[key] = val
        raise ValueError("Unclosed '{' in VDF")

    root: dict[str, object] = {}
    while pos < len(tokens):
        k_tok = tokens[pos]
        require(k_tok.startswith('"') and k_tok.endswith('"'), f"Expected root VDF key, got: {k_tok}")
        k = k_tok[1:-1]
        pos += 1
        require(pos < len(tokens) and tokens[pos] == "{", f"Expected '{{' after root key {k}")
        pos += 1
        root[k] = parse_block()
    return root


def validate_vdf_schema(vdf_text: str, filename: str) -> None:
    parsed = parse_vdf(vdf_text)
    require("controller_mappings" in parsed, f"{filename}: missing controller_mappings root")
    cm = parsed["controller_mappings"]
    require(isinstance(cm, dict), f"{filename}: invalid controller_mappings body")
    require(cm.get("version") == "3", f"{filename}: expected version 3")
    actions = cm.get("actions")
    require(isinstance(actions, dict) and "InGameCombat" in actions and "TownMenuCursor" in actions, f"{filename}: missing action sets")
    layers = cm.get("action_layers")
    require(
        isinstance(layers, dict) and all(k in layers for k in ("Chord_LB", "Chord_RB", "Chord_LT", "Chord_RT", "TownPrecisionDampen")),
        f"{filename}: missing LB/RB/LT/RT chord or TownPrecisionDampen layers",
    )
    required_vdf_tokens = [
        "key_press 1,", "key_press 2,", "key_press 3,", "key_press 4,", "key_press 5,",
        "key_press 6,", "key_press 7,", "key_press 8,", "key_press 9,",
        "key_press Q,", "key_press E,", "key_press R,", "key_press F,", "key_press TAB,",
        "key_press F1,", "key_press F2,", "key_press F3,", "key_press F4,", "key_press F5,",
        "key_press CAPSLOCK,", "key_press SPACE,", "key_press LEFT_SHIFT,",
        "mouse_button LEFT,", "mouse_button RIGHT,", "TownMenuCursor",
        "ShiftLeftClick", "AltLeftClick", "LeftMouseDragHold", "TownPrecisionDampen",
        "key_press UP_ARROW,", "key_press M,", "key_press J,",
    ]
    for req in required_vdf_tokens:
        require(req in vdf_text, f"{filename}: missing required binding '{req}'")


# ---------------------------------------------------------------------------
# 6. Idempotent Non-Destructive option.xml (UTF-16LE BOM) & systemconfig.xml Patcher
# ---------------------------------------------------------------------------

def read_xml_strict(path: Path, max_bytes: int = 32 * MIB) -> tuple[str, bytes]:
    path = no_links(path)
    require(path.is_file() and path.stat().st_size <= max_bytes, f"Missing or oversized XML: {path}")
    raw = path.read_bytes()
    require(not raw.startswith(b"\xfe\xff"), f"UTF-16BE unsupported: {path}")
    if raw.startswith(b"\xff\xfe"):
        bom = b"\xff\xfe"
        text = raw[2:].decode("utf-16le")
    elif raw.startswith(b"\xef\xbb\xbf"):
        bom = b"\xef\xbb\xbf"
        text = raw[3:].decode("utf-8")
    else:
        bom = b""
        text = raw.decode("utf-8")
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I), f"DTD/XXE rejected: {path}")
    ET.fromstring(text)
    return text, bom


def upsert_option_tag_preserving_text(xml_text: str, tag: str, typ: str, val: str) -> tuple[str, bool]:
    """Non-destructively updates or inserts <Tag type="..." value="..." /> inside /allm/Option
    without altering comments, whitespace, attribute ordering of unrelated nodes, or XML header."""
    root = ET.fromstring(xml_text)
    require(root.tag == "allm", "Expected <allm> root in option.xml")
    opts = root.findall("Option")
    require(len(opts) == 1, "Expected exactly one /allm/Option element")
    existing = opts[0].findall(tag)
    require(len(existing) <= 1, f"Ambiguous duplicate option node: {tag}")

    canonical = f'<{tag} type="{typ}" value="{val}" />'
    pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*/>")
    matches = list(pattern.finditer(xml_text))

    if len(existing) == 1 and len(matches) == 1:
        if existing[0].attrib.get("type") == typ and existing[0].attrib.get("value") == val:
            return xml_text, False
        m = matches[0]
        updated = xml_text[: m.start()] + canonical + xml_text[m.end() :]
        return updated, True

    if len(existing) == 0:
        m_close = re.search(r"</Option\s*>", xml_text)
        if m_close:
            nl = "\r\n" if "\r\n" in xml_text else "\n"
            ins = f"  {canonical}{nl}" if nl in xml_text[max(0, m_close.start() - 8) : m_close.start() + 1] else canonical
            updated = xml_text[: m_close.start()] + ins + xml_text[m_close.start() :]
            return updated, True
        m_self = re.search(r"(<Option\b[^>]*?)\s*/>", xml_text)
        require(m_self is not None, "Could not locate <Option> insertion point")
        updated = xml_text[: m_self.start()] + f"{m_self.group(1)}>{canonical}</Option>" + xml_text[m_self.end() :]
        return updated, True

    raise ValueError(f"Unsupported non-self-closing option tag structure for {tag}")


def upsert_systemconfig_tag_preserving_text(xml_text: str, section: str, key: str, val: str) -> tuple[str, bool]:
    """Non-destructively updates or inserts <section><key value="..."/></section> inside <config>
    while preserving comments, <autologin>, <publisher_tencent>, and formatting."""
    root = ET.fromstring(xml_text)
    require(root.tag == "config", "Expected <config> root in systemconfig.xml")
    nl = "\r\n" if "\r\n" in xml_text else "\n"

    sec_pat = re.compile(rf"(<{re.escape(section)}\b[^>]*>)(.*?)(</{re.escape(section)}\s*>)", re.S)
    sec_m = sec_pat.search(xml_text)
    leaf = f'<{key} value="{val}" />'
    if sec_m:
        body = sec_m.group(2)
        key_pat = re.compile(rf"<{re.escape(key)}\b[^>]*/>")
        km = key_pat.search(body)
        if km:
            cur_el = ET.fromstring(km.group(0))
            if cur_el.attrib.get("value") == val:
                return xml_text, False
            new_body = body[: km.start()] + leaf + body[km.end() :]
        else:
            new_body = body + f"  {leaf}{nl}  "
        updated = xml_text[: sec_m.start(2)] + new_body + xml_text[sec_m.end(2) :]
        return updated, True

    close_m = re.search(r"</config\s*>", xml_text)
    require(close_m is not None, "Could not locate </config> closing tag")
    block = f"  <{section}>{nl}    {leaf}{nl}  </{section}>{nl}"
    updated = xml_text[: close_m.start()] + block + xml_text[close_m.start() :]
    return updated, True


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target = no_links(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def get_profile_by_id(profile_id: str) -> dict[str, object]:
    for prof in HARDWARE_PROFILES:
        stem = str(prof["console_profile_xml"]).removesuffix(".xml")
        if profile_id in (prof["id"], stem):
            return prof
    valid = [str(p["id"]) for p in HARDWARE_PROFILES]
    raise ValueError(f"Unknown profile '{profile_id}'. Valid IDs: {', '.join(valid)}")


def load_console_profile_root(prof: dict[str, object], target_dir: Path) -> tuple[ET.Element, str]:
    """Read installed kritika_test/profiles/console/<profile>.xml from disk when present."""
    xml_name = str(prof["console_profile_xml"])
    disk_candidates = [
        target_dir / "profiles" / "console" / xml_name,
        CONSOLE_PROFILES_DIR / xml_name,
    ]
    for cand in disk_candidates:
        if cand.is_file():
            txt, _ = read_xml_strict(cand)
            root = ET.fromstring(txt)
            require(root.tag == "KritikaProfile", f"Invalid console profile XML root in {cand}")
            return root, str(cand)
    return ET.fromstring(render_console_profile_xml(prof)), "builtin-rendered"


def apply_profile_to_target(
    profile_id: str,
    target_dir: Path,
    aspect_mode: str = "native",
    dry_run: bool = False,
) -> dict[str, object]:
    target_dir = no_links(target_dir)
    prof = get_profile_by_id(profile_id)
    xml_stem = str(prof["console_profile_xml"]).removesuffix(".xml")
    prof_root, profile_source = load_console_profile_root(prof, target_dir)

    disp = dict(prof["display_target"])  # type: ignore[arg-type]
    adapt_el = prof_root.find("ConsoleHostAdapt")
    native_w, native_h = int(disp["native_width"]), int(disp["native_height"])
    safe_w, safe_h = int(disp["safe_width"]), int(disp["safe_height"])
    if adapt_el is not None:
        m_nat = re.fullmatch(r"(\d+)x(\d+)", adapt_el.attrib.get("nativeResolution", ""))
        m_safe = re.fullmatch(r"(\d+)x(\d+)", adapt_el.attrib.get("safe16x9Resolution", ""))
        if m_nat:
            native_w, native_h = int(m_nat.group(1)), int(m_nat.group(2))
        if m_safe:
            safe_w, safe_h = int(m_safe.group(1)), int(m_safe.group(2))

    if aspect_mode == "safe-16x9":
        w, h = safe_w, safe_h
    elif aspect_mode == "safe-21x9" and native_w >= 3440:
        w, h = 3440, native_h
    else:
        w, h = native_w, native_h

    option_path = target_dir / "option.xml"
    syscfg_path = target_dir / "systemconfig.xml"
    journal_path = target_dir / JOURNAL_FILENAME

    opt_existed = option_path.exists()
    opt_orig_bytes = option_path.read_bytes() if opt_existed else None
    if opt_existed:
        opt_text, _ = read_xml_strict(option_path)
    else:
        opt_text = '<allm version="(0,0)"><Option type="Option" version="(1,0)"></Option></allm>'

    opt_changed = not opt_existed
    opt_node = prof_root.find("Option")
    require(opt_node is not None, "Profile missing <Option>")
    for child in opt_node:
        typ = child.attrib["type"]
        val = f"({w}, {h} )" if child.tag == "Resolution" else child.attrib["value"]
        opt_text, chg = upsert_option_tag_preserving_text(opt_text, child.tag, typ, val)
        opt_changed = opt_changed or chg

    new_opt_bytes = b"\xff\xfe" + opt_text.encode("utf-16le")
    ET.fromstring(new_opt_bytes[2:].decode("utf-16le"))
    if opt_existed and opt_orig_bytes == new_opt_bytes:
        opt_changed = False

    sys_existed = syscfg_path.exists()
    sys_orig_bytes = syscfg_path.read_bytes() if sys_existed else None
    sys_changed = False
    new_sys_bytes: bytes | None = None
    if sys_existed:
        sys_text, sys_bom = read_xml_strict(syscfg_path)
        sys_node = prof_root.find("System")
        require(sys_node is not None, "Profile missing <System>")
        for sec in sys_node:
            for prop in sec:
                val = prop.attrib["value"]
                if sec.tag == "camera" and prop.tag == "fov" and aspect_mode == "safe-16x9":
                    val = "45"
                sys_text, chg = upsert_systemconfig_tag_preserving_text(sys_text, sec.tag, prop.tag, val)
                sys_changed = sys_changed or chg
        enc = "utf-16le" if sys_bom == b"\xff\xfe" else "utf-8"
        new_sys_bytes = sys_bom + sys_text.encode(enc)
        ET.fromstring(sys_text)
        if sys_orig_bytes == new_sys_bytes:
            sys_changed = False

    summary = {
        "profile_id": prof["id"],
        "profile_name": xml_stem,
        "profile_source": profile_source,
        "aspect_mode": aspect_mode,
        "resolution": f"{w}x{h}",
        "dry_run": dry_run,
        "option_changed": opt_changed,
        "systemconfig_changed": sys_changed,
    }
    if dry_run or (not opt_changed and not sys_changed):
        return summary

    journal: dict[str, object]
    if journal_path.exists():
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    else:
        journal = {"version": 1, "files": {}}

    files_map = dict(journal["files"])  # type: ignore[arg-type]
    if opt_changed:
        bak_opt = target_dir / "option.xml.before-p5-console.bak"
        if "option.xml" not in files_map:
            if opt_existed and opt_orig_bytes is not None:
                atomic_write_bytes(bak_opt, opt_orig_bytes)
                files_map["option.xml"] = {"existed": True, "backup": bak_opt.name, "orig_sha256": sha256_bytes(opt_orig_bytes)}
            else:
                files_map["option.xml"] = {"existed": False, "backup": None, "orig_sha256": None}
        atomic_write_bytes(option_path, new_opt_bytes)
        files_map["option.xml"]["applied_sha256"] = sha256_bytes(new_opt_bytes)

    if sys_changed and new_sys_bytes is not None:
        bak_sys = target_dir / "systemconfig.xml.before-p5-console.bak"
        if "systemconfig.xml" not in files_map:
            require(sys_orig_bytes is not None, "Expected systemconfig original bytes")
            atomic_write_bytes(bak_sys, sys_orig_bytes)
            files_map["systemconfig.xml"] = {"existed": True, "backup": bak_sys.name, "orig_sha256": sha256_bytes(sys_orig_bytes)}
        atomic_write_bytes(syscfg_path, new_sys_bytes)
        files_map["systemconfig.xml"]["applied_sha256"] = sha256_bytes(new_sys_bytes)

    journal["files"] = files_map
    journal["active_profile"] = prof["id"]
    journal["active_resolution"] = f"{w}x{h}"
    atomic_write_bytes(journal_path, (json.dumps(journal, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return summary


def rollback_target(target_dir: Path, force: bool = False) -> dict[str, object]:
    target_dir = no_links(target_dir)
    journal_path = target_dir / JOURNAL_FILENAME
    if not journal_path.exists():
        return {"rolled_back": False, "reason": "no_journal"}

    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    files_map = dict(journal.get("files", {}))

    # Preflight conflict & backup integrity checks before mutating any file
    for fname, meta in files_map.items():
        fpath = target_dir / fname
        applied_sha = meta.get("applied_sha256")
        orig_sha = meta.get("orig_sha256")
        if not force and applied_sha and fpath.is_file():
            cur_sha = sha256_bytes(fpath.read_bytes())
            require(
                cur_sha in (applied_sha, orig_sha),
                f"Refusing rollback: {fname} was modified after apply (sha256={cur_sha}). Pass --force to overwrite.",
            )
        if meta.get("existed"):
            bak_path = target_dir / str(meta["backup"])
            require(bak_path.is_file(), f"Missing rollback backup: {bak_path}")
            bak_bytes = bak_path.read_bytes()
            require(sha256_bytes(bak_bytes) == orig_sha, f"Backup SHA-256 mismatch for {fname}")

    restored: list[str] = []
    for fname, meta in files_map.items():
        fpath = target_dir / fname
        if meta.get("existed"):
            bak_path = target_dir / str(meta["backup"])
            bak_bytes = bak_path.read_bytes()
            atomic_write_bytes(fpath, bak_bytes)
            bak_path.unlink()
            restored.append(fname)
        else:
            if fpath.exists():
                fpath.unlink()
            restored.append(f"deleted:{fname}")
    journal_path.unlink()
    return {"rolled_back": True, "restored": restored}


# ---------------------------------------------------------------------------
# 7. Repository Asset Builder & Comprehensive Self-Test
# ---------------------------------------------------------------------------

def build_repo_assets() -> dict[str, str]:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONSOLE_PROFILES_DIR.mkdir(parents=True, exist_ok=True)

    written: dict[str, str] = {}

    def write_utf8_lf(path: Path, content: str) -> None:
        normalized = content.replace("\r\n", "\n")
        if not normalized.endswith("\n"):
            normalized += "\n"
        data = normalized.encode("utf-8")
        atomic_write_bytes(path, data)
        written[str(path.relative_to(REPO_ROOT))] = sha256_bytes(data)

    matrix_payload = {
        "schema": "kritika.p5.s08.controller_matrix.v1",
        "generated_by": "tools/p5_build_console_overlay.py",
        "profile_count": len(HARDWARE_PROFILES),
        "profiles": list(HARDWARE_PROFILES),
    }
    write_utf8_lf(CONFIG_DIR / "controller_matrix.json", json.dumps(matrix_payload, ensure_ascii=False, indent=2))
    write_utf8_lf(CONFIG_DIR / "deadzone_curves.json", json.dumps(build_deadzone_curves_catalog(), ensure_ascii=False, indent=2))
    write_utf8_lf(CONFIG_DIR / "chord_keymap_schema.json", json.dumps(CHORD_KEYMAP_SCHEMA, ensure_ascii=False, indent=2))
    write_utf8_lf(CONFIG_DIR / "scaleform_viewport_matrix.json", json.dumps(simulate_scaleform_viewport_matrix(), ensure_ascii=False, indent=2))
    write_utf8_lf(CONFIG_DIR / "InputCommandPad.template.xml", render_input_command_pad_template_xml())

    for prof in HARDWARE_PROFILES:
        vdf_text = render_steam_input_vdf(prof)
        validate_vdf_schema(vdf_text, str(prof["vdf_filename"]))
        write_utf8_lf(CONFIG_DIR / str(prof["vdf_filename"]), vdf_text)

        xml_text = render_console_profile_xml(prof)
        ET.fromstring(xml_text)
        write_utf8_lf(CONSOLE_PROFILES_DIR / str(prof["console_profile_xml"]), xml_text)

    return written


def run_self_test() -> int:
    require(CONFIG_DIR.is_dir(), f"Missing {CONFIG_DIR}")
    require(CONSOLE_PROFILES_DIR.is_dir(), f"Missing {CONSOLE_PROFILES_DIR}")

    for prof in HARDWARE_PROFILES:
        vdf_path = CONFIG_DIR / str(prof["vdf_filename"])
        require(vdf_path.is_file(), f"Missing VDF: {vdf_path}")
        validate_vdf_schema(vdf_path.read_text(encoding="utf-8"), vdf_path.name)

        cxml_path = CONSOLE_PROFILES_DIR / str(prof["console_profile_xml"])
        require(cxml_path.is_file(), f"Missing console profile XML: {cxml_path}")
        croot = ET.fromstring(cxml_path.read_text(encoding="utf-8"))
        require(croot.tag == "KritikaProfile", f"Invalid root in {cxml_path.name}")
        gp_en = croot.find("./System/Gamepad/enable")
        require(gp_en is not None and gp_en.attrib.get("value") == "true", f"Missing Gamepad/enable=true in {cxml_path.name}")

        dz = dict(prof["deadzone"])  # type: ignore[arg-type]
        d_in, d_out, gam = float(dz["left_inner"]), float(dz["left_outer"]), float(dz["left_gamma"])
        require(eval_radial_deadzone_curve(0.0, 0.0, d_in, d_out, gam) == (0.0, 0.0), "Origin must map to (0,0)")
        require(eval_radial_deadzone_curve(d_in * 0.99, 0.0, d_in, d_out, gam) == (0.0, 0.0), "Inner deadzone must suppress drift")
        sat_x, sat_y = eval_radial_deadzone_curve(d_out, 0.0, d_in, d_out, gam)
        require(abs(math.hypot(sat_x, sat_y) - 1.0) < 1e-9, "Outer saturation must reach 1.0")
        for deg in range(7, 360, 23):
            rad = math.radians(deg)
            ox, oy = eval_radial_deadzone_curve(0.65 * math.cos(rad), 0.65 * math.sin(rad), d_in, d_out, gam)
            out_rad = math.atan2(oy, ox)
            diff = abs(math.atan2(math.sin(out_rad - rad), math.cos(out_rad - rad)))
            require(diff < 1e-9, f"Radial deadzone distorted vector angle at {deg} deg: err={diff}")

    vp = simulate_scaleform_viewport_matrix()
    by_id = {str(s["id"]): s for s in vp["scenarios"]}  # type: ignore[index]
    require(by_id["4k_tv_150dpi_unfixed"]["bottom_right_mouse_hotspot_drift_px"] == [1280.0, 720.0], "4K@150% drift must be +1280,+720")
    require(by_id["4k_tv_200dpi_unfixed"]["bottom_right_mouse_hotspot_drift_px"] == [1920.0, 1080.0], "4K@200% drift must be +1920,+1080")
    require(by_id["4k_tv_highdpiaware_healed"]["bottom_right_mouse_hotspot_drift_px"] == [0.0, 0.0], "Healed 4K drift must be 0,0")
    require(by_id["super_ultrawide_32x9_native"]["unmasked_backdrop_gap_px"]["right"] == 2560.0, "32:9 unmasked backdrop gap must be 2560px")
    require(by_id["super_ultrawide_32x9_safe16x9"]["unmasked_backdrop_gap_px"]["right"] == 0.0, "Safe 16:9 on 32:9 must have 0 backdrop gap")
    require(by_id["steam_deck_800p_16x10_native"]["unmasked_backdrop_gap_px"]["bottom"] == 80.0, "1280x800 16:10 bottom gap must be 80px")
    require(by_id["steam_deck_720p_safe16x9"]["unmasked_backdrop_gap_px"]["bottom"] == 0.0, "1280x720 safe 16:9 bottom gap must be 0px")

    with tempfile.TemporaryDirectory(prefix="kritika-p5-s08-test-") as tmp:
        tdir = Path(tmp)
        opt_file = tdir / "option.xml"
        sys_file = tdir / "systemconfig.xml"

        orig_opt_xml = (
            '<?xml version="1.0" encoding="utf-16"?>\r\n'
            '<allm version="(0,0)">\r\n'
            '  <Option type="Option">\r\n'
            '    <Audio Master="0.8" />\r\n'
            '    <CustomOption value="keep-me-intact" />\r\n'
            '    <!-- ' + ("user-comment-" * 9000) + ' -->\r\n'
            '  </Option>\r\n'
            '</allm>\r\n'
        )
        orig_opt_bytes = b"\xff\xfe" + orig_opt_xml.encode("utf-16le")
        opt_file.write_bytes(orig_opt_bytes)

        orig_sys_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<config>\n'
            '  <publisher_tencent><accountid value="local-secret-10001" /><serverip value="127.0.0.1" /><serverport value="3332" /></publisher_tencent>\n'
            '  <autologin><id value="local-secret-10001" /><password value="do-not-touch" /></autologin>\n'
            '  <camera><fov value="45" /><addCameraHeight value="2.5" /></camera>\n'
            '</config>\n'
        )
        orig_sys_bytes = orig_sys_xml.encode("utf-8")
        sys_file.write_bytes(orig_sys_bytes)

        dry = apply_profile_to_target("steam-deck", tdir, aspect_mode="native", dry_run=True)
        require(dry["option_changed"] is True and dry["systemconfig_changed"] is True, "Expected dry-run changes")
        require(opt_file.read_bytes() == orig_opt_bytes and sys_file.read_bytes() == orig_sys_bytes, "Dry-run modified disk!")

        res1 = apply_profile_to_target("steam-deck", tdir, aspect_mode="native", dry_run=False)
        require(res1["option_changed"] is True and res1["systemconfig_changed"] is True, "Expected apply changes")
        patched_opt_bytes = opt_file.read_bytes()
        patched_sys_bytes = sys_file.read_bytes()
        require(patched_opt_bytes[:2] == b"\xff\xfe", "option.xml lost UTF-16LE BOM")
        parsed_opt = ET.fromstring(patched_opt_bytes[2:].decode("utf-16le"))
        require(parsed_opt.find("./Option/Resolution").attrib["value"] == "(1280, 800 )", "Wrong Steam Deck resolution")
        require(parsed_opt.find("./Option/CustomOption").attrib["value"] == "keep-me-intact", "Unrelated option lost")

        parsed_sys = ET.fromstring(patched_sys_bytes.decode("utf-8"))
        require(parsed_sys.find("./Gamepad/enable").attrib["value"] == "true", "Gamepad/enable not injected")
        require(parsed_sys.find("./camera/fov").attrib["value"] == "48", "Steam Deck 16:10 FOV not updated to 48")
        require(parsed_sys.find("./camera/addCameraHeight").attrib["value"] == "2.5", "Sibling camera node lost")
        require(parsed_sys.find("./autologin/password").attrib["value"] == "do-not-touch", "Local login altered")

        res2 = apply_profile_to_target("steam-deck", tdir, aspect_mode="native", dry_run=False)
        require(res2["option_changed"] is False and res2["systemconfig_changed"] is False, "Second apply was not idempotent")
        require(opt_file.read_bytes() == patched_opt_bytes and sys_file.read_bytes() == patched_sys_bytes, "Bytes changed on idempotent re-run")

        apply_profile_to_target("legion-go", tdir, aspect_mode="safe-16x9", dry_run=False)
        parsed_opt_lg = ET.fromstring(opt_file.read_bytes()[2:].decode("utf-16le"))
        require(parsed_opt_lg.find("./Option/Resolution").attrib["value"] == "(2560, 1440 )", "Wrong Legion Go safe-16x9 resolution")

        # Verify rollback refuses to overwrite externally edited file unless force=True
        saved_applied_sys = sys_file.read_bytes()
        sys_file.write_bytes(saved_applied_sys + b"<!-- user-edit -->")
        conflict_blocked = False
        try:
            rollback_target(tdir, force=False)
        except ValueError:
            conflict_blocked = True
        require(conflict_blocked, "Rollback failed to refuse externally modified systemconfig.xml")
        sys_file.write_bytes(saved_applied_sys)

        rb = rollback_target(tdir)
        require(rb["rolled_back"] is True, "Rollback did not execute")
        require(opt_file.read_bytes() == orig_opt_bytes, "option.xml did not roll back byte-for-byte")
        require(sys_file.read_bytes() == orig_sys_bytes, "systemconfig.xml did not roll back byte-for-byte")

        # Verify InputCommandPad.template.xml matches real <commands><set index="1"><item><padKey> schema
        pad_root = ET.fromstring((CONFIG_DIR / "InputCommandPad.template.xml").read_text(encoding="utf-8"))
        require(pad_root.tag == "commands", "InputCommandPad.template.xml root must be <commands>")
        set1 = pad_root.find("./set[@index='1']")
        require(set1 is not None, "InputCommandPad.template.xml missing <set index='1'>")
        qs1 = set1.find("./item[@id='QuickSlot1']/padKey")
        require(qs1 is not None and qs1.attrib.get("value") == "PAD_L1+PAD_X", "InputCommandPad.template.xml QuickSlot1 padKey mismatch")

    print(
        "PASS: p5_build_console_overlay self-test verified 6 Steam Input VDF v3 templates, 6 console KritikaProfile XMLs, "
        "360-deg radial deadzone angle invariance (<1e-9 rad), Scaleform NewConstraints(1920,1080) & 4K DPI hotspot matrix, "
        "and 240+ KiB UTF-16LE option.xml + credential-preserving systemconfig.xml idempotent apply & byte-exact rollback."
    )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 5 S08 Console/Handheld Overlay & Chord Mapping Builder.")
    p.add_argument("--build-repo-assets", action="store_true", help="Generate/refresh config/p5-controller-profiles and kritika_test/profiles/console.")
    p.add_argument("--list-profiles", action="store_true", help="List all 6 supported hardware profiles.")
    p.add_argument("--apply", action="store_true", help="Apply a console/handheld profile to --target-dir.")
    p.add_argument("--rollback", action="store_true", help="Roll back p5 console changes in --target-dir.")
    p.add_argument("--profile", default="xbox-wireless", help="Hardware profile ID (e.g., xbox-wireless, dualsense-ps5, switch-pro, steam-deck, rog-ally, legion-go).")
    p.add_argument("--target-dir", default="", help="Target kritika_test client directory containing option.xml / systemconfig.xml.")
    p.add_argument("--aspect-mode", choices=("native", "safe-16x9", "safe-21x9"), default="native")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true", help="Allow --rollback to overwrite files edited after apply.")
    p.add_argument("--self-test", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.build_repo_assets:
        written = build_repo_assets()
        print(json.dumps({"built_files": len(written), "sha256": written}, ensure_ascii=False, indent=2))
        return 0
    if args.list_profiles:
        out = [
            {
                "id": p["id"],
                "display_name": p["display_name"],
                "console_profile_xml": f"kritika_test/profiles/console/{p['console_profile_xml']}",
                "steam_input_vdf": f"config/p5-controller-profiles/{p['vdf_filename']}",
            }
            for p in HARDWARE_PROFILES
        ]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.self_test:
        return run_self_test()
    if args.apply:
        require(bool(args.target_dir), "--target-dir is required with --apply")
        res = apply_profile_to_target(args.profile, Path(args.target_dir), aspect_mode=args.aspect_mode, dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.rollback:
        require(bool(args.target_dir), "--target-dir is required with --rollback")
        res = rollback_target(Path(args.target_dir), force=args.force)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    build_arg_parser().print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
