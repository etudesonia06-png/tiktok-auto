"""Exécuté PAR Blender (4.2 LTS ou plus récent) en mode sans écran :

    blender -b --factory-startup -P app/blender_scene.py -- spec.json dossier_images/

Construit un décor (stade de nuit avec vraie foule, studio parisien, rue de Paris), des personnages
articulés (squelette, paupières, sourcils, bouche à visèmes — voir blender_chars.py), joue la scène
(synchro labiale image par image, émotions, gestes, réactions des personnages qui écoutent),
place la caméra plan par plan avec un éclairage de cinéma (lumière principale, d'appoint et contre-jour)
et rend les images en vraie HD avec Cycles sur CPU (aucune carte graphique requise).
"""
import json
import math
import os
import random
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blender_chars as BC  # noqa: E402

ARGS = sys.argv[sys.argv.index("--") + 1:]
SPEC = json.load(open(ARGS[0], encoding="utf-8"))
OUT = ARGS[1].rstrip("/") + "/f_"
FPS = SPEC["fps"]
TOTAL = SPEC["total_frames"]
SETTING = SPEC.get("setting", "stadium")
rnd = random.Random(SPEC.get("seed", 7))


# ---------------------------------------------------------------- utilitaires
def srgb(hexcol: str):
    h = hexcol.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


_MATS = {}


def mat(color, rough=0.45, emission=0.0, coat=0.15):
    key = (tuple(round(c, 3) for c in color), rough, emission, coat)
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(f"m{len(_MATS)}")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    if "Coat Weight" in b.inputs:
        b.inputs["Coat Weight"].default_value = coat
    if emission:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emission
    _MATS[key] = m
    return m


def empty(name, loc=(0, 0, 0), parent=None):
    e = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(e)
    e.location = loc
    e.parent = parent
    return e


def _finish(o, loc, parent, material, rot=(0, 0, 0), scale=(1, 1, 1), smooth=True):
    if smooth:
        bpy.ops.object.shade_smooth()
    o.parent = parent
    o.location = loc
    o.rotation_euler = rot
    o.scale = scale
    if material is not None:
        o.data.materials.append(material)
    return o


def sphere(loc, r, color, parent, scale=(1, 1, 1), rough=0.45, seg=24, emission=0.0):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=(0, 0, 0), segments=seg, ring_count=seg // 2)
    return _finish(bpy.context.active_object, loc, parent, mat(color, rough, emission), scale=scale)


def cylinder(loc, r, depth, color, parent, rot=(0, 0, 0), bevel=True, verts=24, scale=(1, 1, 1), emission=0.0):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=depth, location=(0, 0, 0), vertices=verts)
    o = _finish(bpy.context.active_object, loc, parent, mat(color, emission=emission), rot=rot, scale=scale)
    if bevel:
        bev = o.modifiers.new("b", "BEVEL")
        bev.width, bev.segments = min(r * 0.6, depth * 0.3), 3
    return o


def cone(loc, r1, r2, depth, color, parent, rot=(0, 0, 0), emission=0.0, verts=24):
    bpy.ops.mesh.primitive_cone_add(radius1=r1, radius2=r2, depth=depth, location=(0, 0, 0), vertices=verts)
    return _finish(bpy.context.active_object, loc, parent, mat(color, emission=emission), rot=rot)


def torus(loc, R, r, color, parent, scale=(1, 1, 1), rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=r, location=(0, 0, 0),
                                     major_segments=40, minor_segments=12)
    return _finish(bpy.context.active_object, loc, parent, mat(color), scale=scale, rot=rot)


def box(loc, size, color, parent=None, rough=0.6, emission=0.0, material=None, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0))
    o = _finish(bpy.context.active_object, loc, parent, material or mat(color, rough, emission),
                scale=size, smooth=False)
    if bevel:
        b = o.modifiers.new("b", "BEVEL")
        b.width, b.segments = bevel, 2
    return o


def plane(loc, size, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0))
    return _finish(bpy.context.active_object, loc, None, material, rot=rot,
                   scale=(size[0], size[1], 1), smooth=False)


def rgba_inputs(node):
    """Entrées couleur A et B d'un nœud Mix (compatible Blender 4.x et 5.x)."""
    return [i for i in node.inputs if i.type == "RGBA"][:2]


def rgba_output(node):
    return next(o for o in node.outputs if o.type == "RGBA")



# ---------------------------------------------------------------- décors
def world(color, strength):
    w = bpy.data.worlds.new("w")
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (*color, 1)
    w.node_tree.nodes["Background"].inputs[1].default_value = strength
    bpy.context.scene.world = w


def light(kind, loc, energy, rot=(0, 0, 0), size=1.0, color=(1, 1, 1)):
    bpy.ops.object.light_add(type=kind, location=loc)
    L = bpy.context.active_object
    L.data.energy = energy
    L.data.color = color
    if kind == "AREA":
        L.data.size = size
    elif kind in ("POINT", "SPOT"):
        L.data.shadow_soft_size = size
    L.rotation_euler = rot
    return L


