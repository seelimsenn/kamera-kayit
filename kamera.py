"""Basler kamera motoru.

Kameraya yalnızca tek bir iş parçacığı dokunur (Kamera._dongu). Dışarıdan gelen
her ayar isteği kuyruğa girer ve iki kare arasında uygulanır; böylece kayıt
sürerken ayar değiştirmek kamerayı kilitlemez.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass

import cv2
import numpy as np
from pypylon import genicam, pylon

# Basler'ın Bayer adlandırması ile OpenCV'ninki çaprazdır (BG <-> RG).
# Eşleme gerçek kamerada pylon dönüştürücüsüyle karşılaştırılarak doğrulandı.
BAYER = {
    "BayerBG8": cv2.COLOR_BayerRG2BGR,
    "BayerRG8": cv2.COLOR_BayerBG2BGR,
    "BayerGB8": cv2.COLOR_BayerGR2BGR,
    "BayerGR8": cv2.COLOR_BayerGB2BGR,
}
EMULATOR = "BaslerCamEmu"
POZLAMA_TAVAN = 1_000_000.0  # µs


@dataclass
class Kare:
    ham: np.ndarray
    bicim: str
    zaman_ns: int
    no: int

    def bgr(self) -> np.ndarray:
        if self.bicim in BAYER:
            return cv2.cvtColor(self.ham, BAYER[self.bicim])
        return cv2.cvtColor(self.ham, cv2.COLOR_GRAY2BGR)


class KameraHatasi(RuntimeError):
    """Kullanıcıya olduğu gibi gösterilebilecek hata."""


def roi_oturt(x, y, w, h, sinir: dict) -> dict:
    """İstenen kutuyu sensöre sığdırır ve kameranın adımlarına yuvarlar."""
    W, H = sinir["genislik"], sinir["yukseklik"]
    aw, ah = sinir["adim_w"], sinir["adim_h"]
    ax, ay = sinir["adim_x"], sinir["adim_y"]
    w = min(max(round(w / aw) * aw, sinir["min_w"]), W)
    h = min(max(round(h / ah) * ah, sinir["min_h"]), H)
    x = min(max(round(x / ax) * ax, 0), (W - w) // ax * ax)
    y = min(max(round(y / ay) * ay, 0), (H - h) // ay * ay)
    return {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}


def _yukari_kat(deger: int, adim: int) -> int:
    return -(-deger // adim) * adim


class Kamera:
    VARSAYILAN = {
        "oto_pozlama": True,
        "oto_kazanc": True,
        "hedef_parlaklik": 50,      # yüzde
        "pozlama": 10_000.0,        # µs
        "kazanc": 0.0,              # dB
        "oto_beyaz": True,
        "fps": 30.0,
        "fps_en_yuksek": False,
        "yatay_cevir": False,
        "dikey_cevir": False,
    }

    def __init__(self, ayarlar: dict | None = None, roi: dict | None = None, deneme=False):
        self.deneme = deneme
        self.ayar = {**self.VARSAYILAN, **{k: v for k, v in (ayarlar or {}).items() if k in self.VARSAYILAN}}
        self.roi_istek = roi            # None: tüm sensör
        self.roi_duzenle = False
        self.durum = "araniyor"         # araniyor | usb2 | mesgul | hazir
        self.bilgi: dict = {}
        self.sinir: dict = {}
        self.canli: dict = {}
        self.son: Kare | None = None
        self.yeni_kare = threading.Condition()
        self.roi: dict | None = None    # kameranın şu an gönderdiği bölge
        self.akis_basi = 0.0
        self.kare_alici = None          # kayıt sürerken her kareyi alan işlev
        self.kilitli = False            # kayıt sürerken ROI ve hız değişmez
        self.kayip = 0                  # kameradan bilgisayara gelirken düşen kare
        self._olcum: deque = deque(maxlen=240)
        self._is: queue.Queue = queue.Queue()
        self._dur = threading.Event()
        self._cam: pylon.InstantCamera | None = None
        self._son_no = None
        self._ip = threading.Thread(target=self._dongu, name="kamera", daemon=True)

    # ---------- dış arayüz ----------
    def baslat(self):
        self._ip.start()

    def kapat(self):
        self._dur.set()
        self._ip.join(timeout=5)

    def yap(self, islev, *arg, sure=8):
        """İşlevi kamera iş parçacığında çalıştırıp sonucunu döndürür."""
        if self.durum != "hazir":
            raise KameraHatasi("Kamera bağlı değil.")
        f: Future = Future()
        self._is.put((f, islev, arg))
        try:
            return f.result(timeout=sure)
        except genicam.GenericException as e:
            raise KameraHatasi(f"Kamera bu ayarı kabul etmedi: {_kisa(e)}") from e
        except TimeoutError as e:
            raise KameraHatasi("Kamera zamanında yanıt vermedi.") from e

    def ayarla(self, degisen: dict):
        bilinmeyen = set(degisen) - set(self.VARSAYILAN)
        if bilinmeyen:
            raise KameraHatasi(f"Bilinmeyen ayar: {', '.join(sorted(bilinmeyen))}")
        if self.kilitli and {"fps", "fps_en_yuksek", "yatay_cevir", "dikey_cevir"} & set(degisen):
            raise KameraHatasi("Kayıt sürerken FPS ve görüntü yönü değişmez. Önce kaydı durdur.")
        self.yap(self._ayarla, degisen)

    def roi_ayarla(self, roi: dict | None):
        if self.kilitli:
            raise KameraHatasi("Kayıt sürerken ROI değişmez. Önce kaydı durdur.")
        self.yap(self._roi_ayarla, roi)

    def roi_duzenlemeye_gec(self, acik: bool):
        if self.kilitli:
            raise KameraHatasi("Kayıt sürerken ROI değişmez. Önce kaydı durdur.")
        self.yap(self._roi_duzenle, acik)

    def olculen_fps(self) -> float:
        o = list(self._olcum)
        if len(o) < 2:
            return 0.0
        bas = o[-1] - 2.0               # son iki saniye
        o = [t for t in o if t >= bas]
        return (len(o) - 1) / (o[-1] - o[0]) if len(o) > 1 and o[-1] > o[0] else 0.0

    # ---------- düğüm yardımcıları ----------
    def _d(self, *adlar):
        """Verilen adlardan kamerada gerçekten bulunan ilk düğüm (yoksa None)."""
        nm = self._cam.GetNodeMap()
        for ad in adlar:
            n = nm.GetNode(ad)
            if n is not None and genicam.IsAvailable(n):
                return n
        return None

    def _oku(self, *adlar, yoksa=None):
        n = self._d(*adlar)
        return n.GetValue() if n is not None and genicam.IsReadable(n) else yoksa

    def _yaz(self, ad, deger) -> bool:
        n = self._d(*([ad] if isinstance(ad, str) else ad))
        if n is None or not genicam.IsWritable(n):
            return False
        if hasattr(n, "GetSymbolics"):
            if deger not in n.GetSymbolics():
                return False
            n.FromString(deger)
        elif hasattr(n, "GetMin"):
            deger = min(max(deger, n.GetMin()), n.GetMax())
            if isinstance(n, genicam.IInteger):
                adim = n.GetInc()
                deger = int((int(deger) - n.GetMin()) // adim * adim + n.GetMin())
            n.SetValue(deger)
        else:
            n.SetValue(deger)
        return True

    # ---------- bağlantı ----------
    def _dongu(self):
        while not self._dur.is_set():
            try:
                if self._cam is None:
                    if not self._baglan():
                        self._dur.wait(1.0)
                        continue
                self._tur()
            except genicam.GenericException as e:
                print("Kamera bağlantısı koptu:", _kisa(e), flush=True)
                self._birak()
                self._dur.wait(0.5)
            except Exception as e:      # tek bir hata kamerayı öldürmesin
                print("Beklenmeyen kamera hatası:", repr(e), flush=True)
                self._birak()
                self._dur.wait(1.0)
        self._birak()

    def _baglan(self) -> bool:
        tl = pylon.TlFactory.GetInstance()
        aygitlar = [d for d in tl.EnumerateDevices() if (d.GetDeviceClass() == EMULATOR) == self.deneme]
        if not aygitlar:
            self.durum = "araniyor"
            return False
        a = aygitlar[0]
        self.bilgi = {"model": a.GetModelName(), "seri": a.GetSerialNumber(), "deneme": self.deneme}
        try:
            cam = pylon.InstantCamera(tl.CreateDevice(a))
            cam.Open()
        except genicam.GenericException as e:
            self.durum = "usb2" if "USB 2.0" in str(e) else "mesgul"
            return False
        self._cam = cam
        self._hazirla()
        self._basla()
        self.durum = "hazir"
        print("Kamera hazır:", self.bilgi["model"], self.bilgi["seri"], flush=True)
        return True

    def _birak(self):
        self.durum = "araniyor"
        cam, self._cam = self._cam, None
        if cam is not None:
            for kapat in (cam.StopGrabbing, cam.Close, cam.DestroyDevice):
                try:
                    kapat()
                except Exception:
                    pass
        while not self._is.empty():
            f, *_ = self._is.get_nowait()
            f.set_exception(KameraHatasi("Kamera bağlantısı koptu."))
        self.roi_duzenle = False
        self._olcum.clear()

    def _hazirla(self):
        """Kamerayı bilinen bir başlangıca getirir, sınırlarını öğrenir."""
        c = self._cam
        if self._yaz("UserSetSelector", "Default"):
            try:
                c.UserSetLoad.Execute()
            except genicam.GenericException:
                pass
        c.MaxNumBuffer.Value = 40
        # Tek kabloda tek kamera var; USB hattının tamamını kullan.
        n = self._d("DeviceLinkThroughputLimit")
        if n is not None:
            self._yaz("DeviceLinkThroughputLimit", n.GetMax())
        pf = self._d("PixelFormat")
        secenek = pf.GetSymbolics()
        renkli = "BayerBG8" in secenek or any(b in secenek for b in BAYER)
        if not self.deneme and renkli:
            pf.FromString(next(b for b in BAYER if b in secenek))
        else:
            pf.FromString("Mono8")
            renkli = False
        for eksen in ("OffsetX", "OffsetY"):
            self._yaz(eksen, 0)
        g, y = self._d("Width"), self._d("Height")
        ox, oy = self._d("OffsetX"), self._d("OffsetY")
        W, H = int(self._oku("WidthMax")), int(self._oku("HeightMax"))
        if self.deneme:                 # emülatörün 4096'lık sensörünü gerçeğe benzet
            W, H = 2592, 2048
        # Video için kenarlar çift sayı olmalı; Bayer deseni de çift kaydırma ister.
        cift = lambda i: i if i % 2 == 0 else i * 2
        aw, ah = cift(int(g.GetInc())), cift(int(y.GetInc()))
        en_az = 64                      # daha küçük karede donanım kodlayıcı çalışmıyor
        self.sinir = {
            "genislik": W // aw * aw, "yukseklik": H // ah * ah,
            "adim_w": aw, "adim_h": ah,
            "adim_x": cift(int(ox.GetInc())), "adim_y": cift(int(oy.GetInc())),
            "min_w": _yukari_kat(max(int(g.GetMin()), en_az), aw),
            "min_h": _yukari_kat(max(int(y.GetMin()), en_az), ah),
        }
        poz, kaz = self._d("ExposureTime", "ExposureTimeAbs"), self._d("Gain")
        hedef = self._d("AutoTargetBrightness")
        self.sinir.update({
            "pozlama": [poz.GetMin(), min(poz.GetMax(), POZLAMA_TAVAN)],
            "kazanc": [kaz.GetMin(), kaz.GetMax()] if kaz is not None else None,
            "hedef": [round(hedef.GetMin() * 100), round(hedef.GetMax() * 100)] if hedef is not None else None,
        })
        self.bilgi.update({
            "renkli": renkli,
            "oto_pozlama": self._d("ExposureAuto") is not None,
            "oto_kazanc": self._d("GainAuto") is not None,
            "oto_beyaz": renkli and self._d("BalanceWhiteAuto") is not None,
            "usb3": self._oku("BslUSBSpeedMode", yoksa="") == "SuperSpeed",
        })
        # Hareketli parçada bulanıklık olmasın diye önce pozlama, sonra kazanç artsın.
        self._yaz("AutoFunctionProfile", "MinimizeGain")
        self._yaz("AutoFunctionROIUseWhiteBalance", True)

        if self.roi_istek:
            self.roi_istek = roi_oturt(*(self.roi_istek[k] for k in "xywh"), self.sinir)
        self._roi_yaz(self.roi_istek)
        self._tavan_olc()
        self._ayarla(self.ayar)

    def _basla(self):
        self._son_no = None
        self._olcum.clear()
        self.akis_basi = time.monotonic()
        self._cam.StartGrabbing(pylon.GrabStrategy_OneByOne)

    # ---------- ana tur ----------
    def _tur(self):
        while True:
            try:
                f, islev, arg = self._is.get_nowait()
            except queue.Empty:
                break
            try:
                f.set_result(islev(*arg))
            except Exception as e:
                f.set_exception(e)
        c = self._cam
        if c.IsCameraDeviceRemoved():
            raise genicam.RuntimeException("Kamera söküldü")
        r = c.RetrieveResult(150, pylon.TimeoutHandling_Return)
        if r is not None and r.IsValid():
            if r.GrabSucceeded():
                no = r.BlockID
                if self._son_no is not None and no > self._son_no + 1:
                    self.kayip += no - self._son_no - 1
                self._son_no = no
                kare = Kare(r.Array, self._bicim, r.TimeStamp, no)
                self._olcum.append(time.monotonic())
                alici = self.kare_alici
                if alici is not None:
                    alici(kare)
                with self.yeni_kare:
                    self.son = kare
                    self.yeni_kare.notify_all()
            else:
                self.kayip += 1
            r.Release()
        simdi = time.monotonic()
        if simdi - self.canli.get("_an", 0) > 0.25:
            self._canli_oku(simdi)

    def _canli_oku(self, an):
        self.canli = {
            "_an": an,
            "pozlama": self._oku("ExposureTime", "ExposureTimeAbs", yoksa=0.0),
            "kazanc": self._oku("Gain", yoksa=0.0),
            "sicaklik": self._oku("DeviceTemperature"),
            "fps_verilen": self._verilen_fps(),
        }

    def _verilen_fps(self) -> float:
        return float(self._oku("ResultingFrameRate", "ResultingFrameRateAbs", yoksa=self.ayar["fps"]))

    # ---------- ayarlar (kamera iş parçacığında) ----------
    def _ayarla(self, degisen: dict):
        a = self.ayar
        a.update(degisen)
        if self.sinir["kazanc"]:
            a["kazanc"] = min(max(float(a["kazanc"]), self.sinir["kazanc"][0]), self.sinir["kazanc"][1])
        a["pozlama"] = min(max(float(a["pozlama"]), self.sinir["pozlama"][0]), self.sinir["pozlama"][1])

        # Elle ayara dönerken otomatiğin bulduğu değerden devam et: görüntü sıçramasın.
        if degisen.get("oto_pozlama") is False and "pozlama" not in degisen:
            a["pozlama"] = float(self._oku("ExposureTime", "ExposureTimeAbs", yoksa=a["pozlama"]))
        if degisen.get("oto_kazanc") is False and "kazanc" not in degisen:
            a["kazanc"] = float(self._oku("Gain", yoksa=a["kazanc"]))

        if {"yatay_cevir", "dikey_cevir"} & set(degisen):
            # Bazı modellerde yalnızca akış durmuşken yazılabiliyor.
            akiyor = self._cam.IsGrabbing()
            if akiyor:
                self._cam.StopGrabbing()
            self._yaz("ReverseX", bool(a["yatay_cevir"]))
            self._yaz("ReverseY", bool(a["dikey_cevir"]))
            self._bicim = self._oku_bicim()
            if akiyor:
                self._basla()

        if not a["oto_pozlama"]:
            self._yaz("ExposureAuto", "Off")
            if self.kilitli:            # kayıtta hız sabit kalsın
                a["pozlama"] = min(a["pozlama"], self._pozlama_tavani(self.canli.get("fps_verilen") or a["fps"]))
            self._yaz(("ExposureTime", "ExposureTimeAbs"), a["pozlama"])
        if not a["oto_kazanc"]:
            self._yaz("GainAuto", "Off")
            self._yaz("Gain", a["kazanc"])
        self._yaz("AutoTargetBrightness", a["hedef_parlaklik"] / 100)
        if self.bilgi.get("oto_beyaz"):
            self._yaz("BalanceWhiteAuto", "Continuous" if a["oto_beyaz"] else "Off")
        if not self.kilitli:
            self._hiz_ayarla()
        if a["oto_pozlama"]:
            self._yaz("ExposureAuto", "Continuous")
        if a["oto_kazanc"]:
            self._yaz("GainAuto", "Continuous")

    @staticmethod
    def _pozlama_tavani(fps: float) -> float:
        # Kare süresini aşan pozlama hızı düşürür; küçük bir pay bırak.
        return max(0.92e6 / max(fps, 0.5), 100.0)

    def _tavan_olc(self):
        """Bu ROI ile ulaşılabilen en yüksek hızlar. Yalnızca akış durmuşken çağrılır."""
        self._yaz("ExposureAuto", "Off")        # çağıran taraf otomatiği geri açar
        onceki = self._oku("ExposureTime", "ExposureTimeAbs")
        self._yaz(("ExposureTime", "ExposureTimeAbs"), 200.0)   # ölçümü uzun pozlama bozmasın
        self._yaz("AcquisitionFrameRateEnable", False)
        self._yaz("SensorReadoutMode", "Normal")
        self._okuma = "Normal"
        self._normal_tavan = 60.0 if self.deneme else self._verilen_fps()
        tavan = self._normal_tavan
        if self._yaz("SensorReadoutMode", "Fast") and not self.deneme:
            tavan = self._verilen_fps()
            self._yaz("SensorReadoutMode", "Normal")
        self.sinir["fps_en_yuksek"] = round(tavan, 2)
        self._yaz(("ExposureTime", "ExposureTimeAbs"), onceki)

    def _hiz_ayarla(self):
        a = self.ayar
        tavan = self.sinir["fps_en_yuksek"]
        a["fps"] = round(max(float(a["fps"]), 1.0), 2)
        hedef = tavan if a["fps_en_yuksek"] else min(a["fps"], tavan)
        # Hızlı okuma yalnızca gerektiğinde: normal okuma biraz daha temiz görüntü verir.
        okuma = "Fast" if hedef > self._normal_tavan else "Normal"
        if okuma != self._okuma:
            akiyor = self._cam.IsGrabbing()     # bu ayar akış sürerken yazılamıyor
            if akiyor:
                self._cam.StopGrabbing()
            self._yaz("SensorReadoutMode", okuma)
            self._okuma = okuma
            if akiyor:
                self._basla()
        self._yaz(("AcquisitionFrameRate", "AcquisitionFrameRateAbs"), hedef)
        self._yaz("AcquisitionFrameRateEnable", True)
        tavan_us = self._pozlama_tavani(hedef)
        self._yaz("AutoExposureTimeUpperLimit", tavan_us)
        if a["oto_pozlama"] and self._oku("ExposureTime", "ExposureTimeAbs") > tavan_us:
            self._yaz("ExposureAuto", "Off")    # otomatik tekrar _ayarla/_roi_uygula içinde açılır
            self._yaz(("ExposureTime", "ExposureTimeAbs"), tavan_us)
        self.canli["fps_verilen"] = self._verilen_fps()

    def _oku_bicim(self) -> str:
        return self._d("PixelFormat").ToString()

    def _roi_yaz(self, roi: dict | None):
        s = self.sinir
        r = roi or {"x": 0, "y": 0, "w": s["genislik"], "h": s["yukseklik"]}
        for ad, d in (("OffsetX", 0), ("OffsetY", 0), ("Width", r["w"]), ("Height", r["h"]),
                      ("OffsetX", r["x"]), ("OffsetY", r["y"])):
            self._yaz(ad, d)
        # Otomatik parlaklık ve beyaz dengesi yalnızca kaydedilen alana baksın.
        for ad, d in (("AutoFunctionROIOffsetX", 0), ("AutoFunctionROIOffsetY", 0),
                      ("AutoFunctionROIWidth", r["w"]), ("AutoFunctionROIHeight", r["h"])):
            self._yaz(ad, d)
        self._bicim = self._oku_bicim()
        self.roi = {"x": int(self._oku("OffsetX")), "y": int(self._oku("OffsetY")),
                    "w": int(self._oku("Width")), "h": int(self._oku("Height"))}

    def _roi_uygula(self, roi):
        self._cam.StopGrabbing()
        try:
            self._roi_yaz(roi)
            self._tavan_olc()
            self._hiz_ayarla()
            if self.ayar["oto_pozlama"]:
                self._yaz("ExposureAuto", "Continuous")
        finally:
            self._basla()

    def _roi_ayarla(self, roi):
        if roi is not None:
            roi = roi_oturt(roi["x"], roi["y"], roi["w"], roi["h"], self.sinir)
            if (roi["w"], roi["h"]) == (self.sinir["genislik"], self.sinir["yukseklik"]):
                roi = None
        self.roi_istek = roi
        self.roi_duzenle = False
        self._roi_uygula(roi)

    def _roi_duzenle(self, acik):
        if acik == self.roi_duzenle:
            return
        self.roi_duzenle = acik
        self._roi_uygula(None if acik else self.roi_istek)


def _kisa(e) -> str:
    return str(e).split(" : ")[0].strip()[:200]
