"""Video kaydı: kareler kuyruğa girer, ayrı iş parçacığında ffmpeg'e yazılır."""
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from goruntu import OtoNetlestirme
from kamera import Kare

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
KUYRUK_SINIRI = 1_500_000_000       # bayt; dolarsa kare düşer ve sayılır
EN_AZ_BOS_ALAN = 2_000_000_000      # bayt; altına inince kayıt kendini durdurur

_RENK = ["-colorspace", "smpte170m", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def _h264(q):
    return ["-c:v", "h264_videotoolbox", "-q:v", str(q), "-allow_sw", "1", *_RENK, "-movflags", "+faststart"]


# Sıra düşükten en yükseğe. bpp: piksel başına yaklaşık bit, yalnız ilk tahmin için.
KALITELER = {
    "dusuk": {"ad": "Düşük", "uzanti": ".mp4", "piksel": "yuv420p", "olcek": 0.5, "arg": _h264(68), "bpp": 0.08,
              "aciklama": "Yarı çözünürlük, çok küçük dosya. Hızlı paylaşım için."},
    "orta": {"ad": "Orta", "uzanti": ".mp4", "piksel": "yuv420p", "olcek": 1, "arg": _h264(72), "bpp": 0.15,
             "aciklama": "Tam çözünürlük, küçük dosya. Uzun kayıtlar için."},
    "yuksek": {"ad": "Yüksek", "uzanti": ".mp4", "piksel": "yuv420p", "olcek": 1, "arg": _h264(80), "bpp": 0.4,
               "aciklama": "Ayrıntı korunur, her yerde açılır. Çoğu POC için doğru seçim."},
    "cok_yuksek": {"ad": "Çok yüksek", "uzanti": ".mov", "piksel": "bgr0", "olcek": 1, "bpp": 3.6,
                   "arg": ["-c:v", "prores_videotoolbox", "-profile:v", "hq"],
                   "aciklama": "ProRes 422 HQ. Gözle kayıpsız, büyük dosya."},
    "en_yuksek": {"ad": "En yüksek", "uzanti": ".mkv", "piksel": "bgr24", "olcek": 1, "bpp": 10.0,
                  "arg": ["-c:v", "libx264rgb", "-preset", "ultrafast", "-qp", "0"],
                  "aciklama": "Kayıpsız: her piksel aynen saklanır. Çok büyük dosya, VLC ile açılır."},
}


def dosya_adi(ad: str) -> str:
    ad = re.sub(r"[^\w\- ]+", "", ad, flags=re.UNICODE).strip().replace(" ", "-")
    return ad[:60].strip("-") or "kayit"


def yeni_yol(klasor: Path, ad: str, uzanti: str) -> Path:
    an = datetime.now()
    gun = klasor / an.strftime("%Y-%m-%d")
    gun.mkdir(parents=True, exist_ok=True)
    taban = f"{dosya_adi(ad)}_{an.strftime('%H%M%S')}"
    yol, i = gun / (taban + uzanti), 2
    while yol.exists():
        yol, i = gun / f"{taban}_{i}{uzanti}", i + 1
    return yol


class Kayit:
    def __init__(self, klasor: Path, ad: str, kalite: str, boyut: tuple[int, int], fps: float,
                 netlestirme: OtoNetlestirme | None, bilgi: dict, sure_siniri: float = 0):
        self.k = KALITELER[kalite]
        self.w, self.h = boyut
        self.cw, self.ch = (int(d * self.k["olcek"]) // 2 * 2 for d in boyut)
        self.fps = fps
        self.netlestirme = netlestirme
        self.sure_siniri = sure_siniri
        self.yol = yeni_yol(klasor, ad, self.k["uzanti"])
        self.gecici = self.yol.with_name("." + self.yol.stem + ".kaydediliyor" + self.yol.suffix)
        self.bilgi = {**bilgi, "kalite": self.k["ad"], "kayit_boyutu": [self.cw, self.ch]}
        self.hata: str | None = None
        self.bitis_nedeni = "elle"
        self.yazilan = 0
        self.dusen = 0
        self.kamera_kaybi = 0
        self._zaman: list[tuple[int, int]] = []
        self._kuyruk: deque[Kare] = deque()
        self._bayt = 0
        self._kosul = threading.Condition()
        self._bitti = False
        self.basladi = datetime.now()
        self.t0 = time.monotonic()
        self.t1: float | None = None
        self._gunluk = self.gecici.with_suffix(".log")
        komut = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
                 "-pix_fmt", self.k["piksel"], "-s", f"{self.cw}x{self.ch}", "-r", f"{fps:.4f}",
                 "-i", "-", "-an", *self.k["arg"], str(self.gecici)]
        self._gf = open(self._gunluk, "wb")
        try:
            self._p = subprocess.Popen(komut, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._gf)
        except OSError:
            self._gf.close()
            self._gunluk.unlink(missing_ok=True)
            raise
        self._ip = threading.Thread(target=self._yaz, name="kayit", daemon=True)
        self._ip.start()

    # ---------- kamera iş parçacığı ----------
    def al(self, kare: Kare):
        with self._kosul:
            if self._bitti or self.hata:
                return
            if self._bayt + kare.ham.nbytes > KUYRUK_SINIRI:
                self.dusen += 1
                return
            self._kuyruk.append(kare)
            self._bayt += kare.ham.nbytes
            self._kosul.notify()

    # ---------- yazıcı iş parçacığı ----------
    def _cevir(self, kare: Kare) -> np.ndarray:
        g = kare.bgr()
        if self.netlestirme is not None:
            g = self.netlestirme.uygula(g)
        if (self.cw, self.ch) != (self.w, self.h):
            g = cv2.resize(g, (self.cw, self.ch), interpolation=cv2.INTER_AREA)
        if self.k["piksel"] == "yuv420p":
            return cv2.cvtColor(g, cv2.COLOR_BGR2YUV_I420)
        if self.k["piksel"] == "bgr0":
            return cv2.cvtColor(g, cv2.COLOR_BGR2BGRA)
        return g

    def _yaz(self):
        try:
            while True:
                with self._kosul:
                    while not self._kuyruk and not self._bitti:
                        self._kosul.wait()
                    if not self._kuyruk:
                        break
                    kare = self._kuyruk.popleft()
                    self._bayt -= kare.ham.nbytes
                self._p.stdin.write(memoryview(np.ascontiguousarray(self._cevir(kare))).cast("B"))
                self.yazilan += 1
                self._zaman.append((kare.no, kare.zaman_ns))
        except (BrokenPipeError, OSError):
            self.hata = "Video dosyaya yazılamadı."
        except Exception as e:
            self.hata = f"Kayıt hatası: {e}"
        finally:
            with self._kosul:
                self._kuyruk.clear()
                self._bayt = 0
            try:
                self._p.stdin.close()
            except OSError:
                pass

    # ---------- durum ----------
    @property
    def sure(self) -> float:
        return (self.t1 or time.monotonic()) - self.t0

    def boyut_bayt(self) -> int:
        try:
            return self.gecici.stat().st_size
        except OSError:
            return 0

    def kuyruk_orani(self) -> float:
        return self._bayt / KUYRUK_SINIRI

    # ---------- bitiş ----------
    def bitir(self) -> dict:
        """Kuyruktakileri yazar, dosyayı kapatır, bilgi dosyalarını üretir."""
        self.t1 = self.t1 or time.monotonic()
        with self._kosul:
            self._bitti = True
            self._kosul.notify_all()
        self._ip.join()
        kod = self._p.wait()
        self._gf.close()
        gunluk = self._gunluk.read_text(errors="replace").strip()
        self._gunluk.unlink(missing_ok=True)
        if kod != 0 or not self.yazilan:
            self.hata = self.hata or ("Hiç kare gelmedi." if not self.yazilan else "Video dosyası tamamlanamadı.")
            if gunluk:
                print("ffmpeg:", gunluk, flush=True)
            if not self.yazilan:
                self.gecici.unlink(missing_ok=True)
                return {"hata": self.hata}
        gercek = self._gercek_fps()
        if gercek and kod == 0 and abs(gercek / self.fps - 1) > 0.005:
            self._hizi_duzelt(gercek)
        self.gecici.rename(self.yol)
        ozet = {
            "dosya": self.yol.name,
            "baslangic": self.basladi.isoformat(timespec="seconds"),
            "kare": self.yazilan,
            "fps": round(gercek or self.fps, 3),
            "sure_sn": round(self.yazilan / (gercek or self.fps), 3),
            "dusen_kare": self.dusen + self.kamera_kaybi,
            "bitis": self.bitis_nedeni,
            "hata": self.hata,
            **self.bilgi,
        }
        self.yol.with_suffix(".json").write_text(json.dumps(ozet, ensure_ascii=False, indent=2))
        with open(self.yol.with_suffix(".csv"), "w", newline="") as f:
            y = csv.writer(f)
            y.writerow(["video_karesi", "kamera_kare_no", "zaman_ms"])
            t0 = self._zaman[0][1]
            y.writerows([i, no, round((t - t0) / 1e6, 3)] for i, (no, t) in enumerate(self._zaman))
        return ozet

    def _gercek_fps(self) -> float | None:
        """Kameranın kendi saatinden ortalama hız (düşen kareler dahil süre)."""
        if len(self._zaman) < 10:
            return None
        sn = (self._zaman[-1][1] - self._zaman[0][1]) / 1e9
        return (len(self._zaman) - 1) / sn if sn > 0 else None

    def _hizi_duzelt(self, gercek: float):
        """Videoyu yeniden kodlamadan doğru oynatma hızına getirir."""
        duz = self.gecici.with_name(self.gecici.stem + "-hiz" + self.gecici.suffix)
        r = subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-itsscale", f"{self.fps / gercek:.8f}",
                            "-i", str(self.gecici), "-c", "copy", str(duz)], capture_output=True)
        if r.returncode == 0:
            duz.replace(self.gecici)
        else:
            duz.unlink(missing_ok=True)