def striped(name, c1, c2, scale, axis="Y", rough=0.85):
    """Matériau à bandes (pelouse, parquet)."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    mul = nt.nodes.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.inputs[1].default_value = scale
    sin = nt.nodes.new("ShaderNodeMath"); sin.operation = "SINE"
    gt = nt.nodes.new("ShaderNodeMath"); gt.operation = "GREATER_THAN"; gt.inputs[1].default_value = 0
    mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"
    a, bb = rgba_inputs(mix)
    a.default_value, bb.default_value = (*c1, 1), (*c2, 1)
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    nt.links.new(sep.outputs[axis], mul.inputs[0])
    nt.links.new(mul.outputs[0], sin.inputs[0])
    nt.links.new(sin.outputs[0], gt.inputs[0])
    nt.links.new(gt.outputs[0], mix.inputs[0])
    nt.links.new(rgba_output(mix), b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = rough
    return m


def windows_material(name, wall, lit, scale=6.0, glow=1.2):
    """Façade avec fenêtres éclairées (texture briques détournée)."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.inputs["Color1"].default_value = (*lit, 1)
    br.inputs["Color2"].default_value = (0.02, 0.02, 0.04, 1)
    br.inputs["Mortar"].default_value = (*wall, 1)
    br.inputs["Scale"].default_value = scale
    br.inputs["Mortar Size"].default_value = 0.09
    br.inputs["Brick Width"].default_value = 0.45
    br.inputs["Row Height"].default_value = 0.5
    br.offset = 0.0
    inv = nt.nodes.new("ShaderNodeMath"); inv.operation = "SUBTRACT"; inv.inputs[0].default_value = 1.0
    em = nt.nodes.new("ShaderNodeMath"); em.operation = "MULTIPLY"; em.inputs[1].default_value = glow
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    nt.links.new(br.outputs["Color"], b.inputs["Emission Color"])
    nt.links.new(br.outputs["Fac"], inv.inputs[1])
    nt.links.new(inv.outputs[0], em.inputs[0])
    nt.links.new(em.outputs[0], b.inputs["Emission Strength"])
    b.inputs["Roughness"].default_value = 0.8
    return m


def eiffel(loc, s, parent=None):
    """Tour Eiffel stylisée, illuminée (silhouette dorée)."""
    gold = (1.0, 0.62, 0.18)
    root = empty("eiffel", loc, parent)
    root.scale = (s, s, s)
    for sx in (-1, 1):
        for sy in (-1, 1):
            cone((sx * 0.55, sy * 0.55, 0.9), 0.16, 0.05, 1.9, gold, root,
                 rot=(sy * 0.28, -sx * 0.28, 0), emission=3.0, verts=8)
    box((0, 0, 1.75), (1.25, 1.25, 0.12), gold, root, emission=3.0)
    cone((0, 0, 3.2), 0.42, 0.06, 2.9, gold, root, emission=3.0, verts=8)
    box((0, 0, 3.5), (0.55, 0.55, 0.08), gold, root, emission=3.0)
    cylinder((0, 0, 5.0), 0.04, 0.7, gold, root, emission=4.0, bevel=False, verts=8)
    sphere((0, 0, 5.4), 0.08, (1, 1, 0.9), root, emission=12.0, seg=10)
    return root



