"""Netlik ölçümü, netleştirme ve ışık dağılımı."""
from __future__ import annotations

import cv2
import numpy as np


def netlik_puani(gri: np.ndarray) -> float:
    """Görüntü ne kadar keskin: büyük sayı = daha net.

    Parlaklığa bölünür ki otomatik pozlama değişince puan oynamasın. Küçültme ve
    yumuşatma, yüksek kazançtaki gürültünün 'netlik' sanılmasını önler.
    """
    g = cv2.resize(gri, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA).astype(np.float32)
    g = cv2.GaussianBlur(g, (0, 0), 1.3)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1)
    ort = float(g.mean()) + 10.0
    return float(np.mean(gx * gx + gy * gy)) / (ort * ort) * 1000.0


def odak_kirp(gri: np.ndarray, en=960, boy=720) -> np.ndarray:
    """Netlik için görüntünün ortası, küçültülmeden."""
    h, w = gri.shape[:2]
    en, boy = min(en, w), min(boy, h)
    x, y = (w - en) // 2, (h - boy) // 2
    return gri[y:y + boy, x:x + en]


def bulaniklik(gri: np.ndarray) -> float:
    """0 = keskin, 1 = çok bulanık (ince ayrıntının kaba ayrıntıya oranından)."""
    g = cv2.resize(gri, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA).astype(np.float32)
    g = cv2.GaussianBlur(g, (0, 0), 1.0)
    orta = cv2.GaussianBlur(g, (0, 0), 1.5)
    ince = float(np.sqrt(np.mean((g - orta) ** 2)))
    kaba = float(np.sqrt(np.mean((orta - cv2.GaussianBlur(orta, (0, 0), 5.0)) ** 2)))
    return float(np.clip((0.35 - ince / (kaba + 0.5)) / 0.28, 0.0, 1.0))


class OtoNetlestirme:
    """Görüntü yumuşadıkça gücü artan yazılımsal netleştirme."""
    EN_AZ, EN_COK = 0.3, 1.8

    def __init__(self):
        self.guc = 0.8

    def olc(self, gri: np.ndarray):
        hedef = self.EN_AZ + (self.EN_COK - self.EN_AZ) * bulaniklik(gri)
        self.guc += 0.15 * (hedef - self.guc)   # yavaş izle: kayıtta titreme olmasın

    def uygula(self, bgr: np.ndarray) -> np.ndarray:
        yumusak = cv2.GaussianBlur(bgr, (0, 0), 1.4)
        return cv2.addWeighted(bgr, 1 + self.guc, yumusak, -self.guc, 0)


def vurgula(bgr: np.ndarray) -> np.ndarray:
    """Odaktaki kenarları yeşile boyar (yalnızca önizlemede)."""
    gri = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    kenar = cv2.convertScaleAbs(cv2.Laplacian(gri, cv2.CV_16S, ksize=3))
    esik = max(14.0, float(np.percentile(kenar[::4, ::4], 96)))
    maske = cv2.dilate((kenar > esik).astype(np.uint8), np.ones((2, 2), np.uint8))
    cikti = cv2.addWeighted(bgr, 0.55, np.zeros_like(bgr), 0, 0)
    cikti[maske > 0] = (150, 255, 60)
    return cikti


def isik(ham: np.ndarray) -> dict:
    """Histogram (64 kutu) ile patlayan ve ezilen piksel yüzdesi."""
    k = ham[::4, 1::4]
    h = cv2.calcHist([k], [0], None, [256], [0, 256]).ravel()
    n = max(h.sum(), 1)
    kutu = h.reshape(64, 4).sum(1)
    return {"hist": np.round(kutu / max(kutu[1:-1].max(), 1), 3).clip(0, 1).tolist(),
            "patlayan": round(float(h[254:].sum() / n * 100), 1),
            "karanlik": round(float(h[:3].sum() / n * 100), 1)}
