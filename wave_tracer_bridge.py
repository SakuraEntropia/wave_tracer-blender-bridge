# wave_tracer Blender bridge
#
# A Blender addon that exports the current scene to wave_tracer's XML scene
# format, runs the external renderer, and loads the result back into Blender.
#
# Install: Edit > Preferences > Add-ons > Install... select this file.
# Then set the wave_tracer executable path in Render Properties > wave_tracer.
#
# Requirements:
#   * Blender 4.x
#   * a wave_tracer build (macOS/Linux/Windows) — see https://github.com/ssteinberg/wave_tracer

bl_info = {
    "name": "wave_tracer bridge",
    "author": "wave_tracer bridge",
    "version": (0, 1, 0),
    "blender": (4, 0, 0),
    "location": "Render Properties > wave_tracer",
    "description": "Export the scene and render it with the external wave_tracer renderer",
    "category": "Render",
}

import math
import os
import subprocess
import tempfile
import shutil

import bpy
from mathutils import Vector


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def xml_escape(s):
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def fmt_quantity(v):
    """Format a value in metres as a wave_tracer quantity string (e.g. '1.5m')."""
    return "%.9gm" % v


def fmt_vec3(v):
    """Format a Vector as a comma-separated quantity list in metres."""
    return "%s, %s, %s" % (fmt_quantity(v.x), fmt_quantity(v.y), fmt_quantity(v.z))


def fmt_dir3(v):
    """Format a direction Vector as a plain comma-separated triple (unitless)."""
    return "%.6f, %.6f, %.6f" % (v.x, v.y, v.z)


def rgb_to_kelvin(r, g, b):
    """Very rough sRGB colour -> correlated colour temperature (Kelvin).

    Only meaningful for near-white colours; used to give Blender light colours
    a sensible blackbody temperature. Falls back to 6500K for saturated hues.
    """
    def chan(c):
        c = max(min(c, 1.0), 0.0)
        return c ** (1.0 / 2.2)

    r, g, b = chan(r), chan(g), chan(b)
    mx = max(r, g, b)
    mn = min(r, g, b)
    if mx - mn < 1e-3:
        return 6500.0
    # normalise so the largest channel is 1
    r, g, b = r / mx, g / mx, b / mx
    try:
        temp = 0.0
        # Tanner Helland approximation
        if r > 0.0:
            t = ((g - b) / r) * 1000.0
            temp = 4600.0 if t < 0.0 else (t * 0.0001) * 6.0 + 1.0
            if temp <= 0.0:
                temp = 1.0
            temp = 1.0 / temp * 1e6
        else:
            temp = 6500.0
        if not (1000.0 <= temp <= 40000.0):
            return 6500.0
        return temp
    except Exception:
        return 6500.0


# ---------------------------------------------------------------------------
# mesh -> PLY export
# ---------------------------------------------------------------------------

def write_ply(path, positions, faces):
    """Write an ASCII PLY with positions and triangle faces."""
    with open(path, "w") as f:
        f.write("ply\n")
        f.write("format ascii 1.0\n")
        f.write("comment exported by wave_tracer Blender bridge\n")
        f.write("element vertex %d\n" % len(positions))
        f.write("property float x\n")
        f.write("property float y\n")
        f.write("property float z\n")
        f.write("element face %d\n" % len(faces))
        f.write("property list uchar int vertex_indices\n")
        f.write("end_header\n")
        for p in positions:
            f.write("%.9g %.9g %.9g\n" % (p.x, p.y, p.z))
        for tri in faces:
            f.write("3 %d %d %d\n" % tri)


def export_mesh_to_ply(obj, depsgraph, ply_path):
    """Triangulate an object, apply its world transform, and write a PLY file.

    Returns the number of faces written.
    """
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        mw = obj.matrix_world
        positions = [mw @ v.co for v in mesh.vertices]
        faces = [tuple(lt.vertices[i] for i in range(3))
                 for lt in mesh.loop_triangles]
    finally:
        evaluated.to_mesh_clear()

    write_ply(ply_path, positions, faces)
    return len(faces)


