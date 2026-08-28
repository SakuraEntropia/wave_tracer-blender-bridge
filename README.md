# wave_tracer Blender bridge

A Blender addon that bridges Blender to the external
[wave_tracer](https://github.com/ssteinberg/wave_tracer) renderer (a wave-optical
path tracer). It exports the current Blender scene to wave_tracer's XML scene
format, runs the external renderer, and loads the result back into Blender.

## Install

1. Download `wave_tracer_bridge.py`.
2. In Blender: **Edit → Preferences → Add-ons → Install…** and select the file.
3. Enable the *"wave_tracer bridge"* addon.
4. In **Render Properties → wave_tracer**, set the path to your `wave_tracer`
   executable.

## Usage

1. Build or download a `wave_tracer` binary (see the upstream repository).
2. Set the executable path and an output directory in the panel.
3. Choose resolution and samples per pixel.
4. Click **Render with wave_tracer**.

The addon exports the visible mesh objects, the active camera, and the scene
lights, then runs:

```
wave_tracer render scene.xml -o <output>
```

The tonemapped result (`camera_tonemapped.png`) is loaded back into Blender and
shown in the first available Image Editor.

## Blender → wave_tracer mapping

| Blender | wave_tracer |
| --- | --- |
| Mesh object | `<shape type="ply">` (world transform applied, `1m` scale, flat normals) |
| UV map | per-vertex `s`/`t` properties in the exported PLY |
| Active camera | `<sensor type="perspective">` (vertical FOV + look-at transform) |
| Sun light | `<emitter type="directional">` |
| Spot light | `<emitter type="spot">` |
| Point light | `<emitter type="point">` |
| Area light | an emissive quad `<shape type="ply">` + `<emitter type="area">` |
| Principled BSDF (transmission) | `<bsdf type="dielectric">` with `IOR` |
| Principled BSDF (metallic) | `<bsdf type="surface_spm">` with metal IOR + fractal roughness |
| Principled BSDF (base color) | `<bsdf type="diffuse">` with an RGB reflectance |
| Image texture on base color | `<texture type="bitmap">` (image exported next to the scene) |

## Requirements

- Blender 4.0+
- A `wave_tracer` build (Linux / macOS / Windows). Note that wave_tracer needs
  its `data/` directory (FSD lookup tables and fonts) available from the working
  directory it is launched from.

## Notes / limitations

- Material mapping is an approximation: a Principled BSDF becomes a pure
  dielectric (transmission), a rough metal (`surface_spm`), or a diffuse
  surface, chosen by the dominant property. Specular tint, sheen, coat, and
  normal maps are not exported.
- UVs are averaged per vertex, so UV seams can smear slightly.
- Meshes are flat-shaded (face normals).
- Light intensities are approximate (blackbody temperature derived from the
  light colour, scale derived from Energy). Tune a light's `Energy` in Blender
  if the result is too bright or too dark.

## License

This bridge is a thin front-end for
[wave_tracer](https://github.com/ssteinberg/wave_tracer), which is released under
the **CC Attribution-NonCommercial 4.0 International** license
(Copyright © Shlomi Steinberg).
