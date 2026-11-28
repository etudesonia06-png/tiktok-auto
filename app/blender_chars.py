"""Personnages 3D (exécuté dans Blender, importé par blender_scene.py).

Chaque personnage a un vrai squelette (hanches, colonne, cou, bras, avant-bras, cuisses, tibias) :
le corps est une surface lisse unique générée autour du squelette (modificateur Skin + subdivision),
donc les bras se plient au coude, le buste se penche, la tête hoche naturellement.
Visage : yeux brillants avec iris, pupille et reflet, VRAIES paupières (clignements, regard plissé,
surprise), sourcils épais animés, bouche à formes de lèvres (visèmes) pour la synchro labiale.
"""
import math

import bpy
from mathutils import Matrix, Vector

SKIN_SSS = 0.18
HAIR = (0.02, 0.014, 0.011)
GREY = (0.5, 0.5, 0.52)

# ---------------------------------------------------------------- matériaux
_M = {}


def material(color, rough=0.5, sss=0.0, sheen=0.0, coat=0.0, emission=0.0, spec=0.5):
    key = (tuple(round(c, 3) for c in color), rough, sss, sheen, coat, emission)
    if key in _M:
        return _M[key]
    m = bpy.data.materials.new(f"c{len(_M)}")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    for name, val in (("Subsurface Weight", sss), ("Sheen Weight", sheen), ("Coat Weight", coat),
                      ("Specular IOR Level", spec)):
        if name in b.inputs:
            b.inputs[name].default_value = val
    if sss and "Subsurface Radius" in b.inputs:
        b.inputs["Subsurface Radius"].default_value = (1.0, 0.35, 0.2)
    if sss and "Subsurface Scale" in b.inputs:
        b.inputs["Subsurface Scale"].default_value = 0.03
    if emission:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emission
    _M[key] = m
    return m


def skin_mat(c):
    return material(c, rough=0.42, sss=SKIN_SSS, spec=0.4)


def cloth_mat(c):
    return material(c, rough=0.75, sheen=0.4, spec=0.3)


def jersey_mat(c1, c2):
    """Maillot avec une large bande horizontale de la seconde couleur."""
    m = bpy.data.materials.new("jersey")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    e = ramp.color_ramp.elements
    e[0].position, e[0].color = 0.0, (*c1, 1)
    e[1].position, e[1].color = 0.5, (*c2, 1)
    e.new(0.62).color = (*c1, 1)
    mp = nt.nodes.new("ShaderNodeMapRange")
    mp.inputs["From Min"].default_value, mp.inputs["From Max"].default_value = 0.7, 1.4
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], mp.inputs["Value"])
    nt.links.new(mp.outputs["Result"], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.7
    if "Sheen Weight" in b.inputs:
        b.inputs["Sheen Weight"].default_value = 0.4
    return m


def link(o):
    bpy.context.collection.objects.link(o)
    return o


def mesh_obj(name, verts, faces, mat_list, parent=None, smooth=True):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    o = link(bpy.data.objects.new(name, me))
    for m in mat_list:
        me.materials.append(m)
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
    o.parent = parent
    return o


def uv_sphere(name, r, mat_, parent, loc=(0, 0, 0), scale=(1, 1, 1), seg=40, rings=None, cut=None):
    """Sphère maillée à la main (rapide, sans bpy.ops). cut='top' garde le haut, 'bottom' le bas."""
    rings = rings or seg // 2
    verts, faces = [], []
    lo, hi = 0, rings
    if cut == "top":
        hi = rings // 2
    elif cut == "bottom":
        lo = rings // 2
    for i in range(lo, hi + 1):
        th = math.pi * i / rings
        for j in range(seg):
            ph = 2 * math.pi * j / seg
            verts.append((r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph), r * math.cos(th)))
    n = hi - lo
    for i in range(n):
        for j in range(seg):
            a, b = i * seg + j, i * seg + (j + 1) % seg
            faces.append((a, b, b + seg, a + seg))
    o = mesh_obj(name, verts, faces, [mat_], parent)
    o.location, o.scale = loc, scale
    return o


def empty(name, loc=(0, 0, 0), parent=None):
    e = link(bpy.data.objects.new(name, None))
    e.location = loc
    e.parent = parent
    return e


