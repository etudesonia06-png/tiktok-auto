"""Animation de visages sur des images générées par IA (style film d'animation).

Les points du visage (478 repères MediaPipe : lèvres, paupières, sourcils, contour) sont détectés sur l'image,
puis chaque image de la vidéo est déformée en douceur :
- bouche : ouverture de la mâchoire, largeur, arrondi selon le visème (synchro labiale), intérieur de la bouche,
  dents et langue dessinés ;
- yeux : clignements naturels (paupière qui descend) ;
- sourcils : levés sur les mots forts ;
- tête : petits hochements et inclinaisons pendant qu'il parle, respiration.
Tout tourne sur processeur, sans carte graphique.
"""
import math
import os
import urllib.request
from pathlib import Path

import cv2
import numpy as np

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/"
             "float16/1/face_landmarker.task")

# repères MediaPipe
UP_IN = [78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308]
LO_IN = [308, 324, 318, 402, 317, 14, 87, 178, 88, 95, 78]
EYE_L_UP = [33, 246, 161, 160, 159, 158, 157, 173, 133]
EYE_L_LO = [33, 7, 163, 144, 145, 153, 154, 155, 133]
EYE_R_UP = [263, 466, 388, 387, 386, 385, 384, 398, 362]
EYE_R_LO = [263, 249, 390, 373, 374, 380, 381, 382, 362]
OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176,
        149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
BROWS = [70, 63, 105, 66, 107, 336, 296, 334, 293, 300]

_DETECTOR = None


def _model_path() -> str:
    p = Path(os.getenv("FACE_MODEL", Path.home() / ".cache" / "face_landmarker.task"))
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(MODEL_URL, p)
    return str(p)


def detect(img: np.ndarray, max_faces: int = 4) -> list[np.ndarray]:
    """Renvoie les visages trouvés (tableaux 478x2 en pixels), du plus grand au plus petit."""
    global _DETECTOR
    import mediapipe as mp
    from mediapipe.tasks import python as mpt
    from mediapipe.tasks.python import vision
    if _DETECTOR is None:
        opt = vision.FaceLandmarkerOptions(base_options=mpt.BaseOptions(model_asset_path=_model_path()),
                                           num_faces=max_faces, min_face_detection_confidence=0.2,
                                           min_face_presence_confidence=0.2)
        _DETECTOR = vision.FaceLandmarker.create_from_options(opt)
    h, w = img.shape[:2]
    res = _DETECTOR.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
    faces = [np.array([(p.x * w, p.y * h) for p in lm], dtype=np.float32) for lm in res.face_landmarks]
    faces.sort(key=lambda f: -(np.ptp(f[:, 0]) * np.ptp(f[:, 1])))
    return faces


def _smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0 + 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


