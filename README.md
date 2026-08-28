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

The tonemapped result (`camera_tonemapped.png`) is loaded back into Blender.

## Blender → wave_tracer mapping

| Blender | wave_tracer |
| --- | --- |
| Mesh object | `<shape type="ply">` (world transform applied, `1m` scale, flat normals) |
| Active camera | `<sensor type="perspective">` (vertical FOV + look-at transform) |
| Sun light | `<emitter type="directional">` |
| Spot light | `<emitter type="spot">` |
| Point / Area light | `<emitter type="point">` (Area is approximated as a point) |
| Material colour | `<bsdf type="diffuse">` with an RGB reflectance spectrum |

## Requirements

- Blender 4.0+
- A `wave_tracer` build (Linux / macOS / Windows). Note that wave_tracer needs
  its `data/` directory (FSD lookup tables and fonts) available from the working
  directory it is launched from.

## Limitations (current MVP)

- Materials map to a simple diffuse BSDF using the viewport material colour;
  textures, specular, transmission and roughness are not exported yet.
- Area lights are approximated as point emitters.
- Meshes are flat-shaded (face normals).

## License

This bridge is a thin front-end for
[wave_tracer](https://github.com/ssteinberg/wave_tracer), which is released under
the **CC Attribution-NonCommercial 4.0 International** license
(Copyright © Shlomi Steinberg).
