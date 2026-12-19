# Live daylight and wet weather for the authored street

In the existing offline HDR Workshop, enable **原创街景**, then choose
**运行昼夜时钟** or move **降雨与湿路** above zero. The original slider, lamps,
warm panes, depth, f/1.4 optics and fixed calibration remain available.
Weather and the running clock default off and require the authored street.
Rain can animate independently of the clock. Hidden and departing pages
stop animation; resuming does not advance a hidden elapsed interval.

The scene paints exponential fog transmission, Schlick-angle road reflectance,
and approximate spread of the scene's seven existing lamps onto the wet
foreground, with real HDR draws before lens processing. The generated rain and
reflections are scene-specific screen-space approximations, not physical
precipitation measurement, native SSR, retail map changes or a new landmark.
Existing photometry continues to mean the clear-sky authored model, not a
measurement of rainy lighting. The clock advances at 30 scene minutes per
second while enabled and active, only for easy local inspection.

The single smoke compares the actual browser readback with unchanged H122:
the initial fixed scene and manual dry route must be byte-identical, normal
rain/clock controls must change visible output, turning off rain must restore
the dry image, and a hidden document must hold its time and framebuffer.
This does not refresh source-bound formal GV receipts or verify Win11/D3D9.