def subsurf(o, levels=2):
    m = o.modifiers.new("ss", "SUBSURF")
    m.levels, m.render_levels = 1, levels
    return o


def displace(o, strength, size, kind="CLOUDS"):
    t = bpy.data.textures.new(o.name + "_tx", kind)
    if kind == "CLOUDS":
        t.noise_scale = size
    else:
        t.noise_scale = size
    d = o.modifiers.new("dp", "DISPLACE")
    d.texture, d.strength, d.mid_level = t, strength, 0.5
    return o


# ---------------------------------------------------------------- squelette
REST = {}


def build_rig(name, parent, P):
    """P : proportions. Renvoie l'objet armature."""
    arm = bpy.data.armatures.new(name + "_rig")
    ob = link(bpy.data.objects.new(name + "_rig", arm))
    ob.parent = parent
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.edit_bones

    def bone(n, h, t, par=None, connect=False):
        b = eb.new(n)
        b.head, b.tail, b.roll = h, t, 0.0
        if par:
            b.parent = eb[par]
            b.use_connect = connect

    bone("hips", (0, 0, P["pelvis"]), (0, 0, P["pelvis"] + 0.12))
    bone("spine", (0, 0, P["pelvis"]), (0, 0, P["chest"]), "hips")
    bone("neck", (0, 0, P["chest"]), (0, 0, P["neck"]), "spine", True)
    for s, side in ((1, "L"), (-1, "R")):
        bone(f"upper_arm.{side}", (s * P["sh_x"], 0, P["sh_z"]), (s * P["el_x"], 0, P["el_z"]), "spine")
        bone(f"forearm.{side}", (s * P["el_x"], 0, P["el_z"]), (s * P["wr_x"], -0.02, P["wr_z"]),
             f"upper_arm.{side}", True)
        bone(f"thigh.{side}", (s * P["hip_x"], 0, P["pelvis"] - 0.04), (s * P["hip_x"], 0, P["knee"]), "hips")
        bone(f"shin.{side}", (s * P["hip_x"], 0, P["knee"]), (s * P["hip_x"], 0, P["ankle"]),
             f"thigh.{side}", True)
    bpy.ops.object.mode_set(mode="OBJECT")
    for pb in ob.pose.bones:
        pb.rotation_mode = "QUATERNION"
    REST[ob.name] = {b.name: b.matrix_local.to_3x3().copy() for b in arm.bones}
    return ob


