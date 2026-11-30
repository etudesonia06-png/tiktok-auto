"""Scène Blender du « studio 3D » : 3 personnages articulés dans un stade de nuit.

Lancé par : blender -b --factory-startup -noaudio -P studio_scene.py -- spec.json dossier_images
Le fichier spec.json (préparé par studio3d.py) contient, image par image : ouverture et largeur de bouche
(visèmes), émotion de chaque personnage, actions (saut, chute, danse…), qui parle, et les plans de caméra.
Le même script est lancé sur plusieurs machines : chacune rend sa tranche d'images (frame_start/frame_end).
"""
import json
import math
import random
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
SPEC = json.load(open(argv[0], encoding="utf-8"))
OUT = argv[1].rstrip("/") + "/f_"
FPS = SPEC["fps"]
TOTAL = SPEC["total_frames"]
rnd = random.Random(SPEC.get("seed", 7))


# ============================================================== matériaux et formes
def srgb(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


_MATS = {}


def mat(color, rough=0.5, sss=0.0, sheen=0.0, emit=0.0, metal=0.0, coat=0.0, name=None):
    key = (tuple(round(c, 3) for c in color), rough, sss, sheen, emit, metal, coat, name)
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(name or "m")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    for k, v in (("Subsurface Weight", sss), ("Sheen Weight", sheen), ("Coat Weight", coat)):
        if k in b.inputs:
            b.inputs[k].default_value = v
    if sss and "Subsurface Radius" in b.inputs:
        b.inputs["Subsurface Radius"].default_value = (0.9, 0.35, 0.2)
        if "Subsurface Scale" in b.inputs:
            b.inputs["Subsurface Scale"].default_value = 0.03
    if emit:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emit
    _MATS[key] = m
    return m


def link(obj):
    bpy.context.collection.objects.link(obj)
    return obj


def empty(name, loc=(0, 0, 0), parent=None):
    o = bpy.data.objects.new(name, None)
    link(o)
    o.location = loc
    if parent:
        o.parent = parent
    return o


def smooth(o, level=1):
    for p in o.data.polygons:
        p.use_smooth = True
    if level:
        md = o.modifiers.new("sub", "SUBSURF")
        md.levels = md.render_levels = level
    return o


def ell(loc, r, m, parent, scale=(1, 1, 1), seg=20, level=1):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=max(8, seg // 2), radius=r, location=(0, 0, 0))
    o = bpy.context.active_object
    o.location, o.scale = loc, scale
    o.parent = parent
    o.data.materials.append(m)
    return smooth(o, level)


def capsule(top, length, r, m, parent, r2=None):
    """Membre qui descend de `top` sur `length` (le long de -Z local), arrondi aux deux bouts."""
    r2 = r2 or r
    bpy.ops.mesh.primitive_cone_add(vertices=24, radius1=r2, radius2=r, depth=length, location=(0, 0, 0))
    o = bpy.context.active_object
    o.location = (top[0], top[1], top[2] - length / 2)
    o.parent = parent
    o.data.materials.append(m)
    smooth(o, 0)
    ell(top, r, m, parent, seg=16, level=0)
    ell((top[0], top[1], top[2] - length), r2, m, parent, seg=16, level=0)
    return o


def box(loc, size, m, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.active_object
    o.scale = size
    if parent:
        o.parent = parent
    o.data.materials.append(m)
    return o


# ============================================================== personnages
DARK = (0.02, 0.018, 0.02)
WHITE = (0.92, 0.92, 0.9)


def build_face(cid, head, hr, skin_m, eye_col="#4a2c16", lion=False):
    """Yeux avec paupières, sourcils mobiles, bouche (intérieur, dents, langue)."""
    f = {"eyes": [], "lids": [], "brows": []}
    er = hr * 0.24
    white = mat(WHITE, 0.08, coat=0.6, name="eye")
    iris = mat(srgb(eye_col), 0.2, coat=0.6)
    pup = mat(DARK, 0.05, coat=0.8)
    lidm = skin_m
    brow_m = mat((0.03, 0.02, 0.015) if not lion else (0.32, 0.12, 0.02), 0.8)
    ey = -hr * 0.80
    for sx in (-1, 1):
        piv = empty(f"{cid}_eye{sx}", (sx * hr * 0.36, ey, hr * 0.16), head)
        ell((0, 0, 0), er, white, piv, seg=24)
        ell((0, -er * 0.78, 0), er * 0.55, iris, piv, scale=(1, 0.45, 1), seg=16, level=0)
        ell((0, -er * 0.98, 0), er * 0.3, pup, piv, scale=(1, 0.4, 1), seg=12, level=0)
        ell((er * 0.22, -er * 1.02, er * 0.25), er * 0.12, mat((1, 1, 1), 0.0, emit=2.0, name="glint"), piv, seg=8, level=0)
        f["eyes"].append(piv)
        lid = ell((sx * hr * 0.36, ey, hr * 0.16 + er), er * 1.12, lidm, head, scale=(1, 1, 0.05), seg=20)
        f["lids"].append((lid, hr * 0.16, er))
        bp = empty(f"{cid}_brow{sx}", (sx * hr * 0.36, ey - er * 0.15, hr * 0.16 + er * 1.55), head)
        ell((0, 0, 0), er * 0.95, brow_m, bp, scale=(1.25, 0.45, 0.32), seg=12)
        f["brows"].append((bp, sx))
    # bouche : pivot (ouverture = échelle Z, largeur = échelle X)
    mp = empty(f"{cid}_mouth", (0, -hr * (0.93 if not lion else 1.08), -hr * (0.36 if not lion else 0.38)), head)
    ell((0, 0, 0), hr * 0.27, mat((0.12, 0.01, 0.02), 0.6), mp, scale=(1.25, 0.35, 0.55), seg=20)
    ell((0, -hr * 0.045, hr * 0.085), hr * 0.2, mat((0.95, 0.94, 0.9), 0.2, coat=0.3), mp, scale=(1.2, 0.25, 0.22), seg=14, level=0)
    ell((0, -hr * 0.03, -hr * 0.09), hr * 0.17, mat((0.75, 0.18, 0.22), 0.4), mp, scale=(1.2, 0.3, 0.35), seg=14, level=0)
    f["mouth"] = mp
    return f


def build_arms(cid, body, sh_z, sh_x, m_sleeve, m_hand, L1, L2, r):
    arms = []
    for sx in (-1, 1):
        sh = empty(f"{cid}_sh{sx}", (sx * sh_x, 0, sh_z), body)
        capsule((0, 0, 0), L1, r, m_sleeve, sh, r2=r * 0.9)
        el = empty(f"{cid}_el{sx}", (0, 0, -L1), sh)
        capsule((0, 0, 0), L2, r * 0.85, m_hand, el, r2=r * 0.75)
        hand = ell((0, -0.02, -L2 - r * 0.6), r * 1.35, m_hand, el, scale=(1, 0.8, 1.1), seg=16)
        ell((sx * -r * 1.0, -r * 0.8, -L2 - r * 0.2), r * 0.55, m_hand, el, seg=10, level=0)  # pouce
        arms.append({"sh": sh, "el": el, "sx": sx, "hand": hand})
    return arms


def build_legs(cid, body, hip_z, hip_x, m_leg, m_shoe, L1, L2, r):
    legs = []
    for sx in (-1, 1):
        hp = empty(f"{cid}_hip{sx}", (sx * hip_x, 0, hip_z), body)
        capsule((0, 0, 0), L1, r, m_leg, hp, r2=r * 0.9)
        kn = empty(f"{cid}_kn{sx}", (0, 0, -L1), hp)
        capsule((0, 0, 0), L2, r * 0.88, m_leg, kn, r2=r * 0.8)
        ell((0, -r * 0.9, -L2 - r * 0.5), r * 1.5, m_shoe, kn, scale=(1, 1.7, 0.7), seg=16)
        mud_stains(kn, [(sx * r * 0.3, -r * 0.85, -L2 * rnd.uniform(0.4, 0.9)), (0, -r * 2.0, -L2 - r * 0.3),
                        (-sx * r * 0.5, -r * 0.8, -L2 * rnd.uniform(0.1, 0.5))], r * 0.55)
        legs.append({"hip": hp, "kn": kn, "sx": sx})
    return legs


def build_supporter(c):
    cid = c["id"]
    S = c.get("scale", 1.0)
    root = empty(cid, (c["x"], 0, 0))
    root.scale = (S * c.get("girth", 1.0), S, S)
    col1, col2 = srgb(c["colors"][0]), srgb(c["colors"][1])
    skin = mat(srgb(c.get("skin", "#c68642")), 0.45, sss=0.2, name="skin")
    jersey = mat(col1, 0.62, sheen=0.4)
    band = mat(col2, 0.6, sheen=0.3)
    pants = mat(srgb(c.get("pants", "#1b1d24")), 0.7, sheen=0.2)
    shoe = mat(WHITE, 0.35, coat=0.3)
    body = empty(cid + "_body", (0, 0, 0), root)
    legs = build_legs(cid, body, 0.95, 0.17, pants, shoe, 0.47, 0.45, 0.095)
    torso = empty(cid + "_torso", (0, 0, 0.95), body)
    belly = c.get("belly", 1.0)
    ell((0, 0, 0.38), 0.4, jersey, torso, scale=(1.0 * belly, 0.72 * belly, 1.08))
    ell((0, 0, 0.05), 0.33, pants, torso, scale=(1.05 * belly, 0.75 * belly, 0.45))
    ell((0, 0, 0.52), 0.405, band, torso, scale=(1.0 * belly, 0.73 * belly, 0.12))       # bande du maillot
    ell((0, -0.29 * belly, 0.5), 0.09, mat((0.95, 0.95, 0.95), 0.5), torso, scale=(1, 0.3, 1), level=0)  # numéro (rond)
    scarf = ell((0, 0, 0.78), 0.2, band, torso, scale=(1.25, 1.0, 0.42))
    arms = build_arms(cid, torso, 0.68, 0.39 * belly, jersey, skin, 0.33, 0.3, 0.075)
    neck = empty(cid + "_neck", (0, 0, 0.86), torso)
    head = empty(cid + "_head", (0, 0, 0.38), neck)
    hr = 0.34
    ell((0, 0, 0), hr, skin, head, scale=(1, 0.95, 1.02), seg=28, level=2)
    ell((0, -hr * 0.98, -hr * 0.02), hr * 0.17, skin, head, scale=(0.9, 0.8, 1.0))  # nez
    for sx in (-1, 1):
        ell((sx * hr * 1.0, 0, -0.02), hr * 0.16, skin, head, scale=(0.6, 0.9, 1.1))   # oreilles
        ell((sx * hr * 0.52, -hr * 0.78, -hr * 0.22), hr * 0.13, mat((0.9, 0.35, 0.3), 0.6), head,
            scale=(1, 0.4, 0.7), level=0)                                            # joues
    hair = mat(srgb(c.get("hair", "#1a1410")), 0.7, sheen=0.5)
    style = c.get("style", "bonnet")
    if style in ("bonnet", "bonnet_moustache"):
        ell((0, 0.02, hr * 0.32), hr * 1.04, band, head, scale=(1, 1, 0.66), seg=24)
        ell((0, 0.02, hr * 0.12), hr * 1.06, jersey, head, scale=(1, 1, 0.18), seg=24)
        ell((0, 0.02, hr * 1.05), hr * 0.26, jersey, head, seg=12)
    if style == "bonnet_moustache":
        ell((0, -hr * 0.9, -hr * 0.24), hr * 0.3, hair, head, scale=(1.3, 0.35, 0.33))
    if style == "puffs":  # chignon haut + deux tresses + créoles dorées
        ell((0, 0.05, hr * 0.25), hr * 1.05, hair, head, scale=(1, 1, 0.75), seg=24)
        ell((0, 0.12, hr * 1.12), hr * 0.42, hair, head, scale=(1.1, 1.0, 0.85), seg=18)
        for sx in (-1, 1):
            for k in range(5):
                ell((sx * hr * 0.88, hr * 0.35, hr * (0.05 - 0.28 * k)), hr * (0.17 - 0.012 * k), hair, head, seg=10, level=0)
            bpy.ops.mesh.primitive_torus_add(major_radius=hr * 0.13, minor_radius=hr * 0.025,
                                             location=(sx * hr * 1.0, -0.02, -hr * 0.4), rotation=(0, math.pi / 2, 0))
            ring = bpy.context.active_object; ring.parent = head
            ring.data.materials.append(mat(srgb("#f6c21c"), 0.2, metal=1.0))
        ell((0, 0.0, hr * 0.5), hr * 1.03, band, head, scale=(1, 1, 0.14), seg=24)  # bandeau
    face = build_face(cid, head, hr, skin)
    return dict(id=cid, root=root, body=body, torso=torso, neck=neck, head=head, arms=arms, legs=legs,
                tail=None, x=c["x"], scale=S, **face)


def build_lion(c):
    cid = c["id"]
    S = c.get("scale", 1.0)
    root = empty(cid, (c["x"], 0, 0))
    root.scale = (S, S, S)
    col = c.get("colors") or ["#ffffff", "#1fa34a", "#f6c21c"]
    fur = mat((0.80, 0.33, 0.04), 0.7, sheen=0.6, sss=0.05, name="fur")
    mane = mat((0.30, 0.09, 0.01), 0.85, sheen=0.8, name="mane")
    mane2 = mat((0.48, 0.17, 0.02), 0.85, sheen=0.8, name="mane2")
    cream = mat((0.98, 0.82, 0.55), 0.7, sheen=0.4)
    jersey = mat(srgb(col[0]), 0.62, sheen=0.4)
    band = mat(srgb(col[1]), 0.6, sheen=0.3)
    body = empty(cid + "_body", (0, 0, 0), root)
    legs = build_legs(cid, body, 0.88, 0.2, fur, fur, 0.42, 0.4, 0.12)
    torso = empty(cid + "_torso", (0, 0, 0.88), body)
    ell((0, 0, 0.4), 0.47, jersey, torso, scale=(1, 0.8, 1.05))
    for i, cc in enumerate(col[1:3]):
        ell((0, 0, 0.3 + i * 0.16), 0.475, mat(srgb(cc), 0.6, sheen=0.3), torso, scale=(1, 0.81, 0.09))
    arms = build_arms(cid, torso, 0.72, 0.46, fur, fur, 0.32, 0.3, 0.1)
    tail = empty(cid + "_tail", (0, 0.42, 0.1), torso)
    capsule((0, 0, 0), 0.6, 0.05, fur, tail)
    ell((0, 0, -0.65), 0.11, mane, tail, seg=12)
    tail.rotation_euler = (math.radians(-60), 0, 0)
    neck = empty(cid + "_neck", (0, 0, 0.86), torso)
    head = empty(cid + "_head", (0, 0, 0.42), neck)
    hr = 0.42
    for ring, (n, rad, rr, yy) in enumerate(((30, 1.18, 0.2, 0.16), (24, 1.0, 0.19, 0.22), (18, 0.8, 0.17, 0.28))):
        for k in range(n):
            a = k / n * 2 * math.pi + ring * 0.37
            ell((math.cos(a) * hr * rad, yy, math.sin(a) * hr * rad + 0.03), rr * (0.85 + 0.3 * rnd.random()),
                mane if (k + ring) % 3 else mane2, head, scale=(1, 0.8, 1), seg=12, level=0)
    ell((0, 0, 0), hr, fur, head, scale=(1, 0.95, 0.98), seg=28, level=2)
    ell((0, -hr * 0.82, -hr * 0.28), hr * 0.42, cream, head, scale=(1.25, 0.75, 0.75))   # museau
    ell((0, -hr * 1.12, -hr * 0.08), hr * 0.15, mat((0.08, 0.04, 0.03), 0.3, coat=0.5), head, scale=(1.3, 0.8, 0.8))
    for sx in (-1, 1):
        ell((sx * hr * 0.72, 0.0, hr * 0.78), hr * 0.22, fur, head, scale=(1, 0.6, 1))
        ell((sx * hr * 0.72, -0.03, hr * 0.78), hr * 0.13, cream, head, scale=(1, 0.5, 1), level=0)
    face = build_face(cid, head, hr, fur, eye_col="#6b4a12", lion=True)
    return dict(id=cid, root=root, body=body, torso=torso, neck=neck, head=head, arms=arms, legs=legs,
                tail=tail, x=c["x"], scale=S, **face)


# ============================================================== stade
def stripes_material():
    """Pelouse rayée détrempée : grandes plaques de boue brillante, flaques, herbe arrachée."""
    m = bpy.data.materials.new("pitch")
    m.use_nodes = True
    nt = m.node_tree
    L = nt.links.new
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    mul = nt.nodes.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.inputs[1].default_value = 0.55
    sn = nt.nodes.new("ShaderNodeMath"); sn.operation = "SINE"
    gt = nt.nodes.new("ShaderNodeMath"); gt.operation = "GREATER_THAN"; gt.inputs[1].default_value = 0
    grass = nt.nodes.new("ShaderNodeMix"); grass.data_type = "RGBA"
    grass.inputs[6].default_value = (0.018, 0.09, 0.012, 1)
    grass.inputs[7].default_value = (0.03, 0.14, 0.018, 1)
    L(tc.outputs["Object"], sep.inputs[0]); L(sep.outputs["X"], mul.inputs[0]); L(mul.outputs[0], sn.inputs[0])
    L(sn.outputs[0], gt.inputs[0]); L(gt.outputs[0], grass.inputs[0])
    # masque de boue : bruit large, plus de boue près des personnages (zone de jeu)
    nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 0.22; nz.inputs["Detail"].default_value = 6
    nz.inputs["Roughness"].default_value = 0.65
    L(tc.outputs["Object"], nz.inputs["Vector"])
    rm = nt.nodes.new("ShaderNodeValToRGB")
    rm.color_ramp.elements[0].position = 0.5; rm.color_ramp.elements[1].position = 0.57
    L(nz.outputs["Fac"], rm.inputs[0])
    mud_col = nt.nodes.new("ShaderNodeMix"); mud_col.data_type = "RGBA"
    fine = nt.nodes.new("ShaderNodeTexNoise"); fine.inputs["Scale"].default_value = 9; fine.inputs["Detail"].default_value = 8
    L(tc.outputs["Object"], fine.inputs["Vector"])
    L(fine.outputs["Fac"], mud_col.inputs[0])
    mud_col.inputs[6].default_value = (0.06, 0.032, 0.014, 1)
    mud_col.inputs[7].default_value = (0.13, 0.075, 0.035, 1)
    ground = nt.nodes.new("ShaderNodeMix"); ground.data_type = "RGBA"
    L(rm.outputs["Color"], ground.inputs[0]); L(grass.outputs[2], ground.inputs[6]); L(mud_col.outputs[2], ground.inputs[7])
    # flaques : creux du bruit → brun très sombre et miroir
    pud = nt.nodes.new("ShaderNodeValToRGB")
    pud.color_ramp.elements[0].position = 0.66; pud.color_ramp.elements[1].position = 0.69
    L(nz.outputs["Fac"], pud.inputs[0])
    col = nt.nodes.new("ShaderNodeMix"); col.data_type = "RGBA"
    L(pud.outputs["Color"], col.inputs[0]); L(ground.outputs[2], col.inputs[6])
    col.inputs[7].default_value = (0.035, 0.02, 0.01, 1)
    L(col.outputs[2], b.inputs["Base Color"])
    rough = nt.nodes.new("ShaderNodeMapRange")
    L(rm.outputs["Color"], rough.inputs["Value"])
    rough.inputs["To Min"].default_value = 0.9; rough.inputs["To Max"].default_value = 0.32
    r2 = nt.nodes.new("ShaderNodeMath"); r2.operation = "MINIMUM"
    L(rough.outputs["Result"], r2.inputs[0])
    inv = nt.nodes.new("ShaderNodeMapRange"); L(pud.outputs["Color"], inv.inputs["Value"])
    inv.inputs["To Min"].default_value = 1.0; inv.inputs["To Max"].default_value = 0.04
    L(inv.outputs["Result"], r2.inputs[1])
    L(r2.outputs[0], b.inputs["Roughness"])
    bump = nt.nodes.new("ShaderNodeBump"); bump.inputs["Strength"].default_value = 0.45
    L(fine.outputs["Fac"], bump.inputs["Height"]); L(bump.outputs["Normal"], b.inputs["Normal"])
    if "Sheen Weight" in b.inputs:
        b.inputs["Sheen Weight"].default_value = 0.3
    return m


def mud_stains(parent, spots, r=0.07):
    mud = mat((0.13, 0.07, 0.03), 0.35, name="mud")
    for loc in spots:
        ell(loc, r * rnd.uniform(0.7, 1.3), mud, parent, scale=(1.2, 0.5, 0.8), seg=10, level=0)


def build_stadium(crowd_cols):
    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0))
    pitch = bpy.context.active_object
    pitch.scale = (140, 90, 1)
    pitch.data.materials.append(stripes_material())
    line = mat((0.9, 0.92, 0.9), 0.6, emit=0.15)
    box((0, 3.2, 0.004), (140, 0.12, 0.01), line)            # ligne de touche (derrière les personnages)
    box((0, -20, 0.004), (0.12, 46, 0.01), line)             # ligne médiane vers la caméra
    bpy.ops.mesh.primitive_torus_add(major_radius=9.15, minor_radius=0.06, location=(0, -12, 0.005))
    tor = bpy.context.active_object; tor.scale = (1, 1, 0.05); tor.data.materials.append(line)
    # panneaux publicitaires LED (dégradés lumineux animés, sans texte)
    led = bpy.data.materials.new("led"); led.use_nodes = True
    nt = led.node_tree; b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord"); wave = nt.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 0.35
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*srgb(crowd_cols[0]), 1)
    ramp.color_ramp.elements[1].color = (*srgb(crowd_cols[1]), 1)
    nt.links.new(tc.outputs["Object"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    nt.links.new(ramp.outputs[0], b.inputs["Emission Color"])
    b.inputs["Emission Strength"].default_value = 3.0
    board = box((0, 4.6, 0.5), (60, 0.15, 1.0), led)
    wave.inputs["Phase Offset"].default_value = 0
    wave.inputs["Phase Offset"].keyframe_insert("default_value", frame=1)
    wave.inputs["Phase Offset"].default_value = TOTAL / FPS * 2.5
    wave.inputs["Phase Offset"].keyframe_insert("default_value", frame=TOTAL)
    # tribunes en gradins avec sièges (rayures) + foule instanciée
    concrete = mat((0.32, 0.32, 0.34), 0.8)
    seats = mat(srgb(crowd_cols[0]), 0.5)
    tiers = 16
    for k in range(tiers):
        y, z = 7 + k * 1.1, 0.3 + k * 0.78
        box((0, y, z / 2), (90, 1.1, z), concrete if k % 2 else seats)
    box((0, 7 + tiers * 1.1 + 1, 7), (90, 2, 14), mat((0.05, 0.05, 0.07), 0.9))       # mur du fond
    box((0, 12, 16.5), (90, 14, 0.4), mat((0.12, 0.12, 0.14), 0.6, metal=0.6))       # toit
    lamp = mat((1.0, 0.97, 0.9), 0.3, emit=40, name="lamp")
    for i in range(-11, 12):                                                          # rampe de projecteurs
        box((i * 3.6, 5.6, 16.1), (1.4, 0.3, 0.5), lamp)
    # foule : ~900 spectateurs (copies liées, couleurs variées), une partie bouge
    palette = [srgb(h) for h in crowd_cols] + [(0.85, 0.85, 0.85), (0.08, 0.08, 0.1), (0.7, 0.55, 0.1)]
    skins = [srgb(h) for h in ("#f1c27d", "#c68642", "#8d5524", "#e0ac69", "#5c3a1e")]
    templates = []
    for i, pc in enumerate(palette):
        for j, sk in enumerate(skins[:3]):
            bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=0.2, depth=0.55, location=(0, 0, 0.28))
            torso = bpy.context.active_object
            torso.data.materials.append(mat(pc, 0.7))
            bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=6, radius=0.14, location=(0, 0, 0.7))
            hd = bpy.context.active_object
            hd.data.materials.append(mat(skins[(i + j) % len(skins)], 0.6))
            bpy.ops.object.select_all(action="DESELECT")
            torso.select_set(True); hd.select_set(True)
            bpy.context.view_layer.objects.active = torso
            bpy.ops.object.join()
            templates.append(torso)
    movers = []
    for k in range(tiers):
        y, z = 7 + k * 1.1, 0.3 + k * 0.78
        x = -34.0
        while x < 34:
            t = rnd.choice(templates)
            o = t.copy()
            link(o)
            o.location = (x + rnd.uniform(-0.15, 0.15), y + rnd.uniform(-0.1, 0.1), z + 0.28)
            o.rotation_euler = (0, 0, rnd.uniform(-0.3, 0.3))
            s = rnd.uniform(0.9, 1.1)
            o.scale = (s, s, s)
            if rnd.random() < 0.28:
                movers.append(o)
            x += rnd.uniform(0.55, 0.85)
    for t in templates:
        t.location = (0, -999, 0)  # modèles cachés hors champ
    for o in movers:
        ph, sp = rnd.random() * 6.28, rnd.uniform(1.5, 3.2)
        z0 = o.location.z
        for f in range(1, TOTAL + 1, 4):
            o.location.z = z0 + max(0, math.sin(f / FPS * sp * math.pi + ph)) * 0.25
            o.keyframe_insert("location", index=2, frame=f)
    # tours de projecteurs
    for x in (-38, 38):
        box((x, 26, 15), (0.6, 0.6, 30), mat((0.2, 0.2, 0.22), 0.5, metal=0.8))
        for r_ in range(3):
            for c_ in range(4):
                box((x + (c_ - 1.5) * 1.1, 25.4, 29 + r_ * 1.0), (0.9, 0.2, 0.8), lamp)
    # éclairage : projecteurs du stade, lumière principale douce sur les personnages, contre-jour (look film d'animation)
    aim = empty("light_aim", (0, 0, 1.6))

    def light(kind, loc, energy, size=None, color=(1, 1, 1), spot=None):
        bpy.ops.object.light_add(type=kind, location=loc)
        L = bpy.context.active_object
        L.data.energy, L.data.color = energy, color
        if size:
            L.data.size = size
        if spot:
            L.data.spot_size, L.data.spot_blend = spot, 0.5
        c = L.constraints.new("TRACK_TO")
        c.target, c.track_axis, c.up_axis = aim, "TRACK_NEGATIVE_Z", "UP_Y"
        return L
    light("AREA", (-26, 18, 24), SPEC.get("flood_w", 45000), 10, (1.0, 0.97, 0.92))
    light("AREA", (26, 18, 24), SPEC.get("flood_w", 45000), 10, (1.0, 0.97, 0.92))
    light("AREA", (-4.5, -7, 4.2), SPEC.get("key_w", 1600), 4, (1.0, 0.95, 0.88))       # principale
    light("AREA", (5.5, -6, 2.4), SPEC.get("fill_w", 450), 5, (0.78, 0.86, 1.0))        # débouchage froid
    light("SPOT", (0, 4.5, 4.8), SPEC.get("rim_w", 4000), None, (1.0, 0.9, 0.75), math.radians(75))  # contre-jour
    w = bpy.data.worlds.new("w")
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    sep = w.node_tree.nodes.new("ShaderNodeSeparateXYZ")
    ramp = w.node_tree.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.05, 0.07, 0.16, 1)
    ramp.color_ramp.elements[1].position = 0.5
    ramp.color_ramp.elements[1].color = (0.005, 0.01, 0.03, 1)
    tc = w.node_tree.nodes.new("ShaderNodeTexCoord")
    w.node_tree.links.new(tc.outputs["Generated"], sep.inputs[0])
    w.node_tree.links.new(sep.outputs["Z"], ramp.inputs[0])
    w.node_tree.links.new(ramp.outputs[0], bg.inputs[0])
    bg.inputs[1].default_value = 0.8
    bpy.context.scene.world = w
    # ballon
    ball = mat((0.95, 0.95, 0.95), 0.35, coat=0.4)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.11, location=(0.0, -0.6, 0.11))
    bo = bpy.context.active_object
    bo.data.materials.append(ball)
    smooth(bo, 1)