# ---------------------------------------------------------------------------
# scene -> wave_tracer XML
# ---------------------------------------------------------------------------

def export_scene(context, scene_dir):
    """Export the Blender scene to ``scene_dir``.

    Returns the path to the generated ``scene.xml``.
    """
    scene = context.scene
    depsgraph = context.evaluated_depsgraph_get()

    # --- collect visible mesh objects --------------------------------------
    mesh_objs = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        if obj.hide_render or obj.hide_get():
            continue
        mesh_objs.append(obj)

    # --- collect unique materials ------------------------------------------
    materials = []
    for obj in mesh_objs:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is not None and mat not in materials:
                materials.append(mat)

    # --- write PLY files ----------------------------------------------------
    ply_files = {}   # obj -> relative path
    for i, obj in enumerate(mesh_objs):
        name = obj.name_full.replace(" ", "_")
        ply_name = "mesh_%03d_%s.ply" % (i, "".join(c for c in name if c.isalnum() or c in "-_"))
        ply_path = os.path.join(scene_dir, ply_name)
        export_mesh_to_ply(obj, depsgraph, ply_path)
        ply_files[obj] = ply_name

    # --- camera ------------------------------------------------------------
    cam = scene.camera
    if cam is None:
        raise RuntimeError("No active camera in the scene.")

    cam_mw = cam.matrix_world
    origin = cam_mw.translation
    forward = cam_mw.to_quaternion() @ Vector((0.0, 0.0, -1.0))
    up = cam_mw.to_quaternion() @ Vector((0.0, 1.0, 0.0))
    target = origin + forward * 1.0

    fov_deg = math.degrees(cam.data.angle)

    # --- lights ------------------------------------------------------------
    lights = []
    for obj in scene.objects:
        if obj.type != "LIGHT":
            continue
        if obj.hide_render:
            continue
        lights.append(obj)

    # --- build the XML ------------------------------------------------------
    res = getattr(scene, "wt_res", 1280)
    spp = getattr(scene, "wt_spp", 256)
    aspect = scene.render.resolution_y / max(scene.render.resolution_x, 1)
    film_h = max(1, int(round(res * aspect)))

    L = []
    L.append('<?xml version="1.0" encoding="utf-8"?>')
    L.append('')
    L.append('<scene version="0.1.0">')
    L.append('')
    L.append('    <default name="spp" value="%d"/>' % spp)
    L.append('    <default name="res" value="%d"/>' % res)
    L.append('')
    L.append('    <integrator type="plt_bdpt">')
    L.append('        <integer name="max_depth" value="16"/>')
    L.append('        <boolean name="russian_roulette" value="true"/>')
    L.append('        <boolean name="MIS" value="true"/>')
    L.append('        <boolean name="FSD" value="true"/>')
    L.append('    </integrator>')
    L.append('')

    # sensor
    L.append('    <sensor type="perspective" id="camera">')
    L.append('        <quantity name="fov" value="%.6f°"/>' % fov_deg)
    L.append('        <transform name="to_world">')
    L.append('            <lookat origin="%s" target="%s" up="%s"/>'
             % (fmt_vec3(origin), fmt_vec3(target), fmt_dir3(up)))
    L.append('        </transform>')
    L.append('        <integer name="samples" value="$spp"/>')
    L.append('        <film type="array">')
    L.append('            <integer name="width" value="$res"/>')
    L.append('            <integer name="height" value="$res*%d/%d"/>' % (film_h // math.gcd(film_h, res), res // math.gcd(film_h, res)))
    L.append('            <response type="RGB">')
    L.append('                <string name="colourspace" value="CIE"/>')
    L.append('                <string name="white_point" value="D55"/>')
    L.append('            </response>')
    L.append('        </film>')
    L.append('    </sensor>')
    L.append('')

    # materials
    mat_ids = {}
    for i, mat in enumerate(materials):
        mid = "mat_%d" % i
        mat_ids[mat] = mid
        col = list(mat.diffuse_color)[:3]
        r, g, b = (max(min(c, 1.0), 0.0) for c in col)
        L.append('    <bsdf type="twosided" id="%s">' % mid)
        L.append('        <bsdf type="diffuse">')
        L.append('            <spectrum name="reflectance" rgb="%.4f, %.4f, %.4f"/>' % (r, g, b))
        L.append('        </bsdf>')
        L.append('    </bsdf>')
    if materials:
        L.append('')

    # shapes
    for obj in mesh_objs:
        L.append('    <shape type="ply" id="%s">' % xml_escape(obj.name_full.replace(" ", "_")))
        L.append('        <path value="%s"/>' % xml_escape(ply_files[obj]))
        L.append('        <quantity name="scale" value="1m"/>')
        L.append('        <boolean name="face_normals" value="true"/>')
        if obj.material_slots and obj.material_slots[0].material in mat_ids:
            L.append('        <ref id="%s"/>' % mat_ids[obj.material_slots[0].material])
        else:
            L.append('        <bsdf type="diffuse">')
            L.append('            <spectrum name="reflectance" constant="0.5"/>')
            L.append('        </bsdf>')
        L.append('    </shape>')
    L.append('')

    # lights -> emitters
    for i, light in enumerate(lights):
        data = light.data
        energy = max(data.energy, 0.0)
        kelvin = rgb_to_kelvin(*list(data.color)[:3])
        lm = light.matrix_world
        loc = lm.translation

        if data.type == "SUN":
            # direction the sun shines along (-Z)
            direction = lm.to_quaternion() @ Vector((0.0, 0.0, -1.0))
            target = loc + direction * 1.0
            L.append('    <emitter type="directional">')
            L.append('        <transform name="to_world">')
            L.append('            <lookat origin="%s" target="%s" up="1, 0, 0"/>'
                     % (fmt_vec3(loc), fmt_vec3(target)))
            L.append('        </transform>')
            L.append('        <spectrum name="irradiance" blackbody="%.0fK">' % kelvin)
            L.append('            <float name="scale" value="%.6g"/>' % (energy * 1e-6))
            L.append('        </spectrum>')
            L.append('    </emitter>')
        elif data.type == "SPOT":
            direction = lm.to_quaternion() @ Vector((0.0, 0.0, -1.0))
            target = loc + direction * 1.0
            L.append('    <emitter type="spot">')
            L.append('        <transform name="to_world">')
            L.append('            <lookat origin="%s" target="%s" up="1, 0, 0"/>'
                     % (fmt_vec3(loc), fmt_vec3(target)))
            L.append('        </transform>')
            L.append('        <quantity name="beam_width" value="%.6g°"/>' % 0.5)
            L.append('        <quantity name="cutoff_angle" value="%.6g°"/>' % math.degrees(data.spot_size))
            L.append('        <spectrum name="radiant_intensity" blackbody="%.0fK">' % kelvin)
            L.append('            <float name="scale" value="%.6g"/>' % max(energy, 1e-4))
            L.append('        </spectrum>')
            L.append('    </emitter>')
        else:  # POINT, AREA -> point emitter (approximation)
            L.append('    <emitter type="point">')
            L.append('        <point name="position" x="%s" y="%s" z="%s"/>'
                     % (fmt_quantity(loc.x), fmt_quantity(loc.y), fmt_quantity(loc.z)))
            L.append('        <spectrum name="radiant_intensity" blackbody="%.0fK">' % kelvin)
            L.append('            <float name="scale" value="%.6g"/>' % max(energy, 1e-4))
            L.append('        </spectrum>')
            L.append('    </emitter>')

    L.append('')
    L.append('</scene>')

    xml_path = os.path.join(scene_dir, "scene.xml")
    with open(xml_path, "w") as f:
        f.write("\n".join(L) + "\n")

    return xml_path


# ---------------------------------------------------------------------------
# operators / UI
# ---------------------------------------------------------------------------

class WT_OT_render(bpy.types.Operator):
    bl_idname = "render.wave_tracer"
    bl_label = "Render with wave_tracer"
    bl_description = "Export the scene and render it with the external wave_tracer"

    def execute(self, context):
        scene = context.scene
        exe = scene.wt_executable
        if not exe or not os.path.exists(exe):
            self.report({"ERROR"}, "wave_tracer executable not found: %r" % exe)
            return {"CANCELLED"}

        out_dir = scene.wt_output or tempfile.mkdtemp(prefix="wave_tracer_")
        os.makedirs(out_dir, exist_ok=True)

        work_dir = tempfile.mkdtemp(prefix="wt_scene_")
        try:
            xml_path = export_scene(context, work_dir)
        except Exception as e:
            self.report({"ERROR"}, "Export failed: %s" % e)
            shutil.rmtree(work_dir, ignore_errors=True)
            return {"CANCELLED"}

        # wave_tracer resolves relative scene paths (data/, textures) from the
        # working directory; run from the scene dir so the exported scene works.
        cmd = [exe, "render", xml_path, "-o", out_dir]
        self.report({"INFO"}, "Running: %s" % " ".join(cmd))

        try:
            proc = subprocess.run(cmd, cwd=work_dir,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT,
                                  text=True)
        except Exception as e:
            self.report({"ERROR"}, "Failed to launch wave_tracer: %s" % e)
            return {"CANCELLED"}

        if proc.stdout:
            print(proc.stdout)

        # load the tonemapped result back into Blender
        png = os.path.join(out_dir, "camera_tonemapped.png")
        if os.path.exists(png):
            img = bpy.data.images.load(png)
            img.reload()
            img.name = "wave_tracer_camera"
            self.report({"INFO"}, "Rendered image: %s" % png)
        elif proc.returncode != 0:
            self.report({"ERROR"}, "wave_tracer failed (exit %d). See console." % proc.returncode)
            return {"CANCELLED"}
        else:
            self.report({"WARNING"}, "Render finished but no tonemapped PNG was written to %s" % out_dir)

        return {"FINISHED"}


class WT_PT_panel(bpy.types.Panel):
    bl_label = "wave_tracer"
    bl_idname = "RENDER_PT_wave_tracer"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        layout.prop(scene, "wt_executable")
        layout.prop(scene, "wt_output")
        row = layout.row(align=True)
        row.prop(scene, "wt_res")
        row.prop(scene, "wt_spp")

        layout.operator("render.wave_tracer", icon="RENDER_STILL")


def register():
    bpy.types.Scene.wt_executable = bpy.props.StringProperty(
        name="Executable",
        description="Path to the wave_tracer executable",
        subtype="FILE_PATH",
        default="",
    )
    bpy.types.Scene.wt_output = bpy.props.StringProperty(
        name="Output",
        description="Directory for rendered output (leave empty for a temp dir)",
        subtype="DIR_PATH",
        default="",
    )
    bpy.types.Scene.wt_res = bpy.props.IntProperty(
        name="Resolution", description="Render width in pixels",
        default=1280, min=64, max=8192,
    )
    bpy.types.Scene.wt_spp = bpy.props.IntProperty(
        name="SPP", description="Samples per pixel",
        default=256, min=1, max=100000,
    )

    bpy.utils.register_class(WT_OT_render)
    bpy.utils.register_class(WT_PT_panel)


def unregister():
    bpy.utils.unregister_class(WT_PT_panel)
    bpy.utils.unregister_class(WT_OT_render)

    del bpy.types.Scene.wt_executable
    del bpy.types.Scene.wt_output
    del bpy.types.Scene.wt_res
    del bpy.types.Scene.wt_spp


if __name__ == "__main__":
    register()