def build_apartment(accent):
    """Petit studio parisien le soir : parquet, mur, fenêtre sur la tour Eiffel, lit, bureau, lampe."""
    plane((0, 0, 0), (16, 16), striped("parquet", (0.32, 0.18, 0.08), (0.4, 0.24, 0.11), 3.2, axis="X", rough=0.5))
    wall = mat((0.78, 0.7, 0.6), 0.9)
    box((0, 3.0, 5.0), (16, 0.2, 10), None, material=wall)                              # mur du fond
    for sx in (-1, 1):
        box((sx * 6.5, 0, 5.0), (0.2, 12, 10), None, material=wall)                     # murs latéraux
    box((0, 2.88, 0.12), (16, 0.06, 0.24), (0.95, 0.95, 0.92))                          # plinthe
    # fenêtre : vue de nuit sur Paris
    sky = bpy.data.materials.new("night")
    sky.use_nodes = True
    nt = sky.node_tree
    b = nt.nodes["Principled BSDF"]
    grad = nt.nodes.new("ShaderNodeTexGradient")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0, 0, math.pi / 2)
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.55, 0.22, 0.28, 1)
    ramp.color_ramp.elements[1].color = (0.03, 0.05, 0.16, 1)
    nt.links.new(tc.outputs["Generated"], mp.inputs[0])
    nt.links.new(mp.outputs[0], grad.inputs[0])
    nt.links.new(grad.outputs["Fac"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Emission Color"])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    b.inputs["Emission Strength"].default_value = 1.5
    plane((-1.6, 2.86, 3.0), (3.2, 2.6), sky, rot=(math.pi / 2, 0, 0))
    roofs = windows_material("roofs", (0.08, 0.08, 0.12), (1.0, 0.78, 0.4), scale=14, glow=1.5)
    for i, (x, h) in enumerate(((-2.8, 0.7), (-2.0, 0.95), (-1.0, 0.6), (-0.3, 0.85))):
        box((x, 2.84, 1.7 + h / 2), (0.75, 0.02, h), None, material=roofs)
    eiffel((-1.2, 2.845, 1.75), 0.42).scale[1] = 0.02
    frame = mat((0.95, 0.95, 0.95), 0.4)
    for z in (1.7, 4.3):
        box((-1.6, 2.8, z), (3.4, 0.12, 0.12), None, material=frame)
    for x in (-3.3, -1.6, 0.1):
        box((x, 2.8, 3.0), (0.12, 0.12, 2.7), None, material=frame)
    # lit + bureau + lampe + étagère + affiches
    box((3.9, 1.6, 0.3), (2.4, 2.2, 0.6), (0.3, 0.2, 0.14), bevel=0.04)
    box((3.9, 1.6, 0.68), (2.3, 2.1, 0.2), srgb(accent), rough=0.9, bevel=0.06)
    box((3.9, 2.45, 0.9), (1.4, 0.4, 0.3), (0.95, 0.95, 0.95), rough=0.9, bevel=0.1)
    box((-4.6, 2.3, 0.75), (2.4, 1.0, 0.08), (0.45, 0.28, 0.14), bevel=0.02)
    for x in (-5.6, -3.6):
        box((x, 2.3, 0.37), (0.08, 0.9, 0.74), (0.3, 0.2, 0.1))
    box((-4.8, 2.45, 0.98), (0.6, 0.35, 0.4), (0.1, 0.1, 0.12), bevel=0.02)           # ordinateur
    box((-4.8, 2.25, 0.82), (0.55, 0.3, 0.04), (0.12, 0.12, 0.14))
    cylinder((-3.9, 2.5, 1.05), 0.03, 0.55, (0.15, 0.15, 0.15), None, bevel=False)
    cone((-3.9, 2.45, 1.38), 0.22, 0.1, 0.25, (1, 0.85, 0.5), None, emission=6.0)
    light("POINT", (-3.9, 2.2, 1.3), 120, size=0.3, color=(1, 0.75, 0.45))
    box((2.0, 2.82, 3.6), (2.2, 0.25, 0.08), (0.45, 0.28, 0.14))                       # étagère
    for i, cc in enumerate(((0.7, 0.1, 0.1), (0.1, 0.3, 0.6), (0.9, 0.7, 0.1), (0.1, 0.5, 0.3))):
        box((1.3 + i * 0.35, 2.82, 3.82), (0.18, 0.2, 0.36), cc)
    for x, cc in ((2.0, srgb(accent)), (4.5, (0.1, 0.45, 0.35))):
        box((x, 2.88, 2.4), (1.0, 0.04, 1.4), cc, emission=0.4)                         # affiches
    light("AREA", (-2.5, -4.5, 4.0), 1100, rot=(math.radians(60), 0, math.radians(-25)), size=4,
          color=(1, 0.88, 0.75))
    light("AREA", (-1.6, 2.3, 3.0), 250, rot=(math.radians(-90), 0, 0), size=3, color=(0.5, 0.6, 1.0))
    light("AREA", (3.5, -2.0, 3.5), 350, rot=(math.radians(55), 0, math.radians(35)), size=3, color=(1, 0.8, 0.6))
    world((0.02, 0.02, 0.04), 0.4)


def build_street():
    """Rue de Paris la nuit : deux rangées d'immeubles haussmanniens éclairés qui fuient vers
    la tour Eiffel illuminée, réverbères, bitume mouillé."""
    plane((0, 30, 0), (60, 120), mat((0.045, 0.045, 0.055), 0.3, coat=0.5))            # bitume mouillé
    walk = mat((0.3, 0.28, 0.26), 0.8)
    facade = windows_material("facade", (0.36, 0.3, 0.23), (1.0, 0.72, 0.35), scale=3.0, glow=2.0)
    roof = mat((0.16, 0.18, 0.22), 0.5)
    for side in (-1, 1):
        box((side * 5.2, 30, 0.08), (2.4, 120, 0.16), None, material=walk)             # trottoirs
        y = -6.0
        while y < 75:
            d = rnd.uniform(6, 9)
            h = rnd.uniform(11, 15)
            box((side * 8.6, y + d / 2, h / 2), (4.4, d - 0.2, h), None, material=facade)
            box((side * 8.4, y + d / 2, h + 0.8), (4.0, d - 0.4, 1.6), None, material=roof)  # toit en zinc
            y += d
        for y in (-2.0, 6.0, 14.0, 22.0, 34.0, 46.0):                                  # réverbères
            cylinder((side * 4.4, y, 2.0), 0.06, 4.0, (0.04, 0.05, 0.04), None, bevel=False)
            sphere((side * 4.4, y, 4.1), 0.2, (1, 0.85, 0.55), None, emission=10.0, seg=16)
            if y < 15:
                light("POINT", (side * 4.2, y, 3.9), 300, size=0.4, color=(1, 0.75, 0.45))
    eiffel((0, 95, 0), 10.0)
    light("AREA", (-2.5, -6, 4.5), 800, rot=(math.radians(62), 0, math.radians(-20)), size=5,
          color=(0.85, 0.9, 1.0))
    light("AREA", (0, 6, 3.5), 300, rot=(math.radians(-75), 0, 0), size=6, color=(1.0, 0.7, 0.45))
    world((0.025, 0.04, 0.12), 0.9)




def grass_material():
    """Pelouse : bandes de tonte + variations naturelles + léger relief."""
    m = bpy.data.materials.new("grass")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    mul = nt.nodes.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.inputs[1].default_value = 0.55
    sin = nt.nodes.new("ShaderNodeMath"); sin.operation = "SINE"
    gt = nt.nodes.new("ShaderNodeMath"); gt.operation = "GREATER_THAN"; gt.inputs[1].default_value = 0
    noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 3.0
    fine = nt.nodes.new("ShaderNodeTexNoise"); fine.inputs["Scale"].default_value = 180.0
    mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"
    a, bb = rgba_inputs(mix)
    a.default_value, bb.default_value = (0.012, 0.075, 0.006, 1), (0.022, 0.12, 0.01, 1)
    mix2 = nt.nodes.new("ShaderNodeMix"); mix2.data_type = "RGBA"
    mix2.inputs[0].default_value = 0.25
    a2, b2 = rgba_inputs(mix2)
    b2.default_value = (0.03, 0.09, 0.008, 1)
    bump = nt.nodes.new("ShaderNodeBump"); bump.inputs["Strength"].default_value = 0.25
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    nt.links.new(sep.outputs["Y"], mul.inputs[0])
    nt.links.new(mul.outputs[0], sin.inputs[0])
    nt.links.new(sin.outputs[0], gt.inputs[0])
    nt.links.new(gt.outputs[0], mix.inputs[0])
    nt.links.new(rgba_output(mix), a2)
    nt.links.new(noise.outputs["Fac"], mix2.inputs[0])
    nt.links.new(rgba_output(mix2), b.inputs["Base Color"])
    nt.links.new(fine.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    b.inputs["Roughness"].default_value = 0.92
    return m


def fan_mesh():
    """Petit supporter très simple (corps + tête) pour la foule, instancié des milliers de fois."""
    m = bpy.data.materials.new("fans")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    info = nt.nodes.new("ShaderNodeObjectInfo")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    cols = SPEC.get("crowd_colors") or ["#c1272d", "#006233", "#ffffff"]
    palette = [srgb(h) for h in cols] + [(0.75, 0.75, 0.75), (0.05, 0.05, 0.06), srgb(cols[0])]
    while len(ramp.color_ramp.elements) < len(palette):
        ramp.color_ramp.elements.new(0.5)
    for i, (el, cc) in enumerate(zip(ramp.color_ramp.elements, palette)):
        el.position = i / len(palette)
        el.color = (*cc, 1)
    nt.links.new(info.outputs["Random"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.8
    skin = mat((0.6, 0.4, 0.28), 0.6)
    me = bpy.data.meshes.new("fan")
    verts, faces = [], []

    def blob(cx, cz, rx, rz, seg=8, rings=5):
        base = len(verts)
        for i in range(rings + 1):
            th = math.pi * i / rings
            for j in range(seg):
                ph = 2 * math.pi * j / seg
                verts.append((cx + rx * math.sin(th) * math.cos(ph), rx * 0.8 * math.sin(th) * math.sin(ph),
                              cz + rz * math.cos(th)))
        start = len(faces)
        for i in range(rings):
            for j in range(seg):
                a = base + i * seg + j
                bq = base + i * seg + (j + 1) % seg
                faces.append((a, bq, bq + seg, a + seg))
        return start, len(faces)

    body = blob(0, 0.45, 0.22, 0.45)
    head = blob(0, 1.02, 0.13, 0.15)
    me.from_pydata(verts, [], faces)
    me.materials.append(m)
    me.materials.append(skin)
    for i in range(head[0], head[1]):
        me.polygons[i].material_index = 1
    for p in me.polygons:
        p.use_smooth = True
    o = bpy.data.objects.new("fan", me)
    bpy.context.collection.objects.link(o)
    return o


def crowd(fan, groups=4):
    """Tribunes en gradins avec des milliers de supporters (instances). Renvoie les groupes (pour les faire
    sauter pendant la célébration)."""
    concrete = mat((0.18, 0.18, 0.2), 0.85)
    grp = [[] for _ in range(groups)]
    for k in range(16):
        r = 30 + k * 1.15
        z = 1.2 + k * 0.85
        bpy.ops.mesh.primitive_cylinder_add(vertices=128, radius=r + 0.5, depth=0.85, location=(0, 0, z - 0.45),
                                            end_fill_type="NOTHING")
        step = bpy.context.active_object
        step.data.materials.append(concrete)
        n = int(2 * math.pi * r / 0.62)
        for i in range(n):
            a = 2 * math.pi * i / n
            if math.sin(a) < -0.35:  # pas de public derrière la caméra
                continue
            jitter = rnd.uniform(-0.08, 0.08)
            grp[(i + k) % groups].append((math.cos(a + jitter / r) * r, math.sin(a + jitter / r) * r, z))
    holders = []
    for gi, pts in enumerate(grp):
        me = bpy.data.meshes.new(f"seats{gi}")
        me.from_pydata(pts, [], [])
        h = bpy.data.objects.new(f"seats{gi}", me)
        bpy.context.collection.objects.link(h)
        h.instance_type = "VERTS"
        child = fan.copy()
        bpy.context.collection.objects.link(child)
        child.parent = h
        child.location = (0, 0, 0)
        holders.append(h)
    fan.hide_render = True
    fan.hide_viewport = True
    return holders


def build_stadium(home_colors):
    plane((0, 20, 0), (140, 140), grass_material())
    white = mat((0.85, 0.85, 0.85), 0.7)
    torus((0, 14, 0.012), 6.0, 0.06, (0.85, 0.85, 0.85), None, scale=(1, 1, 0.05))      # rond central
    box((0, 14, 0.01), (60, 0.12, 0.02), None, material=white)                         # ligne médiane
    box((0, -6, 0.01), (60, 0.12, 0.02), None, material=white)
    # but au fond avec filet
    for sx in (-1, 1):
        cylinder((sx * 3.66, 26, 1.22), 0.07, 2.44, (0.95, 0.95, 0.95), None, bevel=False)
    cylinder((0, 26, 2.44), 0.07, 7.4, (0.95, 0.95, 0.95), None, rot=(0, math.pi / 2, 0), bevel=False)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=14, size=1, location=(0, 27.2, 1.25))
    net = bpy.context.active_object
    net.scale = (7.4, 2.5, 1)
    net.rotation_euler = (math.radians(80), 0, 0)
    wf = net.modifiers.new("wf", "WIREFRAME")
    wf.thickness = 0.015
    net.data.materials.append(mat((0.9, 0.9, 0.9), 0.6))
    # panneaux LED
    for i, x in enumerate(range(-27, 28, 6)):
        col = srgb(home_colors[i % len(home_colors)])
        box((x, 20, 0.5), (5.9, 0.2, 0.9), col, emission=3.0)
    # tribunes et foule
    holders = crowd(fan_mesh())
    # toit et projecteurs
    for x in (-24, 24):
        box((x, 30, 22), (8, 1.2, 1.6), (1, 0.98, 0.92), emission=25.0)
        light("AREA", (x * 0.8, 8, 20), 14000, rot=(math.radians(40), math.radians(-35 if x > 0 else 35), 0), size=8)
    box((0, 36, 25), (90, 6, 0.6), (0.1, 0.1, 0.12))
    world((0.012, 0.02, 0.06), 1.0)
    return holders


def build_set(colors):
    if SETTING == "apartment":
        build_apartment(colors[0])
        return [], ((1, 0.85, 0.7), (0.6, 0.7, 1.0))
    if SETTING == "street":
        build_street()
        return [], ((0.85, 0.9, 1.0), (1.0, 0.6, 0.35))
    return build_stadium(colors), ((1, 0.95, 0.88), (0.65, 0.78, 1.0))


def light_rig(key_col, rim_col, spread):
    """Éclairage « cinéma » des personnages : lumière principale douce, lumière d'appoint, contre-jour."""
    tgt = empty("light_target", (0, 0, 1.6))

    def aim(L):
        c = L.constraints.new("TRACK_TO")
        c.target, c.track_axis, c.up_axis = tgt, "TRACK_NEGATIVE_Z", "UP_Y"
        return L
    aim(light("AREA", (-3.2 - spread * 0.3, -4.5, 4.2), 1900, size=3.5, color=key_col))      # principale
    aim(light("AREA", (3.8 + spread * 0.3, -3.5, 2.2), 220, size=5.0, color=(0.85, 0.9, 1.0)))  # appoint
    aim(light("AREA", (1.5, 4.0, 4.5), 1600, size=3.0, color=rim_col))                      # contre-jour
    aim(light("AREA", (-2.0, 3.5, 3.0), 700, size=2.5, color=rim_col))


# ---------------------------------------------------------------- rendu
def setup_render():
    s = bpy.context.scene
    eng = SPEC.get("engine", "CYCLES")
    if eng == "EEVEE":
        ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
        s.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in ids else "BLENDER_EEVEE"
        s.eevee.taa_render_samples = SPEC.get("samples", 32)
    else:
        s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = SPEC.get("samples", 16)
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_threshold = SPEC.get("noise", 0.05)
    s.cycles.use_denoising = True
    for attr, val in (("denoiser", "OPENIMAGEDENOISE"), ("denoising_prefilter", "ACCURATE"),
                      ("denoising_input_passes", "RGB_ALBEDO_NORMAL"), ("denoising_quality", "HIGH")):
        try:
            setattr(s.cycles, attr, val)
        except Exception:
            pass
    s.cycles.max_bounces = 4
    s.cycles.diffuse_bounces = 2
    s.cycles.glossy_bounces = 2
    s.cycles.transmission_bounces = 2
    s.cycles.caustics_reflective = False
    s.cycles.caustics_refractive = False
    s.cycles.transparent_max_bounces = 4
    s.cycles.blur_glossy = 1.0
    s.render.use_motion_blur = bool(SPEC.get("motion_blur", True))
    s.render.motion_blur_shutter = 0.45
    s.render.use_persistent_data = True
    s.render.resolution_x, s.render.resolution_y = SPEC["width"], SPEC["height"]
    s.render.resolution_percentage = 100
    s.render.fps = FPS
    s.render.image_settings.file_format = "JPEG"
    s.render.image_settings.quality = 95
    s.render.filepath = OUT
    s.frame_start = SPEC.get("frame_start", 1)
    s.frame_end = min(SPEC.get("frame_end", TOTAL), TOTAL)
    for vt in ("AgX", "Filmic"):
        try:
            s.view_settings.view_transform = vt
            break
        except Exception:
            continue
    for look in ("AgX - Punchy", "AgX - Medium High Contrast", "None"):
        try:
            s.view_settings.look = look
            break
        except Exception:
            continue
    s.view_settings.exposure = SPEC.get("exposure", 0.0)


def key(obj, path, idx, value, frame):
    getattr(obj, path)[idx] = value
    obj.keyframe_insert(path, index=idx, frame=frame)


def smooth(prev, target, k):
    return prev + (target - prev) * k


def ease(u):
    return u * u * (3 - 2 * u)


# émotions : sourire, moue, hauteur et inclinaison des sourcils (+ = intérieur relevé), paupière haute
# (plus négatif = plus ouvert), paupière basse (plus petit = regard plissé), inclinaison de tête, bouche ouverte
EMO = {
    "neutre":   dict(smile=0.2, frown=0.0, bh=0.0, bt=0.0, up=-0.62, low=1.0, tilt=0.0, gape=0.0),
    "joie":     dict(smile=1.0, frown=0.0, bh=0.025, bt=0.12, up=-0.55, low=0.55, tilt=0.08, gape=0.15),
    "rire":     dict(smile=1.0, frown=0.0, bh=0.03, bt=0.2, up=-0.3, low=0.35, tilt=0.12, gape=0.45),
    "colere":   dict(smile=0.0, frown=0.6, bh=-0.03, bt=-0.45, up=-0.35, low=0.75, tilt=-0.03, gape=0.05),
    "surprise": dict(smile=0.0, frown=0.0, bh=0.075, bt=0.15, up=-1.05, low=1.15, tilt=0.0, gape=0.55),
    "triste":   dict(smile=0.0, frown=0.75, bh=0.01, bt=0.45, up=-0.3, low=1.0, tilt=-0.1, gape=0.0),
    "malice":   dict(smile=0.65, frown=0.0, bh=-0.01, bt=-0.15, up=-0.38, low=0.6, tilt=0.1, gape=0.0),
    "gene":     dict(smile=0.25, frown=0.25, bh=0.02, bt=0.3, up=-0.45, low=0.85, tilt=-0.08, gape=0.0),
    "fier":     dict(smile=0.7, frown=0.0, bh=0.02, bt=-0.05, up=-0.45, low=0.7, tilt=-0.1, gape=0.0),
}

# gestes : rotations (x, y, z) du bras et de l'avant-bras, côté gauche (le côté droit est symétrique)
# x < 0 = vers l'avant, y < 0 = s'écarte du corps (côté gauche)
POSES = {
    "repos":      {"ua": (0.05, -0.12, 0.0), "fa": (-0.25, 0.0, 0.0)},
    "explique":   {"ua": (-0.45, -0.3, 0.1), "fa": (-1.25, 0.0, 0.25)},
    "pointe":     {"ua": (-1.45, -0.15, 0.0), "fa": (-0.1, 0.0, 0.0)},
    "bras_leves": {"ua": (-0.2, -2.55, 0.0), "fa": (0.0, -0.35, 0.0)},
    "haussement": {"ua": (-0.25, -0.45, 0.0), "fa": (-1.35, -0.6, 0.0)},
    "facepalm":   {"ua": (-1.25, 0.45, 0.0), "fa": (-2.2, 0.0, 0.0)},
    "croise":     {"ua": (-0.55, 0.3, 0.0), "fa": (-1.45, 0.0, 1.1)},
    "poing":      {"ua": (-0.4, -0.5, 0.0), "fa": (-2.0, 0.0, 0.0)},
}
ONE_ARM = {"pointe", "facepalm", "poing"}


def anim_character(cid, A, actors, frames_info):
    P = A["parts"]
    rig, head, mo = P["rig"], P["head"], P["mouth"]
    x0 = A["x"]
    kb = mo.data.shape_keys.key_blocks
    vis = SPEC.get("visemes", {}).get(cid)
    env = SPEC.get("envelopes", {}).get(cid, [0.0] * TOTAL)
    speaker_at, emo_at, rea_at, ges_at = frames_info
    cheer = set(SPEC.get("cheer_frames", []))
    emph = SPEC.get("emphasis", [])
    ph = rnd.random() * 6.28
    side = rnd.choice((1, -1))  # bras qui fait les gestes « à un bras »
    st = {k: 0.0 for k in ("open", "wide", "round", "smile", "frown", "bh", "bt", "up", "low", "tilt",
                           "turn", "hturn", "look", "lookz", "lean", "gape")}
    st["up"], st["low"] = -0.62, 1.0
    pose = {k: [0.0, 0.0, 0.0] for k in ("uaL", "faL", "uaR", "faR")}
    next_blink = rnd.randint(int(FPS * 0.8), int(FPS * 2.5))
    blink_len = max(3, int(FPS * 0.16))
    f0, f1 = SPEC.get("anim_start", 0), SPEC.get("anim_end", TOTAL)
    for f in range(f0, f1):
        fr = f + 1
        t = f / FPS
        sp = speaker_at[f] if f < len(speaker_at) else ""
        talking = sp == cid
        excited = f in cheer
        amp = env[f] if f < len(env) else 0.0
        emo = EMO.get((emo_at[f] if talking else rea_at[f]) or "neutre", EMO["neutre"])
        if excited:
            emo = EMO["rire"]
        # ---- bouche : visème du moment (ou enveloppe si absent) + émotion
        if talking and vis and f < len(vis):
            op, wi, ro = BC.VISEMES.get(vis[f], (0, 0, 0))
        elif talking:
            op, wi, ro = min(1.0, amp * 1.1), 0.25 * amp, 0.3 * max(0.0, math.sin(t * 9 + ph))
        else:
            op, wi, ro = 0.0, 0.0, 0.0
        if not talking:
            op = emo["gape"] * 0.6
        if excited:
            op = max(op, 0.7)
        k = 0.6 if talking else 0.25
        st["open"] = smooth(st["open"], op, k)
        st["wide"] = smooth(st["wide"], wi, k)
        st["round"] = smooth(st["round"], ro, k)
        st["smile"] = smooth(st["smile"], emo["smile"], 0.12)
        st["frown"] = smooth(st["frown"], emo["frown"], 0.12)
        for name in BC.MOUTH_KEYS:
            kb[name].value = max(0.0, min(1.2, st[name]))
            kb[name].keyframe_insert("value", frame=fr)
        # ---- sourcils
        hot = talking and any(0 <= f - e0 < FPS * 1.0 for e0 in emph)
        bh = emo["bh"] + (0.03 if hot else 0.0) + (0.012 * amp if talking else 0.0)
        st["bh"] = smooth(st["bh"], bh, 0.25)
        st["bt"] = smooth(st["bt"], emo["bt"], 0.15)
        for bp, sx in P["brows"]:
            key(bp, "delta_location", 2, st["bh"], fr)
            key(bp, "rotation_euler", 1, sx * st["bt"], fr)
        # ---- paupières : clignements + émotion
        st["up"] = smooth(st["up"], emo["up"], 0.2)
        st["low"] = smooth(st["low"], emo["low"], 0.2)
        blinking = next_blink <= f < next_blink + blink_len
        if f >= next_blink + blink_len:
            next_blink = f + rnd.randint(int(FPS * 2.0), int(FPS * 5.0))
        if blinking:
            u = (f - next_blink) / blink_len
            c = math.sin(u * math.pi)
            up, low = st["up"] + (1.45 - st["up"]) * c, st["low"] + (0.75 - st["low"]) * c
        else:
            up, low = st["up"], st["low"]
        for lp in P["lids_up"]:
            key(lp, "rotation_euler", 0, up, fr)
        for lp in P["lids_low"]:
            key(lp, "rotation_euler", 0, low, fr)
        # ---- regard et orientation (celui qui écoute se tourne vers celui qui parle)
        if talking or sp not in actors:
            tgt_turn, tgt_look = -x0 * 0.1, 0.0
        else:
            dx = actors[sp]["x"] - x0
            tgt_turn = max(-0.6, min(0.6, 0.34 * dx))
            tgt_look = max(-0.35, min(0.35, 0.22 * dx))
        if excited:
            tgt_turn = -x0 * 0.05
        st["turn"] = smooth(st["turn"], tgt_turn, 0.08)
        st["hturn"] = smooth(st["hturn"], tgt_turn * 0.5, 0.15)
        saccade = 0.05 * math.sin(t * 0.7 + ph) + (0.04 if (int(t * 1.3 + ph) % 3 == 0) else 0.0)
        st["look"] = smooth(st["look"], tgt_look + (saccade if not talking else saccade * 0.4), 0.5)
        key(A["root"], "rotation_euler", 2, st["turn"], fr)
        for e in P["eyes"]:
            key(e, "rotation_euler", 2, st["look"], fr)
        # ---- corps : respiration, rebond, saut de joie
        bounce = (0.12 * abs(math.sin(t * math.pi * 2.2 + ph))) if excited else 0.0
        key(A["root"], "location", 2, bounce, fr)
        st["lean"] = smooth(st["lean"], (0.08 + 0.06 * amp) if talking else (-0.02 if emo is EMO["surprise"] else 0.0),
                            0.1)
        breath = 0.018 * math.sin(t * 2 * math.pi * 0.25 + ph)
        BC.set_bone(rig, "spine", BC.rot(x=st["lean"] + breath, z=0.04 * math.sin(t * 0.6 + ph)), fr)
        BC.set_bone(rig, "hips", BC.rot(z=0.03 * math.sin(t * 0.45 + ph)), fr)
        # ---- tête : hochements quand il parle, petits acquiescements quand il écoute
        nod = (0.12 * amp + 0.03 * math.sin(t * 5 + ph)) if talking else 0.05 * max(0.0, math.sin(t * 2.1 + ph)) ** 6
        st["tilt"] = smooth(st["tilt"], emo["tilt"], 0.1)
        BC.set_bone(rig, "neck", BC.rot(x=nod - 0.04, y=st["tilt"] + 0.04 * math.sin(t * 0.8 + ph),
                                        z=st["hturn"] + 0.05 * math.sin(t * 0.55 + ph)), fr)
        # ---- bras : geste de la scène (orateur), réaction (auditeur), célébration
        g = "bras_leves" if excited else ((ges_at[f] or "explique") if talking else (
            {"colere": "croise", "gene": "facepalm", "joie": "repos", "rire": "poing", "triste": "repos"}.get(
                rea_at[f] or "", "repos")))
        if g not in POSES:
            g = "explique" if talking else "repos"
        for s, sd in ((1, "L"), (-1, "R")):
            pz = POSES[g] if (g not in ONE_ARM or s == side) else POSES["repos" if not talking else "explique"]
            if g in ONE_ARM and s != side and not talking:
                pz = POSES["repos"]
            wob = (0.18 * math.sin(t * 3.1 + ph + s) * (0.5 + amp)) if (talking and g == "explique") else 0.0
            if excited:
                wob = 0.25 * math.sin(t * 8 + ph + s)
            ua = [pz["ua"][0] + wob * 0.5, pz["ua"][1], pz["ua"][2]]
            fa = [pz["fa"][0] + wob, pz["fa"][1], pz["fa"][2]]
            for i in range(3):
                pose["ua" + sd][i] = smooth(pose["ua" + sd][i], ua[i], 0.14)
                pose["fa" + sd][i] = smooth(pose["fa" + sd][i], fa[i], 0.16)
            u, v = pose["ua" + sd], pose["fa" + sd]
            BC.set_bone(rig, f"upper_arm.{sd}", BC.rot(u[0], s * u[1], s * u[2]), fr)
            BC.set_bone(rig, f"forearm.{sd}", BC.rot(v[0], s * v[1], s * v[2]), fr)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    setup_render()
    cast = SPEC["cast"]
    colors = SPEC.get("crowd_colors") or ["#c1272d", "#006233", "#ffffff"]
    holders, (key_col, rim_col) = build_set(colors)

    actors = {}
    n = len(cast)
    gap = 1.55
    for i, c in enumerate(cast):
        x = (i - (n - 1) / 2) * gap
        y = 0.3 * abs(i - (n - 1) / 2)
        root = BC.empty(c["id"], (x, y, 0))
        k = c.get("height", 1.0)
        root.scale = (k, k, k)
        c["_srgb"] = srgb
        parts = BC.build_person(c, root)
        actors[c["id"]] = {"root": root, "x": x, "y": y, "head_z": 1.84 * k, "parts": parts}
    light_rig(key_col, rim_col, (n - 1) * gap)

    T = TOTAL
    info = (SPEC.get("speaker_at", [""] * T), SPEC.get("emotion_at", [""] * T),
            SPEC.get("reaction_at", [""] * T), SPEC.get("gesture_at", [""] * T))
    for cid, A in actors.items():
        anim_character(cid, A, actors, info)

    # la foule saute pendant la célébration et ondule doucement le reste du temps
    cheer = set(SPEC.get("cheer_frames", []))
    for gi, h in enumerate(holders):
        for f in range(SPEC.get("anim_start", 0), SPEC.get("anim_end", T), 2):
            t = f / FPS
            amp = 0.35 if f in cheer else 0.04
            key(h, "location", 2, amp * abs(math.sin(t * 6.5 + gi * 1.3)), f + 1)

    # ---------- caméra plan par plan (mouvements doux, léger effet caméra à l'épaule)
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = 40
    cam_data.sensor_width = 36
    cam_data.dof.use_dof = True
    cam = bpy.data.objects.new("cam", cam_data)
    bpy.context.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    target = BC.empty("cam_target")
    tr = cam.constraints.new("TRACK_TO")
    tr.target, tr.track_axis, tr.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"
    cam_data.dof.focus_object = target
    spread = (n - 1) * gap

    def pos(cid):
        A = actors.get(cid)
        return (A["x"], A["y"], A["head_z"]) if A else (0.0, 0.0, 1.8)

    def framing(shot):
        kind = shot["type"]
        sx, sy, hz = pos(shot["speaker"])
        lx, ly, lz = pos(shot.get("listener", shot["speaker"]))
        side = 1 if lx >= sx else -1
        if kind == "wide_push":
            return (((0, 0, 1.45), (0, -(6.8 + spread), 1.9)), ((0, 0, 1.5), (0, -(4.6 + spread * 0.8), 1.55)))
        if kind == "wide":
            return (((0, 0, 1.4), (0, -(5.4 + spread * 0.9), 1.6)), ((0, 0, 1.45), (0, -(5.0 + spread * 0.9), 1.6)))
        if kind == "medium":
            return (((sx, sy, hz - 0.35), (sx * 0.85, -3.6, hz - 0.05)), ((sx, sy, hz - 0.3), (sx * 0.85, -3.2, hz)))
        if kind == "low":
            return (((sx, sy, hz - 0.05), (sx * 0.9 - side * 0.4, -2.7, 0.85)),
                    ((sx, sy, hz), (sx * 0.9 - side * 0.55, -2.45, 0.9)))
        if kind == "over":
            return (((sx, sy, hz - 0.1), (sx + side * 1.6, -2.5, hz + 0.1)),
                    ((sx, sy, hz - 0.08), (sx + side * 1.4, -2.3, hz + 0.08)))
        if kind == "reaction":
            return (((lx, ly, lz - 0.08), (lx * 0.85, -2.6, lz)), ((lx, ly, lz - 0.06), (lx * 0.85, -2.3, lz)))
        if kind == "two":
            mx = (sx + lx) / 2
            d = abs(sx - lx)
            return (((mx, 0, 1.6), (mx, -(3.3 + d * 0.9), 1.85)), ((mx, 0, 1.6), (mx, -(3.0 + d * 0.9), 1.82)))
        return (((sx, sy, hz - 0.08), (sx * 0.85, -2.7, hz + 0.05)), ((sx, sy, hz - 0.06), (sx * 0.85, -2.35, hz + 0.05)))

    a0, a1 = SPEC.get("anim_start", 0), SPEC.get("anim_end", T)
    for shot in SPEC["shots"]:
        s0, s1 = shot["start"], max(shot["end"], shot["start"])
        if s1 < a0 - 1 or s0 > a1:
            continue
        (t0, c0), (t1, c1) = framing(shot)
        L = max(1, s1 - s0)
        cam_data.dof.aperture_fstop = 5.6 if shot["type"] in ("wide", "wide_push", "two") else 2.8
        for fr in (s0 + 1, s1 + 1):
            cam_data.dof.keyframe_insert("aperture_fstop", frame=fr)
        for f in range(max(s0, a0 - 1), min(s1, a1) + 1):
            u = ease((f - s0) / L)
            tt = f / FPS
            shake = (0.01 * math.sin(tt * 1.7) + 0.004 * math.sin(tt * 4.3),
                     0.006 * math.sin(tt * 1.1 + 1.0),
                     0.008 * math.sin(tt * 2.3 + 2.0))
            for i in range(3):
                key(target, "location", i, t0[i] + (t1[i] - t0[i]) * u, f + 1)
                key(cam, "location", i, c0[i] + (c1[i] - c0[i]) * u + shake[i], f + 1)
    # coupe franche entre les plans : interpolation constante sur la caméra
    for ob in (cam, target):
        if ob.animation_data and ob.animation_data.action:
            for fc in _fcurves(ob.animation_data.action):
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"

    if SPEC.get("save_blend"):
        bpy.ops.wm.save_as_mainfile(filepath=SPEC["save_blend"])
    if SPEC.get("preview_frames"):
        for fr in SPEC["preview_frames"]:
            bpy.context.scene.frame_set(fr)
            bpy.context.scene.render.filepath = f"{OUT}preview_{fr:04d}"
            bpy.ops.render.render(write_still=True)
    else:
        bpy.ops.render.render(animation=True)


def _fcurves(action):
    """Courbes d'animation d'une action (Blender 4.x : action.fcurves ; 5.x : calques/canaux)."""
    if hasattr(action, "fcurves") and action.fcurves is not None:
        try:
            return list(action.fcurves)
        except Exception:
            pass
    out = []
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                out.extend(bag.fcurves)
    return out


main()