# ============================================================== rendu
def setup_render():
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = SPEC.get("samples", 20)
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_threshold = 0.05
    s.cycles.use_denoising = True
    try:
        s.cycles.denoiser = "OPENIMAGEDENOISE"
        s.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    except Exception:
        pass
    s.cycles.max_bounces = 4
    s.cycles.diffuse_bounces = 2
    s.cycles.glossy_bounces = 2
    s.cycles.transmission_bounces = 2
    s.cycles.caustics_reflective = s.cycles.caustics_refractive = False
    s.cycles.light_sampling_threshold = 0.02
    s.render.use_persistent_data = True
    s.render.resolution_x, s.render.resolution_y = SPEC["width"], SPEC["height"]
    s.render.resolution_percentage = 100
    s.render.fps = FPS
    s.render.image_settings.file_format = "JPEG"
    s.render.image_settings.quality = 94
    s.render.filepath = OUT
    s.frame_start = SPEC.get("frame_start", 1)
    s.frame_end = min(SPEC.get("frame_end", TOTAL), TOTAL)
    for vt, looks in (("AgX", ("AgX - Punchy", "Punchy")), ("Filmic", ("Medium High Contrast",))):
        try:
            s.view_settings.view_transform = vt
        except Exception:
            continue
        for lk in looks:
            try:
                s.view_settings.look = lk
                break
            except Exception:
                pass
        break
    # compositeur : halo des projecteurs (bloom)
    s.use_nodes = True
    nt = s.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    rl = nt.nodes.new("CompositorNodeRLayers")
    gl = nt.nodes.new("CompositorNodeGlare")
    gl.glare_type = "FOG_GLOW"
    gl.quality = "MEDIUM"
    gl.threshold = 1.2
    gl.size = 7
    gl.mix = -0.75
    hs = nt.nodes.new("CompositorNodeHueSat")
    try:
        hs.inputs["Saturation"].default_value = 1.3
    except Exception:
        pass
    comp = nt.nodes.new("CompositorNodeComposite")
    nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
    nt.links.new(gl.outputs["Image"], hs.inputs["Image"])
    nt.links.new(hs.outputs["Image"], comp.inputs["Image"])
    s.render.use_compositing = True