def skin_part(name, rig, pts, edges, mat_, parent):
    """Surface lisse autour d'un « fil de fer » : pts = [(x, y, z, rayon, os)]."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([p[:3] for p in pts], edges, [])
    o = link(bpy.data.objects.new(name, me))
    o.parent = parent
    me.materials.append(mat_)
    groups = {}
    for i, p in enumerate(pts):
        g = groups.get(p[4]) or o.vertex_groups.new(name=p[4])
        groups[p[4]] = g
        g.add([i], 1.0, "REPLACE")
    a = o.modifiers.new("arm", "ARMATURE")
    a.object = rig
    sk = o.modifiers.new("skin", "SKIN")
    sk.use_smooth_shade = True
    sv = me.skin_vertices[0].data
    for i, p in enumerate(pts):
        r = p[3]
        sv[i].radius = (r[0], r[1]) if isinstance(r, tuple) else (r, r)
    sv[0].use_root = True
    subsurf(o, 2)
    return o


def attach(obj, rig, bone, world_loc):
    """Accroche un objet à un os en gardant sa position (dans le repère du personnage)."""
    obj.parent = rig
    obj.parent_type = "BONE"
    obj.parent_bone = bone
    b = rig.data.bones[bone]
    tail = b.tail_local
    # repère de l'os : matrice de repos ; l'objet est placé relativement à la queue de l'os
    m = b.matrix_local.to_3x3()
    rel = m.inverted() @ (Vector(world_loc) - tail)
    obj.location = rel
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = m.inverted().to_quaternion()
    return obj


# ---------------------------------------------------------------- visage
def eyes_and_lids(head, R, skin, iris_col, ey=0.0):
    """Renvoie (yeux, paupières hautes, paupières basses)."""
    er = R * 0.205
    eyes, ups, lows = [], [], []
    white = material((0.93, 0.93, 0.92), rough=0.08, coat=1.0, spec=0.6)
    iris = material(iris_col, rough=0.15, coat=1.0)
    pupil = material((0.004, 0.004, 0.006), rough=0.05, coat=1.0)
    glint = material((1, 1, 1), emission=4.0)
    lidm = skin_mat(skin)
    lash = material((0.01, 0.01, 0.012), rough=0.6)
    for sx in (-1, 1):
        x, z = sx * R * 0.37, R * 0.12 + ey
        y = -math.sqrt(max(0.0, R * R - x * x - z * z)) * 0.93
        piv = empty(head.name + f"_eye{sx}", (x, y, z), head)
        uv_sphere(piv.name + "_w", er, white, piv, seg=32)
        uv_sphere(piv.name + "_i", er * 0.58, iris, piv, loc=(0, -er * 0.86, 0), scale=(1, 0.32, 1), seg=24)
        uv_sphere(piv.name + "_p", er * 0.3, pupil, piv, loc=(0, -er * 1.0, 0), scale=(1, 0.25, 1), seg=16)
        uv_sphere(piv.name + "_g", er * 0.11, glint, piv, loc=(-er * 0.22, -er * 1.06, er * 0.28), seg=10)
        eyes.append(piv)
        for kind, lst in (("top", ups), ("bottom", lows)):
            lp = empty(piv.name + "_lid_" + kind, (x, y, z), head)
            lid = uv_sphere(lp.name + "_m", er * 1.07, lidm, lp, seg=32, cut=kind)
            if kind == "top":  # cils : fin bourrelet sombre au bord de la paupière
                rim = uv_sphere(lp.name + "_l", er * 1.09, lash, lp, seg=32, rings=16, cut=None,
                                scale=(1, 1, 0.06))
                rim.location = (0, 0, 0)
                lid["rim"] = rim.name
            lst.append(lp)
    return eyes, ups, lows


def brows(head, R, col, thick=1.0, ez=0.0):
    out = []
    m = material(col, rough=0.85)
    for sx in (-1, 1):
        x, z = sx * R * 0.36, R * 0.42 + ez
        y = -math.sqrt(max(0.0, R * R - x * x - z * z)) * 1.0
        piv = empty(head.name + f"_brow{sx}", (x, y, z), head)
        cu = bpy.data.curves.new(piv.name + "_c", "CURVE")
        cu.dimensions = "3D"
        cu.bevel_depth = R * 0.045 * thick
        cu.bevel_resolution = 3
        cu.use_fill_caps = True
        sp = cu.splines.new("NURBS")
        pts = [(-R * 0.17, 0.02 * R, -R * 0.03), (-R * 0.05, -0.005, R * 0.03),
               (R * 0.07, -0.0, R * 0.025), (R * 0.17, 0.03 * R, -R * 0.04)]
        sp.points.add(len(pts) - 1)
        for p, (px, py, pz) in zip(sp.points, pts):
            p.co = (px * sx, py, pz, 1)
        sp.use_endpoint_u = True
        sp.order_u = 3
        o = link(bpy.data.objects.new(piv.name + "_o", cu))
        o.parent = piv
        cu.materials.append(m)
        out.append((piv, sx))
    return out


# formes de bouche : (ouverture, largeur, arrondi) pour chaque visème Rhubarb
VISEMES = {"X": (0.0, 0.0, 0.0), "A": (0.0, 0.05, 0.1), "B": (0.22, 0.25, 0.0), "C": (0.5, 0.35, 0.0),
           "D": (0.95, 0.15, 0.0), "E": (0.55, 0.0, 0.5), "F": (0.3, 0.0, 0.95), "G": (0.14, 0.15, 0.0),
           "H": (0.45, 0.1, 0.0)}
MOUTH_KEYS = ("open", "wide", "round", "smile", "frown")


def mouth(head, R, skin, lip_col=None, mz=-0.36, radii=(1.0, 0.96, 1.0), center=(0.0, 0.0)):
    """Bouche maillée posée sur la surface du visage, avec clés de forme :
    open / wide / round (visèmes) et smile / frown (émotions). Intérieur sombre, dents, lèvres."""
    N = 32
    W0, H0, LIP = R * 0.26, R * 0.014, R * 0.045
    cz = R * mz
    ax, ay, az = R * radii[0], R * radii[1], R * radii[2]
    oy, oz = R * center[0], R * center[1]

    def surf(x, z, off):
        zz = cz + z
        v = 1 - (x / ax) ** 2 - ((zz - oz) / az) ** 2
        y = oy - ay * math.sqrt(max(v, 0.0)) - off
        return (x, y, zz)

    def ring(W, H, smile, rnd, scale_out=0.0):
        pts = []
        for k in range(N):
            a = 2 * math.pi * k / N
            c, s = math.cos(a), math.sin(a)
            w = W * (1 - 0.45 * rnd) + scale_out
            h = H * (1 + 0.25 * rnd) + scale_out * (0.55 if H < LIP else 0.75)
            x = w * c
            z = h * s + smile * (c * c - 0.3) + (h * 0.15 * s * s * (1 if s < 0 else 0))
            pts.append((x, z))
        return pts

    def shape(op=0.0, wi=0.0, ro=0.0, sm=0.0, fr=0.0):
        W = W0 * (1 + 0.35 * wi)
        H = H0 + R * 0.17 * op
        smile = R * 0.07 * sm - R * 0.06 * fr
        inner = ring(W, H, smile, ro)
        outer = ring(W, H, smile, ro, scale_out=LIP)
        v = [surf(0, smile * -0.2 - H * 0.1, 0.004)]               # centre (fond de la bouche)
        v += [surf(x, z, 0.004) for x, z in inner]                  # bord intérieur
        v += [surf(x, z, 0.012) for x, z in outer]                  # bord extérieur des lèvres
        # dents du haut : bande sous la lèvre supérieure
        teeth_h = min(H * 0.42, R * 0.05)
        top = [p for p in inner[: N // 2 + 1]]
        v += [surf(x * 0.92, z - 0.003, 0.006) for x, z in top]
        v += [surf(x * 0.92, z - teeth_h * max(0.0, math.sin(2 * math.pi * i / N)) ** 0.3 - 0.0005, 0.006)
              for i, (x, z) in enumerate(top)]
        return v

    base = shape()
    faces, mats = [], []
    for k in range(N):  # intérieur (éventail)
        faces.append((0, 1 + k, 1 + (k + 1) % N))
        mats.append(0)
    for k in range(N):  # lèvres
        a, b = 1 + k, 1 + (k + 1) % N
        faces.append((a, b, b + N, a + N))
        mats.append(1)
    t0 = 1 + 2 * N
    T = N // 2 + 1
    for k in range(T - 1):  # dents
        faces.append((t0 + k, t0 + k + 1, t0 + T + k + 1, t0 + T + k))
        mats.append(2)
    lipc = lip_col or (skin[0] * 0.62, skin[1] * 0.4, skin[2] * 0.38)
    o = mesh_obj(head.name + "_mouth", base, faces,
                 [material((0.12, 0.015, 0.02), rough=0.4), skin_mat(lipc),
                  material((0.95, 0.94, 0.9), rough=0.25, coat=0.5)], head)
    for p, mi in zip(o.data.polygons, mats):
        p.material_index = mi
    o.shape_key_add(name="Basis")
    for name in MOUTH_KEYS:
        kb = o.shape_key_add(name=name)
        kw = {"open": dict(op=1), "wide": dict(wi=1), "round": dict(ro=1), "smile": dict(sm=1),
              "frown": dict(fr=1)}[name]
        for i, co in enumerate(shape(**kw)):
            kb.data[i].co = co
    return o


# ---------------------------------------------------------------- coiffures
def hair_cap(head, R, col, style):
    m = material(col, rough=0.55, sheen=0.6, coat=0.2)
    parts = []
    if style in ("short", "curly", "ponytail", "beard", "grey_moustache", "afro"):
        cap = uv_sphere(head.name + "_hair", R * 1.04, m, head, loc=(0, R * 0.06, R * 0.18),
                        scale=(1.02, 1.04, 0.86), seg=48, cut="top")
        cap.rotation_euler = (math.radians(-18), 0, 0)
        subsurf(cap, 1)
        displace(cap, R * (0.16 if style == "curly" else 0.06), 0.18 if style == "curly" else 0.35)
        parts.append(cap)
    if style == "ponytail":
        p = uv_sphere(head.name + "_pony", R * 0.32, m, head, loc=(0, R * 1.0, R * 0.05), scale=(0.75, 1, 1.6))
        displace(p, R * 0.05, 0.3)
        parts.append(p)
    if style == "beard":
        b = uv_sphere(head.name + "_beard", R * 0.8, m, head, loc=(0, -R * 0.2, -R * 0.36),
                      scale=(1.1, 0.85, 0.75), seg=40, cut="bottom")
        subsurf(b, 1)
        displace(b, R * 0.07, 0.15)
        parts.append(b)
    if style == "grey_moustache":
        for sx in (-1, 1):
            mo = uv_sphere(head.name + f"_mo{sx}", R * 0.16, m, head, loc=(sx * R * 0.12, -R * 0.93, -R * 0.2),
                           scale=(1.5, 0.6, 0.55))
            mo.rotation_euler = (0, sx * 0.35, 0)
            parts.append(mo)
    return parts


def headwear(head, R, style, col1, col2):
    if style == "bonnet":
        b = uv_sphere(head.name + "_bonnet", R * 1.07, cloth_mat(col2), head, loc=(0, R * 0.05, R * 0.22),
                      scale=(1, 1.02, 0.9), seg=48, cut="top")
        b.rotation_euler = (math.radians(-12), 0, 0)
        subsurf(b, 1)
        rim = uv_sphere(head.name + "_rim", R * 1.1, cloth_mat(col1), head, loc=(0, R * 0.04, R * 0.2),
                        scale=(1, 1.02, 0.16), seg=48)
        rim.rotation_euler = (math.radians(-12), 0, 0)
        uv_sphere(head.name + "_pompon", R * 0.22, cloth_mat(col1), head, loc=(0, R * 0.2, R * 1.12))
    elif style == "cap":
        c = uv_sphere(head.name + "_cap", R * 1.06, cloth_mat(col1), head, loc=(0, R * 0.04, R * 0.25),
                      scale=(1, 1.02, 0.78), seg=48, cut="top")
        c.rotation_euler = (math.radians(-10), 0, 0)
        visor = uv_sphere(head.name + "_visor", R * 0.62, cloth_mat(col2), head, loc=(0, -R * 0.95, R * 0.5),
                          scale=(1, 0.8, 0.06))
        visor.rotation_euler = (math.radians(-14), 0, 0)
    elif style == "scarf":
        s = uv_sphere(head.name + "_scarf", R * 1.1, cloth_mat(col2), head, loc=(0, R * 0.12, R * 0.05),
                      scale=(1.02, 1.0, 1.08), seg=48)
        subsurf(s, 1)
        # ouverture du visage : on creuse l'avant avec un booléen (sphère aplatie)
        cutter = uv_sphere(head.name + "_cut", R * 0.86, cloth_mat(col2), head, loc=(0, -R * 0.62, -R * 0.08),
                           scale=(0.95, 0.9, 1.08))
        bo = s.modifiers.new("bo", "BOOLEAN")
        bo.object, bo.operation = cutter, "DIFFERENCE"
        cutter.hide_render = True
        cutter.hide_viewport = True


# ---------------------------------------------------------------- personnage complet
def proportions(h=1.0, kid=False):
    return {"pelvis": 0.74 * h, "chest": 1.3 * h, "neck": 1.46 * h, "head": 1.8 * h, "R": 0.43,
            "sh_x": 0.33 * h, "sh_z": 1.27 * h, "el_x": 0.43 * h, "el_z": 1.0 * h,
            "wr_x": 0.47 * h, "wr_z": 0.76 * h, "hip_x": 0.16 * h, "knee": 0.4 * h, "ankle": 0.09 * h}


def build_person(c, root):
    from_hex = c["_srgb"]
    col1 = from_hex(c["colors"][0])
    col2 = from_hex(c["colors"][1] if len(c["colors"]) > 1 else "#ffffff")
    skin = from_hex(c.get("skin") or "#e0ac69")
    kind = c.get("type")
    lion = kind == "lion"
    if lion:
        skin = (0.85, 0.48, 0.1)
    P = proportions()
    rig = build_rig(c["id"], root, P)
    shirt = jersey_mat(col1, col2) if kind == "supporter" else cloth_mat(col1)
    pants = cloth_mat((0.04, 0.05, 0.09) if kind != "person" else (0.08, 0.1, 0.2))
    sk = skin_mat(skin)
    # buste (maillot) : bassin -> poitrine -> épaules, manches courtes
    body = skin_part(c["id"] + "_shirt", rig, [
        (0, 0, P["pelvis"] + 0.02, (0.31, 0.25), "hips"),
        (0, 0, P["pelvis"] + 0.25, (0.36, 0.29), "spine"),
        (0, 0, P["chest"] - 0.08, (0.35, 0.27), "spine"),
        (0.0, 0, P["chest"] + 0.03, (0.15, 0.14), "spine"),
        (P["sh_x"], 0, P["sh_z"] - 0.03, 0.14, "spine"),
        (-P["sh_x"], 0, P["sh_z"] - 0.03, 0.14, "spine"),
        (P["sh_x"] + 0.05, 0, P["sh_z"] - 0.2, 0.115, "upper_arm.L"),
        (-P["sh_x"] - 0.05, 0, P["sh_z"] - 0.2, 0.115, "upper_arm.R"),
    ], [(0, 1), (1, 2), (2, 3), (2, 4), (2, 5), (4, 6), (5, 7)], shirt, root)
    # bras nus (peau) : du coude au poignet
    for s, side in ((1, "L"), (-1, "R")):
        skin_part(c["id"] + f"_arm{side}", rig, [
            (s * (P["sh_x"] + 0.05), 0, P["sh_z"] - 0.14, 0.08, f"upper_arm.{side}"),
            (s * P["el_x"], 0, P["el_z"], 0.072, f"upper_arm.{side}"),
            (s * P["wr_x"], -0.02, P["wr_z"] + 0.02, 0.058, f"forearm.{side}"),
        ], [(0, 1), (1, 2)], sk, root)
        # main : paume + pouce
        hand = empty(c["id"] + f"_hand{side}", (0, 0, 0))
        attach(hand, rig, f"forearm.{side}", (s * P["wr_x"], -0.02, P["wr_z"] - 0.06))
        uv_sphere(hand.name + "_palm", 0.09, sk, hand, scale=(0.75, 1.0, 1.15), seg=24)
        th = uv_sphere(hand.name + "_th", 0.038, sk, hand, loc=(-s * 0.04, -0.045, 0.03), scale=(1, 1, 1.5), seg=12)
        th.rotation_euler = (0.4, 0, 0)
        # jambes (pantalon) et chaussures
        skin_part(c["id"] + f"_leg{side}", rig, [
            (s * P["hip_x"], 0, P["pelvis"] + 0.04, 0.16, "hips"),
            (s * P["hip_x"], 0, P["knee"], 0.125, f"thigh.{side}"),
            (s * P["hip_x"], 0, P["ankle"] + 0.05, 0.1, f"shin.{side}"),
        ], [(0, 1), (1, 2)], pants, root)
        shoe = empty(c["id"] + f"_shoe{side}", (0, 0, 0))
        attach(shoe, rig, f"shin.{side}", (s * P["hip_x"], -0.05, 0.06))
        uv_sphere(shoe.name + "_m", 0.125, material((0.93, 0.93, 0.93) if kind != "person" else (0.12, 0.08, 0.06),
                                                  rough=0.5), shoe, scale=(0.9, 1.55, 0.6), seg=24)
    # cou
    skin_part(c["id"] + "_neck", rig, [(0, 0, P["chest"] - 0.04, 0.14, "spine"),
                                       (0, 0, P["neck"] + 0.08, 0.125, "neck")], [(0, 1)], sk, root)
    # tête accrochée au cou
    R = P["R"]
    head = empty(c["id"] + "_head", (0, 0, 0))
    attach(head, rig, "neck", (0, 0, P["head"]))
    face_scale = (1.0, 0.96, 1.0)
    h = uv_sphere(head.name + "_skull", R, sk, head, scale=face_scale, seg=56)
    jaw = uv_sphere(head.name + "_jaw", R * 0.8, sk, head, loc=(0, -R * 0.12, -R * 0.3), scale=(1.05, 0.95, 0.85),
                    seg=40)
    for sx in (-1, 1):  # oreilles
        uv_sphere(head.name + f"_ear{sx}", R * 0.2, sk, head, loc=(sx * R * 0.98, R * 0.05, -R * 0.02),
                  scale=(0.45, 0.8, 1))
    parts = {"rig": rig, "head": head}
    if lion:
        muzzle = uv_sphere(head.name + "_muzzle", R * 0.5, skin_mat((0.98, 0.86, 0.62)), head,
                           loc=(0, -R * 0.74, -R * 0.3), scale=(1.25, 0.75, 0.85), seg=40)
        uv_sphere(head.name + "_nose", R * 0.14, material((0.12, 0.05, 0.04), rough=0.25, coat=0.6), head,
                  loc=(0, -R * 1.12, -R * 0.08), scale=(1.4, 0.8, 0.9))
        mane = uv_sphere(head.name + "_mane", R * 1.45, material((0.5, 0.2, 0.04), rough=0.8, sheen=0.8), head,
                         loc=(0, R * 0.35, R * 0.05), scale=(1, 0.75, 1), seg=56)
        subsurf(mane, 1)
        displace(mane, R * 0.22, 0.32, "CLOUDS")
        for sx in (-1, 1):
            uv_sphere(head.name + f"_lear{sx}", R * 0.24, sk, head, loc=(sx * R * 0.72, R * 0.05, R * 0.78))
        parts["mouth"] = mouth(head, R, skin, lip_col=(0.4, 0.15, 0.08), mz=-0.5,
                               radii=(0.625, 0.375, 0.425), center=(-0.74, -0.3))
        iris = (0.55, 0.32, 0.05)
    else:
        nose = uv_sphere(head.name + "_nose", R * 0.13, sk, head, loc=(0, -R * 1.0, -R * 0.06),
                         scale=(1.0, 0.95, 1.1), seg=24)
        for sx in (-1, 1):  # pommettes
            uv_sphere(head.name + f"_cheek{sx}", R * 0.26, sk, head, loc=(sx * R * 0.44, -R * 0.56, -R * 0.2),
                      scale=(1, 0.75, 0.8), seg=24)
        parts["mouth"] = mouth(head, R, skin, mz=-0.38)
        iris = (0.18, 0.09, 0.03) if c.get("hair") != "ponytail" else (0.08, 0.2, 0.12)
        style = c.get("hair", "short")
        if kind == "supporter":
            hair_cap(head, R, HAIR, "beard" if style == "beard" else "short")
            if style == "ponytail":
                hair_cap(head, R, HAIR, "ponytail")
            headwear(head, R, "bonnet", col1, col2)
        elif style == "cap":
            hair_cap(head, R, HAIR, "short")
            headwear(head, R, "cap", col1, col2)
        elif style == "scarf":
            headwear(head, R, "scarf", col1, col2)
        else:
            hair_cap(head, R, GREY if style == "grey_moustache" else HAIR, style)
            if style == "grey_moustache":
                hair_cap(head, R, GREY, "grey_moustache")
    eyes, ups, lows = eyes_and_lids(head, R, skin if not lion else (0.85, 0.48, 0.1), iris)
    parts.update(eyes=eyes, lids_up=ups, lids_low=lows,
                 brows=brows(head, R, (0.35, 0.12, 0.03) if lion else (
                     GREY if c.get("hair") == "grey_moustache" else HAIR), thick=1.25 if lion else 1.0))
    return parts


# ---------------------------------------------------------------- pose (rotations dans le repère du personnage)
def rot(x=0.0, y=0.0, z=0.0):
    return (Matrix.Rotation(z, 3, "Z") @ Matrix.Rotation(y, 3, "Y") @ Matrix.Rotation(x, 3, "X"))


def set_bone(rig, name, R3, frame):
    """R3 : rotation exprimée dans le repère du personnage, relative à la pose de repos."""
    rest = REST[rig.name][name]
    q = (rest.inverted() @ R3 @ rest).to_quaternion()
    pb = rig.pose.bones[name]
    pb.rotation_quaternion = q
    pb.keyframe_insert("rotation_quaternion", frame=frame)