class Face:
    """Un visage animable dans une image."""

    def __init__(self, img: np.ndarray, lm: np.ndarray):
        self.lm = lm
        h, w = img.shape[:2]
        self.eye_d = float(np.linalg.norm(lm[33] - lm[263]))
        x0, y0 = lm[:, 0].min(), lm[:, 1].min()
        x1, y1 = lm[:, 0].max(), lm[:, 1].max()
        pad = 0.7 * (x1 - x0)
        self.box = (int(max(0, x0 - pad)), int(max(0, y0 - pad * 1.1)), int(min(w, x1 + pad)), int(min(h, y1 + pad)))
        bx0, by0, bx1, by1 = self.box
        ys, xs = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
        self.xs, self.ys = xs, ys
        # repère de la bouche : u le long des coins, v vers le bas
        L, R = lm[61], lm[291]
        self.mw = float(np.linalg.norm(R - L))
        self.u = (R - L) / (self.mw + 1e-6)
        self.v = np.array([-self.u[1], self.u[0]], dtype=np.float32)
        if self.v[1] < 0:
            self.v = -self.v
        self.mc = (lm[13] + lm[14]) / 2
        du, dv = xs - self.mc[0], ys - self.mc[1]
        self.pu = du * self.u[0] + dv * self.u[1]
        self.pv = du * self.v[0] + dv * self.v[1]
        chin = float((lm[152] - self.mc) @ self.v)
        self.chin = max(chin, 0.6 * self.mw)
        # poids : mâchoire (sous la bouche, jusqu'au menton, dans la largeur du bas du visage)
        jaw_w = float(np.linalg.norm(lm[172] - lm[397])) / 2
        side = 1 - _smoothstep(jaw_w * 0.55, jaw_w * 1.05, np.abs(self.pu))
        below = _smoothstep(-0.02 * self.mw, 0.06 * self.mw, self.pv)
        fade = 1 - _smoothstep(self.chin * 0.95, self.chin * 1.5, self.pv)
        self.w_jaw = (side * below * (1 - 0.2 * np.clip(self.pv / self.chin, 0, 1)) * fade).astype(np.float32)
        lip_up = (1 - _smoothstep(0.0, 0.45 * self.mw, -self.pv)) * (1 - below)
        self.w_up = (lip_up * (1 - _smoothstep(0.5 * self.mw, 0.8 * self.mw, np.abs(self.pu)))).astype(np.float32)
        # coins de la bouche
        dc = np.minimum(np.hypot(self.pu - self.mw / 2, self.pv), np.hypot(self.pu + self.mw / 2, self.pv))
        self.w_corner = (1 - _smoothstep(0.0, 0.45 * self.mw, dc)).astype(np.float32)
        self.sgn = np.sign(self.pu).astype(np.float32)
        # sourcils
        bc = lm[BROWS].mean(axis=0)
        db = np.hypot(xs - bc[0], (ys - bc[1]) * 1.6)
        self.w_brow = (1 - _smoothstep(0.25 * self.eye_d, 0.9 * self.eye_d, db)).astype(np.float32)
        # tête entière (ovale élargi, bords adoucis) pour hochements et inclinaisons
        oval = lm[OVAL]
        c = oval.mean(axis=0)
        rx, ry = np.ptp(oval[:, 0]) / 2 * 1.35, np.ptp(oval[:, 1]) / 2 * 1.3
        r = np.hypot((xs - c[0]) / rx, (ys - (c[1] - 0.1 * ry)) / ry)
        self.w_head = (1 - _smoothstep(0.85, 1.25, r)).astype(np.float32)
        self.pivot = lm[152] + self.v * 0.35 * self.eye_d
        # couleurs échantillonnées : peau (paupière), lèvres, intérieur de bouche
        # couleur des paupières : peau de la pommette (sous l'œil), un peu plus claire
        self.lid_col = [np.clip(self._sample(img, lm[i], r=max(2, int(self.eye_d * 0.03))) * 1.05, 0, 255)
                        for i in (118, 347)]
        self.mouth_dark = np.array([28, 14, 40], dtype=np.float32)
        self.tongue = np.array([80, 70, 175], dtype=np.float32)

    @staticmethod
    def _sample(img, p, r=3):
        x, y = int(p[0]), int(p[1])
        patch = img[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1].reshape(-1, 3).astype(np.float32)
        return patch.mean(axis=0) if len(patch) else np.array([120, 140, 200], np.float32)

    def displacement(self, open_, wide, round_, smile, brow, nod, tilt):
        """Champ de déplacement (dx, dy) de la zone du visage pour l'état donné."""
        d = open_ * self.mw * 0.38
        dx = np.zeros_like(self.xs)
        dy = np.zeros_like(self.ys)
        # mâchoire qui descend + lèvre supérieure qui remonte un peu
        dx += self.v[0] * d * self.w_jaw - self.v[0] * 0.12 * d * self.w_up
        dy += self.v[1] * d * self.w_jaw - self.v[1] * 0.12 * d * self.w_up
        # coins : plus large (wide), resserrés (round), relevés (smile)
        side = (wide * 0.1 - round_ * 0.2) * self.mw * self.sgn * self.w_corner
        lift = -smile * 0.07 * self.mw * self.w_corner
        dx += self.u[0] * side + self.v[0] * lift
        dy += self.u[1] * side + self.v[1] * lift
        # sourcils levés
        dy -= brow * 0.09 * self.eye_d * self.w_brow
        # tête : rotation autour du cou + hochement
        if abs(tilt) > 1e-4 or abs(nod) > 1e-4:
            a = math.radians(tilt)
            px, py = self.xs - self.pivot[0], self.ys - self.pivot[1]
            rx = px * math.cos(a) - py * math.sin(a) - px
            ry = px * math.sin(a) + py * math.cos(a) - py
            dx += rx * self.w_head
            dy += (ry + nod * 0.06 * self.eye_d) * self.w_head
        return dx, dy

    def _d_at(self, p, dx, dy):
        bx0, by0 = self.box[:2]
        x = int(np.clip(p[0] - bx0, 0, dx.shape[1] - 1))
        y = int(np.clip(p[1] - by0, 0, dx.shape[0] - 1))
        return np.array([dx[y, x], dy[y, x]], dtype=np.float32)

    def fwd(self, q, dx, dy):
        """Position après déformation d'un point source q (le champ est défini sur l'image d'arrivée :
        on résout p - D(p) = q par quelques itérations)."""
        p = q.astype(np.float32).copy()
        for _ in range(4):
            p = q + self._d_at(p, dx, dy)
        return p

    def apply(self, frame: np.ndarray, src: np.ndarray, st: dict):
        """Déforme la zone du visage de src vers frame (en place) puis dessine bouche et paupières."""
        bx0, by0, bx1, by1 = self.box
        open_ = st.get("open", 0.0)
        dx, dy = self.displacement(open_, st.get("wide", 0.0), st.get("round", 0.0), st.get("smile", 0.0),
                                   st.get("brow", 0.0), st.get("nod", 0.0), st.get("tilt", 0.0))
        mapx = (self.xs - dx).astype(np.float32)
        mapy = (self.ys - dy).astype(np.float32)
        crop = cv2.remap(src, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        lm = self.lm
        if open_ > 0.04:
            self._mouth(crop, lm, dx, dy, open_)
        for k, (up, lo) in enumerate(((EYE_L_UP, EYE_L_LO), (EYE_R_UP, EYE_R_LO))):
            b = st.get("blink", 0.0)
            if b > 0.05:
                self._lid(crop, lm, up, lo, b, self.lid_col[k], dx, dy)
        frame[by0:by1, bx0:bx1] = crop

    def _local(self, pts):
        return pts - np.array(self.box[:2], dtype=np.float32)

    def _mouth(self, crop, lm, dx, dy, open_):
        up = np.array([self.fwd(lm[i], dx, dy) for i in UP_IN])
        # lèvre du bas : point juste sous la commissure (le repère est sur la ligne de fermeture)
        lo = np.array([self.fwd(lm[i] + self.v * 0.07 * self.mw, dx, dy) - self.v * 0.07 * self.mw for i in LO_IN])
        poly = np.vstack([up, lo[1:-1]])
        S = 4
        h, w = crop.shape[:2]
        mask = np.zeros((h, w), np.uint8)
        cv2.fillPoly(mask, [np.round(self._local(poly) * S).astype(np.int32)], 255, cv2.LINE_AA, shift=2)
        mask = cv2.GaussianBlur(mask, (3, 3), 0).astype(np.float32)[..., None] / 255
        # dégradé intérieur : sombre, langue en bas, dents en haut
        gap = float(np.max(np.linalg.norm(lo[::-1][1:-1] - up[1:-1], axis=1)))
        inner = np.empty_like(crop, dtype=np.float32)
        inner[:] = self.mouth_dark
        teeth = np.zeros((h, w), np.uint8)
        th = min(gap * 0.26, self.mw * 0.09)
        tp = np.vstack([up, (up + self.v * th)[::-1]])
        cv2.fillPoly(teeth, [np.round(self._local(tp) * S).astype(np.int32)], 255, cv2.LINE_AA, shift=2)
        tongue = np.zeros((h, w), np.uint8)
        if gap > self.mw * 0.18:
            c = self._local(lo[len(lo) // 2:len(lo) // 2 + 1].mean(axis=0) - self.v * gap * 0.18)
            cv2.ellipse(tongue, (int(c[0]), int(c[1])), (int(self.mw * 0.28), int(gap * 0.25)),
                        math.degrees(math.atan2(self.u[1], self.u[0])), 0, 360, 255, -1, cv2.LINE_AA)
        tf = cv2.GaussianBlur(teeth, (3, 3), 0).astype(np.float32)[..., None] / 255
        gf = cv2.GaussianBlur(tongue, (9, 9), 0).astype(np.float32)[..., None] / 255
        inner = inner * (1 - gf) + self.tongue * gf
        inner = inner * (1 - tf) + np.array([225, 230, 235], np.float32) * tf
        out = crop.astype(np.float32) * (1 - mask) + inner * mask
        crop[:] = np.clip(out, 0, 255).astype(np.uint8)

    def _lid(self, crop, lm, up_ids, lo_ids, b, col, dx, dy):
        up = np.array([self.fwd(lm[i], dx, dy) for i in up_ids])
        lo = np.array([self.fwd(lm[i], dx, dy) for i in lo_ids])
        # la paupière couvre un peu au-delà du contour détecté (cils)
        c = (up.mean(axis=0) + lo.mean(axis=0)) / 2
        up = c + (up - c) * 1.1 - np.array([0, 0.015 * self.eye_d])
        lo = c + (lo - c) * 1.08
        edge = up + (lo - up) * min(1.0, b)
        poly = np.vstack([up, edge[::-1]])
        h, w = crop.shape[:2]
        mask = np.zeros((h, w), np.uint8)
        cv2.fillPoly(mask, [np.round(self._local(poly) * 4).astype(np.int32)], 255, cv2.LINE_AA, shift=2)
        mask = cv2.GaussianBlur(mask, (5, 5), 0).astype(np.float32)[..., None] / 255
        # paupière : couleur de peau, légèrement plus sombre vers le bas (ombre des cils)
        lid = np.empty_like(crop, dtype=np.float32)
        lid[:] = col
        yy = np.arange(h, dtype=np.float32)[:, None, None]
        top, bot = self._local(up)[:, 1].min(), self._local(edge)[:, 1].max()
        shade = np.clip((yy - top) / max(1.0, bot - top), 0, 1)
        lid = lid * (1 - 0.25 * shade)
        out = crop.astype(np.float32) * (1 - mask) + lid * mask
        crop[:] = np.clip(out, 0, 255).astype(np.uint8)
        pts = np.round(self._local(edge) * 4).astype(np.int32)
        cv2.polylines(crop, [pts], False, (25, 20, 30), max(2, int(self.eye_d * 0.035)), cv2.LINE_AA, shift=2)