def key(obj, path, idx, value, frame):
    getattr(obj, path)[idx] = value
    obj.keyframe_insert(path, index=idx, frame=frame)


def lerp(a, b, k):
    return a + (b - a) * k


EMO = {  # sourcil haut, inclinaison (+ = colère), paupière, ouverture de base, largeur, tête penchée
    "neutre": (0.0, 0.0, 0.12, 0.0, 1.0, 0.0),
    "joie": (0.02, -0.15, 0.25, 0.2, 1.25, 0.0),
    "rire": (0.03, -0.25, 0.5, 0.55, 1.3, -0.1),
    "colere": (-0.03, 0.45, 0.32, 0.05, 0.85, 0.08),
    "choc": (0.07, -0.2, 0.0, 0.85, 0.78, -0.12),
    "triste": (0.0, -0.5, 0.42, 0.0, 0.9, 0.25),
    "malin": (0.02, 0.2, 0.45, 0.05, 1.18, 0.05),
    "blase": (-0.01, 0.0, 0.6, 0.0, 0.95, 0.12),
    "peur": (0.06, -0.45, 0.0, 0.5, 0.85, -0.05),
}
POSE = {  # (épaule x, épaule écart, coude) pour chaque bras ; None = gestuelle de parole
    "repos": ((0.05, 0.16, -0.18), (0.05, 0.16, -0.18)),
    "bras_leves": ((-0.25, 2.65, -0.25), (-0.25, 2.65, -0.25)),
    "pointe": ((0.05, 0.16, -0.18), (-1.45, 0.2, -0.05)),
    "facepalm": ((0.05, 0.16, -0.2), (-1.55, -0.3, -2.05)),
    "tete_mains": ((-0.7, 2.0, -2.3), (-0.7, 2.0, -2.3)),
    "croise": ((-0.85, -0.25, -1.95), (-0.75, -0.3, -1.85)),
    "haussement": ((-0.35, 0.75, -1.5), (-0.35, 0.75, -1.5)),
    "applaudit": ((-1.05, -0.12, -0.95), (-1.05, -0.12, -0.95)),
    "poings_hanches": ((0.15, 0.55, -2.0), (0.15, 0.55, -2.0)),
}
ACTION_POSE = {"saute": "bras_leves", "celebre": "bras_leves", "danse": "bras_leves", "tombe": "repos",
               "facepalm": "facepalm", "pointe": "pointe", "tete_mains": "tete_mains", "croise": "croise",
               "haussement": "haussement", "applaudit": "applaudit", "pleure": "repos", "court": "repos",
               "fier": "poings_hanches", "evanouit": "repos", "tremble": "tete_mains"}


