"""Arayüz ile kamera arasındaki yerel sunucu (yalnızca bu bilgisayardan erişilir)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import struct
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import cv2
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import goruntu
from kamera import Kamera, KameraHatasi
from kayit import EN_AZ_BOS_ALAN, KALITELER, Kayit, yeni_yol

KOK = Path(__file__).resolve().parent
AYAR_DOSYASI = Path(os.environ.get("KAYIT_AYAR", KOK / "son_ayarlar.json"))
ONIZLEME_EN = 1440
ONIZLEME_FPS = 25
MEDYA = {".mp4", ".mov", ".mkv", ".png"}


class Uygulama:
    """Kamera, önizleme ve kaydı bir arada tutar."""

    GENEL = {"kalite": "yuksek", "kayit_adi": "", "sure_siniri": 0, "oto_netlestirme": False,
             "netlik_vurgusu": False, "tema": "acik", "klasor": str(KOK / "kayitlar")}

    def __init__(self, deneme=False):
        kayitli = {}
        if AYAR_DOSYASI.exists():
            try:
                kayitli = json.loads(AYAR_DOSYASI.read_text())
            except ValueError:
                pass
        self.genel = {**self.GENEL, **{k: v for k, v in kayitli.get("genel", {}).items() if k in self.GENEL}}
        if self.genel["kalite"] not in KALITELER:
            self.genel["kalite"] = "yuksek"
        self.kamera = Kamera(kayitli.get("kamera"), kayitli.get("roi"), deneme)
        self.netlestirme = goruntu.OtoNetlestirme()
        self.kayit: Kayit | None = None
        self.bitiyor = False
        self.son_kayit: dict | None = None
        self.kayit_no = 0               # arayüz listeyi ne zaman yenileyeceğini bilsin
        self.yakin: tuple[float, float] | None = None   # 1:1 bakış merkezi (0-1)
        self.netlik = {"puan": 0.0, "tepe": 0.0}
        self.isik = {"hist": [], "patlayan": 0, "karanlik": 0}
        self.jpeg: bytes | None = None
        self.jpeg_no = 0
        self.izleyen = 0
        self._kilit = threading.RLock()
        self._sakla_kilidi = threading.Lock()
        self._dur = threading.Event()
        self._ipler = [threading.Thread(target=self._onizle, name="onizleme", daemon=True),
                       threading.Thread(target=self._gozcu, name="gozcu", daemon=True)]

    def baslat(self):
        self.kamera.baslat()
        for ip in self._ipler:
            ip.start()

    def kapat(self):
        if self.kayit and not self.bitiyor:
            self.kaydi_durdur("uygulama kapandı")
        while self.bitiyor:
            time.sleep(0.05)
        self._dur.set()
        self.kamera.kapat()

    def sakla(self):
        veri = {"genel": self.genel, "kamera": self.kamera.ayar, "roi": self.kamera.roi_istek}
        with self._sakla_kilidi:        # aynı anda gelen iki istek dosyada çakışmasın
            gecici = AYAR_DOSYASI.with_suffix(".tmp")
            gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2))
            gecici.replace(AYAR_DOSYASI)

    # ---------- önizleme ----------
    def _onizle(self):
        son_no, sayac = None, 0
        while not self._dur.is_set():
            bas = time.monotonic()
            k = self.kamera
            with k.yeni_kare:
                k.yeni_kare.wait_for(lambda: k.son is not None and k.son.no != son_no, timeout=0.5)
                kare = k.son
            if kare is None or kare.no == son_no:
                continue
            son_no = kare.no
            if not self.izleyen and not self.kayit:
                continue
            try:
                self._onizleme_uret(kare, sayac)
            except Exception as e:
                print("Önizleme hatası:", repr(e), flush=True)
            sayac += 1
            kalan = 1 / ONIZLEME_FPS - (time.monotonic() - bas)
            if kalan > 0:
                self._dur.wait(kalan)

    def _onizleme_uret(self, kare, sayac):
        g = kare.bgr()
        gri = goruntu.odak_kirp(cv2.cvtColor(g, cv2.COLOR_BGR2GRAY))
        if gri.mean() > 12:             # karanlık karede netlik ölçümü anlamsız
            p = goruntu.netlik_puani(gri)
            n = self.netlik
            n["puan"] = p if not n["puan"] else n["puan"] + 0.35 * (p - n["puan"])
            # Akış yeni başladıysa pozlama daha oturmamıştır; o anki puan tepe sayılmaz.
            oturdu = time.monotonic() - self.kamera.akis_basi > 2
            n["tepe"] = max(n["tepe"], n["puan"]) if oturdu else n["puan"]
        if sayac % 5 == 0:
            self.isik = goruntu.isik(kare.ham)
        if self.genel["oto_netlestirme"]:
            if sayac % 3 == 0:
                self.netlestirme.olc(gri)
            g = self.netlestirme.uygula(g)
        H, W = g.shape[:2]
        x = y = 0
        w, h = W, H
        yakin = self.yakin
        if yakin:                       # merkezin çevresini gerçek pikselle göster
            w, h = min(W, 960), min(H, int(960 * H / W))
            x = int(min(max(yakin[0] * W - w / 2, 0), W - w))
            y = int(min(max(yakin[1] * H - h / 2, 0), H - h))
            g = g[y:y + h, x:x + w]
        elif W > ONIZLEME_EN:
            g = cv2.resize(g, (ONIZLEME_EN, round(ONIZLEME_EN * H / W)), interpolation=cv2.INTER_AREA)
        if self.genel["netlik_vurgusu"]:
            g = goruntu.vurgula(g)
        ok, b = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if ok:
            # Başlık: tam kare boyutu ve gösterilen bölge.
            self.jpeg = struct.pack("<6H", W, H, x, y, w, h) + b.tobytes()
            self.jpeg_no += 1

    def netlik_sifirla(self):
        self.netlik = {"puan": 0.0, "tepe": 0.0}

    # ---------- kayıt ----------
    def kaydi_baslat(self):
        with self._kilit:
            if self.kayit:
                raise KameraHatasi("Önceki kayıt hâlâ dosyaya yazılıyor." if self.bitiyor else "Kayıt zaten sürüyor.")
            k = self.kamera
            if k.roi_duzenle:
                raise KameraHatasi("Önce ROI kutusunu uygula ya da vazgeç.")
            fps = k.yap(k._verilen_fps)
            klasor = Path(self.genel["klasor"])
            try:
                klasor.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(klasor).free < EN_AZ_BOS_ALAN:
                    raise KameraHatasi("Diskte 2 GB'tan az yer kaldı. Yer aç ya da başka klasör seç.")
                kayit = Kayit(
                    klasor, self.genel["kayit_adi"], self.genel["kalite"], (k.roi["w"], k.roi["h"]), fps,
                    self.netlestirme if self.genel["oto_netlestirme"] else None,
                    {"kamera": k.bilgi["model"], "seri_no": k.bilgi["seri"], "roi": dict(k.roi),
                     "ayarlar": {**k.ayar, "pozlama": round(k.canli.get("pozlama", 0)),
                                 "kazanc": round(k.canli.get("kazanc", 0), 2)},
                     "oto_netlestirme": self.genel["oto_netlestirme"]},
                    float(self.genel["sure_siniri"] or 0))
            except OSError as e:
                raise KameraHatasi(f"Kayıt klasörüne yazılamıyor: {e.strerror or e}") from e
            k.kilitli = True
            self._kayip0 = k.kayip
            self.kayit = kayit
            k.kare_alici = kayit.al

    def kaydi_durdur(self, neden="elle"):
        with self._kilit:
            if not self.kayit or self.bitiyor:
                return
            self.bitiyor = True
            k = self.kamera
            k.kare_alici = None
            self.kayit.t1 = time.monotonic()
            self.kayit.bitis_nedeni = neden
            self.kayit.kamera_kaybi = k.kayip - self._kayip0
        threading.Thread(target=self._bitir, name="bitir").start()

    def _bitir(self):
        kayit = self.kayit
        try:
            ozet = kayit.bitir()
            if self.kamera.son is not None and "dosya" in ozet:
                self._kucuk_resim(kayit.yol, self.kamera.son.bgr())
        except Exception as e:
            ozet = {"hata": f"Kayıt tamamlanamadı: {e}"}
        self.son_kayit = ozet
        self.kayit = None
        self.kamera.kilitli = False
        self.bitiyor = False
        self.kayit_no += 1

    def _kucuk_resim(self, yol: Path, bgr):
        hedef = self._kucuk_yol(yol)
        hedef.parent.mkdir(parents=True, exist_ok=True)
        o = 240 / max(bgr.shape[:2])
        cv2.imwrite(str(hedef), cv2.resize(bgr, None, fx=o, fy=o, interpolation=cv2.INTER_AREA))

    def _kucuk_yol(self, yol: Path) -> Path:
        return yol.parent / ".onizleme" / (yol.name + ".jpg")

    def _gozcu(self):
        while not self._dur.wait(0.1):
            k = self.kayit
            if not k or self.bitiyor:
                continue
            if k.hata:
                self.kaydi_durdur("hata")
            elif self.kamera.durum != "hazir":
                self.kaydi_durdur("kamera bağlantısı koptu")
            elif k.sure_siniri and k.sure >= k.sure_siniri:
                self.kaydi_durdur("süre doldu")
            elif shutil.disk_usage(k.yol.parent).free < EN_AZ_BOS_ALAN:
                self.kaydi_durdur("disk doldu")

    def foto(self) -> dict:
        kare = self.kamera.son
        if self.kamera.durum != "hazir" or kare is None:
            raise KameraHatasi("Kamera bağlı değil.")
        g = kare.bgr()
        if self.genel["oto_netlestirme"]:
            g = self.netlestirme.uygula(g)
        try:
            yol = yeni_yol(Path(self.genel["klasor"]), self.genel["kayit_adi"] or "foto", ".png")
            ok, b = cv2.imencode(".png", g, [cv2.IMWRITE_PNG_COMPRESSION, 3])
            yol.write_bytes(b.tobytes())
            self._kucuk_resim(yol, g)
        except OSError as e:
            raise KameraHatasi(f"Kayıt klasörüne yazılamıyor: {e.strerror or e}") from e
        self.kayit_no += 1
        return {"dosya": yol.name}

    # ---------- kayıt listesi ----------
    def liste(self) -> list[dict]:
        kok = Path(self.genel["klasor"])
        dosyalar = []
        for y in kok.glob("*/*"):
            if y.suffix in MEDYA and not y.name.startswith("."):
                try:
                    dosyalar.append((y.stat(), y))
                except OSError:
                    pass
        dosyalar.sort(key=lambda d: d[0].st_mtime, reverse=True)
        sonuc = []
        for st, y in dosyalar[:80]:
            o = {"yol": str(y.relative_to(kok)), "ad": y.name, "bayt": st.st_size, "an": st.st_mtime,
                 "foto": y.suffix == ".png", "oynar": y.suffix in {".mp4", ".mov"}}
            try:
                j = json.loads(y.with_suffix(".json").read_text())
                o.update({a: j.get(a) for a in ("sure_sn", "fps", "kare", "dusen_kare", "kalite", "kayit_boyutu", "hata")})
            except (OSError, ValueError):
                pass
            sonuc.append(o)
        return sonuc

    def yol_coz(self, goreli: str) -> Path:
        kok = Path(self.genel["klasor"]).resolve()
        y = (kok / goreli).resolve()
        if not y.is_relative_to(kok) or y.suffix not in MEDYA or not y.is_file():
            raise HTTPException(404, "Dosya bulunamadı.")
        return y

    # ---------- durum ----------
    def durum(self) -> dict:
        k, ky = self.kamera, self.kayit
        canli = {a: d for a, d in k.canli.items() if a != "_an"}
        fps = canli.get("fps_verilen") or k.ayar["fps"]
        try:
            bos = shutil.disk_usage(self.genel["klasor"]).free
        except OSError:
            bos = None
        d = {
            "durum": k.durum, "bilgi": k.bilgi, "sinir": k.sinir, "ayar": k.ayar, "canli": canli,
            "roi": k.roi, "roi_tam": k.roi_istek is None, "roi_istek": k.roi_istek,
            "roi_duzenle": k.roi_duzenle,
            "fps_olculen": round(k.olculen_fps(), 1), "genel": self.genel, "yakin": bool(self.yakin),
            "netlik": {"puan": round(self.netlik["puan"], 2), "tepe": round(self.netlik["tepe"], 2)},
            "netlestirme_gucu": round(self.netlestirme.guc, 2),
            "isik": self.isik, "bos_alan": bos, "kayit": None, "kayit_no": self.kayit_no, "son_kayit": self.son_kayit,
        }
        if k.durum == "hazir":
            r = k.roi_istek or {"w": k.sinir["genislik"], "h": k.sinir["yukseklik"]}
            q = KALITELER[self.genel["kalite"]]
            d["tahmini_bayt_sn"] = r["w"] * r["h"] * q["olcek"] ** 2 * q["bpp"] / 8 * fps
        if ky:
            d["kayit"] = {"sure": round(ky.sure, 1), "kare": ky.yazilan, "bayt": ky.boyut_bayt(), "ad": ky.yol.name,
                          "dusen": ky.dusen + (ky.kamera_kaybi or k.kayip - self._kayip0),
                          "kuyruk": round(ky.kuyruk_orani(), 2), "bitiyor": self.bitiyor, "sinir": ky.sure_siniri}
        return d


# ====================================================================== HTTP
class Roi(BaseModel):
    x: int = Field(ge=0, le=100_000)
    y: int = Field(ge=0, le=100_000)
    w: int = Field(gt=0, le=100_000)
    h: int = Field(gt=0, le=100_000)


class KameraAyar(BaseModel):
    model_config = {"extra": "forbid"}
    oto_pozlama: bool | None = None
    oto_kazanc: bool | None = None
    hedef_parlaklik: int | None = Field(None, ge=0, le=100)
    pozlama: float | None = Field(None, gt=0, allow_inf_nan=False)
    kazanc: float | None = Field(None, ge=0, allow_inf_nan=False)
    oto_beyaz: bool | None = None
    fps: float | None = Field(None, gt=0, le=1000, allow_inf_nan=False)
    fps_en_yuksek: bool | None = None
    yatay_cevir: bool | None = None
    dikey_cevir: bool | None = None


class GenelAyar(BaseModel):
    model_config = {"extra": "forbid"}
    kalite: str | None = None
    kayit_adi: str | None = Field(None, max_length=80)
    sure_siniri: int | None = Field(None, ge=0, le=86_400)
    oto_netlestirme: bool | None = None
    netlik_vurgusu: bool | None = None
    tema: Literal["acik", "koyu"] | None = None


class RoiIstek(BaseModel):
    roi: Roi | None = None


class Acik(BaseModel):
    acik: bool


class Yakin(BaseModel):
    nokta: tuple[float, float] | None = None


class YolIstek(BaseModel):
    yol: str | None = None


def olustur(deneme=False) -> FastAPI:
    u = Uygulama(deneme)

    @asynccontextmanager
    async def omur(_):
        u.baslat()
        yield
        await run_in_threadpool(u.kapat)

    app = FastAPI(title="Kamera Kayıt", lifespan=omur, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.u = u

    def yerel_mi(basliklar) -> bool:
        """Başka bir web sitesinin tarayıcı üzerinden kamerayı yönetmesini engeller."""
        ev = basliklar.get("host", "")
        if ev.rsplit(":", 1)[0] not in {"127.0.0.1", "localhost"}:
            return False
        kaynak = basliklar.get("origin")
        return kaynak is None or kaynak == f"http://{ev}"

    @app.middleware("http")
    async def koru(istek: Request, sonraki):
        if not yerel_mi(istek.headers):
            return JSONResponse({"detail": "İzin yok."}, 403)
        yanit = await sonraki(istek)
        yanit.headers.setdefault("Cache-Control", "no-cache")
        return yanit

    @app.exception_handler(KameraHatasi)
    async def kamera_hatasi(_, e):
        return JSONResponse({"detail": str(e)}, 409)

    @app.get("/api/kaliteler")
    def kaliteler():
        return [{"id": i, "ad": k["ad"], "aciklama": k["aciklama"], "uzanti": k["uzanti"]} for i, k in KALITELER.items()]

    @app.get("/api/durum")
    def durum():
        return u.durum()

    @app.post("/api/kamera")
    def kamera_ayarla(a: KameraAyar):
        u.kamera.ayarla(a.model_dump(exclude_none=True))
        u.sakla()
        return u.durum()

    @app.post("/api/genel")
    def genel_ayarla(a: GenelAyar):
        d = a.model_dump(exclude_none=True)
        if "kalite" in d and d["kalite"] not in KALITELER:
            raise KameraHatasi("Bilinmeyen kalite.")
        if u.kayit and {"kalite", "oto_netlestirme"} & set(d):
            raise KameraHatasi("Kayıt sürerken kalite ve netleştirme değişmez. Önce kaydı durdur.")
        u.genel.update(d)
        u.sakla()
        return u.durum()

    @app.post("/api/roi")
    def roi(a: RoiIstek):
        u.kamera.roi_ayarla(a.roi.model_dump() if a.roi else None)
        u.yakin = None
        u.netlik_sifirla()
        u.sakla()
        return u.durum()

    @app.post("/api/roi/duzenle")
    def roi_duzenle(a: Acik):
        u.yakin = None
        u.kamera.roi_duzenlemeye_gec(a.acik)
        u.netlik_sifirla()
        return u.durum()

    @app.post("/api/yakin")
    def yakin(a: Yakin):
        u.yakin = a.nokta
        return u.durum()

    @app.post("/api/netlik/sifirla")
    def netlik_sifirla():
        u.netlik_sifirla()
        return u.durum()

    @app.post("/api/kayit/baslat")
    def kayit_baslat():
        u.kaydi_baslat()
        return u.durum()

    @app.post("/api/kayit/durdur")
    def kayit_durdur():
        u.kaydi_durdur()
        return u.durum()

    @app.post("/api/foto")
    def foto():
        return u.foto()

    @app.get("/api/kayitlar")
    def kayitlar():
        return u.liste()

    @app.get("/api/dosya")
    def dosya(yol: str):
        return FileResponse(u.yol_coz(yol))

    @app.get("/api/kucuk")
    def kucuk(yol: str):
        k = u._kucuk_yol(u.yol_coz(yol))
        if not k.is_file():
            raise HTTPException(404)
        return FileResponse(k)

    @app.post("/api/goster")
    def goster(a: YolIstek):
        if a.yol:
            subprocess.run(["open", "-R", str(u.yol_coz(a.yol))], check=False)
        else:
            k = Path(u.genel["klasor"])
            k.mkdir(parents=True, exist_ok=True)
            subprocess.run(["open", str(k)], check=False)
        return {}

    @app.post("/api/klasor")
    def klasor_sec():
        if u.kayit:
            raise KameraHatasi("Kayıt sürerken klasör değişmez.")
        r = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Kayıtların saklanacağı klasör")'],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            yeni = Path(r.stdout.strip())
            if not os.access(yeni, os.W_OK):
                raise KameraHatasi("Bu klasöre yazma izni yok. Başka bir klasör seç.")
            u.genel["klasor"] = str(yeni)
            u.sakla()
            u.kayit_no += 1
        return u.durum()

    @app.websocket("/ws")
    async def ws(s: WebSocket):
        if not yerel_mi(s.headers):
            await s.close(1008)
            return
        await s.accept()
        u.izleyen += 1

        async def gonder():
            son, durum_an = -1, 0.0
            while True:
                an = time.monotonic()
                if an - durum_an > 0.2:
                    durum_an = an
                    await s.send_text(json.dumps(u.durum(), ensure_ascii=False))
                if u.jpeg_no != son and u.jpeg:
                    son = u.jpeg_no
                    await s.send_bytes(u.jpeg)
                await asyncio.sleep(0.01)

        async def dinle():
            while True:
                await s.receive_text()

        isler = [asyncio.create_task(gonder()), asyncio.create_task(dinle())]
        try:
            await asyncio.wait(isler, return_when=asyncio.FIRST_COMPLETED)
        finally:
            u.izleyen -= 1
            for i in isler:
                i.cancel()
            await asyncio.gather(*isler, return_exceptions=True)

    app.mount("/", StaticFiles(directory=KOK / "web", html=True))
    return app