def animate(actors):
    env, wid = SPEC["mouth_open"], SPEC["mouth_width"]
    emo_at, speaker_at = SPEC["emotion"], SPEC["speaker_at"]
    actions = SPEC["actions"]  # [id, action, f0, f1]
    ids = list(actors)
    xs = {a["id"]: a["x"] for a in actors.values()}
    for cid, A in actors.items():
        ph = rnd.random() * 6.28
        nb = rnd.randint(20, 70)
        state = list(EMO["neutre"])
        arm_state = [list(POSE["repos"][0]), list(POSE["repos"][1])]
        my_actions = [a for a in actions if a[0] == cid]
        for f in range(TOTAL):
            F = f + 1
            t = f / FPS
            spk = speaker_at[f] if f < len(speaker_at) else ""
            talking = spk == cid
            o = env[cid][f] if f < len(env[cid]) else 0.0
            wk = wid[cid][f] if f < len(wid[cid]) else 1.0
            emo = EMO.get(emo_at[cid][f] if f < len(emo_at[cid]) else "neutre", EMO["neutre"])
            state = [lerp(s, e, 0.25) for s, e in zip(state, emo)]
            bh, btilt, lid, base_open, base_w, tilt = state
            act, k = None, 0.0
            for a in my_actions:
                if a[2] <= f <= a[3]:
                    act, k = a[1], (f - a[2]) / max(1, a[3] - a[2])
            # ---- corps : respiration, rebond quand il parle, actions
            z = 0.012 * math.sin(t * 2.4 + ph) + (0.03 * o if talking else 0)
            rx, rz, sz, lean = 0.0, 0.0, 1.0, 0.0
            hips = [(0.0, 0.0), (0.0, 0.0)]
            if act in ("saute", "celebre"):
                cyc = (k * (3 if act == "celebre" else 1.4)) % 1
                if cyc < 0.25:
                    z -= 0.12 * math.sin(cyc / 0.25 * math.pi / 2); sz = 1 - 0.12 * (cyc / 0.25)
                    hips = [(-0.5 * cyc / 0.25, 1.0 * cyc / 0.25)] * 2
                else:
                    u = (cyc - 0.25) / 0.75
                    z += 0.75 * math.sin(u * math.pi); sz = 1.08 - 0.08 * abs(u - 0.5) * 2
                    hips = [(-0.6 * math.sin(u * math.pi), 1.1 * math.sin(u * math.pi))] * 2
            elif act == "danse":
                sw = math.sin(t * 2 * math.pi * 2.0)
                rz = 0.35 * sw; z += 0.06 * abs(sw)
                hips = [(-0.45 * max(0, sw), 0.8 * max(0, sw)), (-0.45 * max(0, -sw), 0.8 * max(0, -sw))]
            elif act in ("tombe", "evanouit"):
                u = min(1.0, k * 2.2)
                rx = -1.35 * (u ** 2)  # tombe en arrière, dans la boue, loin de la caméra
                hips = [(-0.4 * u, 0.3 * u)] * 2
            elif act == "court":
                sw = math.sin(t * 2 * math.pi * 3.2)
                hips = [(-0.9 * max(0, sw), 1.4 * max(0, sw)), (-0.9 * max(0, -sw), 1.4 * max(0, -sw))]
                z += 0.05 * abs(sw); lean = -0.18
            elif act in ("tremble", "pleure"):
                rz = 0.03 * math.sin(t * 60)
            elif act == "fier":
                lean = 0.06; z += 0.02
            key(A["body"], "location", 2, z, F)
            key(A["body"], "scale", 2, sz, F)
            key(A["root"], "rotation_euler", 0, rx, F)
            key(A["body"], "rotation_euler", 2, rz, F)
            key(A["torso"], "rotation_euler", 0, lean + (0.04 * o if talking else 0), F)
            for leg, (hx, kx) in zip(A["legs"], hips):
                key(leg["hip"], "rotation_euler", 0, hx, F)
                key(leg["kn"], "rotation_euler", 0, kx, F)
            # ---- bras
            if act:
                target = POSE[ACTION_POSE.get(act, "repos")]
            elif talking:
                g = math.sin(t * 3.1 + ph) * 0.5 + 0.5
                target = ((-0.35 - 0.45 * o, 0.3, -0.9 - 0.4 * g), (-0.5 - 0.5 * g, 0.35 + 0.25 * o, -1.1 + 0.3 * o))
            else:
                target = POSE["repos"]
            for i, arm in enumerate(A["arms"]):
                tgt = list(target[i])
                if act == "celebre" or act == "danse":
                    tgt[1] += 0.25 * math.sin(t * 12 + i * 3)
                if act == "applaudit":
                    tgt[1] += 0.28 * math.sin(t * 2 * math.pi * 4)
                arm_state[i] = [lerp(s, e, 0.3) for s, e in zip(arm_state[i], tgt)]
                sx = arm["sx"]
                key(arm["sh"], "rotation_euler", 0, arm_state[i][0], F)
                key(arm["sh"], "rotation_euler", 1, -sx * arm_state[i][1], F)
                key(arm["el"], "rotation_euler", 0, arm_state[i][2], F)
            # ---- tête : regarde celui qui parle, hoche en parlant
            look = 0.0
            if spk and spk != cid and spk in xs:
                look = max(-0.6, min(0.6, (xs[spk] - A["x"]) * 0.3))
            nod = (0.12 * o * math.sin(t * 9 + ph) if talking else 0.0)
            if act == "rire" or emo_at[cid][f] == "rire":
                nod += 0.12 * math.sin(t * 2 * math.pi * 4)
            key(A["head"], "rotation_euler", 0, tilt * 0.6 + nod + 0.02 * math.sin(t * 1.3 + ph), F)
            key(A["head"], "rotation_euler", 1, tilt * 0.4 * (1 if cid == ids[0] else -1), F)
            key(A["head"], "rotation_euler", 2, look + 0.05 * math.sin(t * 0.7 + ph), F)
            # ---- yeux, paupières, sourcils
            for e in A["eyes"]:
                key(e, "rotation_euler", 2, look * 0.8, F)
                es = 1.15 if emo_at[cid][f] in ("choc", "peur") else 1.0
                e.scale = (es, es, es); e.keyframe_insert("scale", frame=F)
            blink = 1.0 if nb <= f < nb + 3 else 0.0
            if f >= nb + 3:
                nb = f + rnd.randint(int(FPS * 1.8), int(FPS * 4.2))
            kl = max(lid, blink)
            for lidobj, z0, er in A["lids"]:
                kk = max(0.05, kl)
                lidobj.location.z = z0 + er * (1 - kk)
                lidobj.scale.z = kk
                lidobj.keyframe_insert("location", index=2, frame=F)
                lidobj.keyframe_insert("scale", index=2, frame=F)
            for bp, sx in A["brows"]:
                extra = 0.03 * o if talking else 0.0
                if emo_at[cid][f] == "malin" and sx > 0:
                    extra += 0.05
                key(bp, "location", 2, A["brows_z0"][sx] + bh + extra, F)
                key(bp, "rotation_euler", 1, -sx * btilt, F)
            # ---- bouche : visèmes + émotion
            if emo_at[cid][f] == "rire":
                op = base_open * (0.6 + 0.4 * abs(math.sin(t * 2 * math.pi * 5)))
            else:
                op = max(base_open, o) if talking else base_open
            mx = (wk if talking else 1.0) * base_w
            key(A["mouth"], "scale", 2, 0.14 + op * 1.1, F)
            key(A["mouth"], "scale", 0, mx, F)
            # ---- queue du lion
            if A["tail"]:
                key(A["tail"], "rotation_euler", 1, 0.5 * math.sin(t * 2.2 + ph), F)


def camera(actors):
    cd = bpy.data.cameras.new("cam")
    cd.sensor_fit = "VERTICAL"
    cd.sensor_height = 24
    cd.dof.use_dof = True
    cam = link(bpy.data.objects.new("cam", cd))
    bpy.context.scene.camera = cam
    tgt = empty("cam_target")
    tr = cam.constraints.new("TRACK_TO")
    tr.target, tr.track_axis, tr.up_axis = tgt, "TRACK_NEGATIVE_Z", "UP_Y"
    cd.dof.focus_object = tgt
    xs = {a["id"]: a["x"] for a in actors.values()}
    hs = {a["id"]: a["scale"] for a in actors.values()}
    fcz = {}
    for a in actors.values():
        ad = a["body"].animation_data
        fcz[a["id"]] = ad.action.fcurves.find("location", index=2) if ad and ad.action else None

    def body_z(who, F):
        fc = fcz.get(who)
        return fc.evaluate(F) * hs.get(who, 1.0) if fc else 0.0
    for sh in SPEC["shots"]:
        f0, f1, kind, who = sh["start"], sh["end"], sh["type"], sh.get("subject")
        x = xs.get(who, 0.0)
        hz = 2.18 * hs.get(who, 1.0)  # hauteur du centre de la tête
        n = max(1, f1 - f0)
        for f in range(f0, f1 + 1):
            u = (f - f0) / n
            if kind == "large":
                c = (lerp(-0.6, 0.6, u), -7.8 + 0.6 * u, 1.9); tg = (0, 0, 1.6); lens, fs = 22, 4.0
            elif kind == "plan_moyen":
                c = (x * 0.6 + lerp(-0.4, 0.2, u), -4.8 + 0.3 * u, 2.0); tg = (x * 0.7, 0, hz * 0.75); lens, fs = 26, 2.8
            elif kind == "contre_plongee":
                c = (x + 0.5, -3.1 + 0.25 * u, 0.55); tg = (x, 0, hz * 0.8); lens, fs = 22, 2.8
            elif kind == "zoom_choc":
                kz = min(1, u * 6)
                ke = kz * kz * (3 - 2 * kz)
                c = (x * 0.9, -3.2, hz * 0.98); tg = (x, 0, lerp(hz * 0.82, hz * 0.97, ke)); lens, fs = lerp(26, 48, ke), 2.0
            elif kind == "plongee":
                c = (x * 0.5, -4.2, 4.0); tg = (x * 0.6, 0, 1.1); lens, fs = 30, 3.5
            else:  # gros_plan : tête dans le tiers haut, sous-titres sur le torse
                c = (x * 0.9 + lerp(0.15, -0.15, u), -2.9 + 0.3 * u, hz * 0.97); tg = (x, 0, hz * 0.83); lens, fs = 28, 1.8
            # caméra portée (légers tremblements) + secousses
            hx = 0.012 * math.sin(f * 0.37) + 0.008 * math.sin(f * 0.91)
            hy = 0.01 * math.sin(f * 0.53 + 1)
            for a, b in SPEC.get("shakes", []):
                if a <= f <= b:
                    d = 1 - (f - a) / max(1, b - a)
                    hx += 0.05 * d * math.sin(f * 2.1); hy += 0.04 * d * math.cos(f * 2.7)
            F = f + 1
            bz = body_z(who, F) if kind != "large" else 0.0  # la caméra suit les sauts du personnage cadré
            key(cam, "location", 0, c[0] + hx, F); key(cam, "location", 1, c[1], F); key(cam, "location", 2, c[2] + hy + bz * 0.8, F)
            key(tgt, "location", 0, tg[0], F); key(tgt, "location", 1, tg[1], F); key(tgt, "location", 2, tg[2] + bz * 0.9, F)
            cd.lens = lens; cd.keyframe_insert("lens", frame=F)
            cd.dof.aperture_fstop = fs; cd.dof.keyframe_insert("aperture_fstop", frame=F)
    for o in (cam, tgt, cd):
        ad = getattr(o, "animation_data", None)
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    setup_render()
    build_stadium(SPEC.get("crowd_colors") or ["#c1272d", "#006233"])
    actors = {}
    for c in SPEC["cast"]:
        A = (build_lion if c.get("type") == "lion" else build_supporter)(c)
        A["root"].rotation_euler = (0, 0, -c["x"] * 0.08)
        A["brows_z0"] = {sx: bp.location.z for bp, sx in A["brows"]}
        actors[c["id"]] = A
    animate(actors)
    camera(actors)
    if SPEC.get("frames_list"):
        for f in SPEC["frames_list"]:
            bpy.context.scene.frame_set(f)
            bpy.context.scene.render.filepath = f"{OUT}{f:04d}"
            bpy.ops.render.render(write_still=True)
    else:
        bpy.ops.render.render(animation=True)


main()
