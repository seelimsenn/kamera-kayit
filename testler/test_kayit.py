"""Testler Basler emülatörüyle çalışır; kameranın takılı olması gerekmez.

    .venv/bin/python -m pytest testler
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ["PYLON_CAMEMU"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
import numpy as np
import pytest
from pypylon import genicam
from fastapi.testclient import TestClient

import goruntu
import sunucu
from kamera import roi_oturt
from kayit import KALITELER, dosya_adi

SINIR = {"genislik": 2592, "yukseklik": 2048, "adim_w": 32, "adim_h": 2, "adim_x": 32, "adim_y": 2, "min_w": 64, "min_h": 64}


@pytest.fixture
def istemci(tmp_path, monkeypatch):
    monkeypatch.setattr(sunucu, "AYAR_DOSYASI", tmp_path / "ayar.json")
    monkeypatch.setitem(sunucu.Uygulama.GENEL, "klasor", str(tmp_path / "kayitlar"))
    with TestClient(sunucu.olustur(deneme=True), base_url="http://127.0.0.1") as c:
        u = c.app.state.u
        bekle(lambda: u.kamera.durum == "hazir")
        yield c


def bekle(kosul, sure=15):
    son = time.time() + sure
    while not kosul():
        assert time.time() < son, "zaman aşımı"
        time.sleep(0.02)


def gonder(c, yol, govde=None, kod=200):
    r = c.post(yol, json=govde or {})
    assert r.status_code == kod, r.text
    return r.json()


@pytest.mark.parametrize("istek, beklenen", [
    ((0, 0, 2592, 2048), (0, 0, 2592, 2048)),
    ((501, 333, 1001, 777), (512, 332, 992, 776)),
    ((2590, 2047, 10, 10), (2528, 1984, 64, 64)),       # taşan ve çok küçük kutu
    ((0, 0, 99999, 99999), (0, 0, 2592, 2048)),
])
def test_roi_sensore_oturur(istek, beklenen):
    r = roi_oturt(*istek, SINIR)
    assert (r["x"], r["y"], r["w"], r["h"]) == beklenen


def test_dosya_adi_guvenli():
    assert dosya_adi("../../Parça 12/ön") == "Parça-12ön"
    assert dosya_adi("  ") == "kayit"


def test_netlik_bulaniklastikca_duser_gurultuye_aldanmaz():
    r = np.random.default_rng(1)
    im = np.full((720, 960), 90, np.uint8)
    for _ in range(140):
        cv2.circle(im, (int(r.integers(960)), int(r.integers(720))), int(r.integers(4, 60)), int(r.integers(20, 230)), -1)
    gurultulu = lambda g: np.clip(g + r.normal(0, 8, g.shape), 0, 255).astype(np.uint8)
    puan = [goruntu.netlik_puani(gurultulu(cv2.GaussianBlur(im, (0, 0), s))) for s in (0.5, 2, 4, 8, 16)]
    assert puan == sorted(puan, reverse=True) and puan[0] > 3 * puan[-1]


@pytest.mark.parametrize("kalite", list(KALITELER))
def test_her_kalitede_kare_sayisi_tutar(istemci, kalite, tmp_path):
    gonder(istemci, "/api/roi", {"roi": {"x": 64, "y": 40, "w": 640, "h": 480}})
    gonder(istemci, "/api/genel", {"kalite": kalite, "kayit_adi": "deneme"})
    gonder(istemci, "/api/kayit/baslat")
    time.sleep(1)
    gonder(istemci, "/api/kayit/durdur")
    u = istemci.app.state.u
    bekle(lambda: u.kayit is None)
    o = u.son_kayit
    assert not o["hata"] and o["kare"] > 5
    yol = next((tmp_path / "kayitlar").glob("*/" + o["dosya"]))
    v = cv2.VideoCapture(str(yol))
    n = 0
    while v.read()[0]:
        n += 1
    assert n == o["kare"]
    assert int(v.get(cv2.CAP_PROP_FRAME_WIDTH)) == 640 * KALITELER[kalite]["olcek"]
    assert len(yol.with_suffix(".csv").read_text().splitlines()) == n + 1
    assert not list(yol.parent.glob(".*kaydediliyor*"))


def test_sure_siniri_kendi_durur(istemci):
    gonder(istemci, "/api/genel", {"sure_siniri": 1})
    gonder(istemci, "/api/kayit/baslat")
    u = istemci.app.state.u
    bekle(lambda: u.kayit is None)
    assert u.son_kayit["bitis"] == "süre doldu"


def test_kamera_koparsa_video_kurtulur_ve_yeniden_baglanir(istemci, monkeypatch):
    u = istemci.app.state.u
    gonder(istemci, "/api/kayit/baslat")
    time.sleep(0.6)
    asil, kopuk = u.kamera._tur, time.time() + 0.4

    def kopan():
        if time.time() < kopuk:
            raise genicam.RuntimeException("Kamera söküldü")
        asil()
    monkeypatch.setattr(u.kamera, "_tur", kopan)
    bekle(lambda: u.kayit is None)
    assert u.son_kayit["bitis"] == "kamera bağlantısı koptu" and u.son_kayit["kare"] > 0 and not u.son_kayit["hata"]
    bekle(lambda: u.kamera.durum == "hazir" and u.kamera.olculen_fps() > 5)
    gonder(istemci, "/api/kamera", {"fps": 20})         # kilit kalkmış olmalı


def test_kayit_surerken_roi_ve_kalite_kilitli(istemci):
    gonder(istemci, "/api/kayit/baslat")
    gonder(istemci, "/api/roi", {"roi": {"x": 0, "y": 0, "w": 640, "h": 480}}, 409)
    gonder(istemci, "/api/kamera", {"fps": 10}, 409)
    gonder(istemci, "/api/genel", {"kalite": "dusuk"}, 409)
    gonder(istemci, "/api/kayit/baslat", kod=409)
    gonder(istemci, "/api/kamera", {"oto_pozlama": False, "pozlama": 5000})
    gonder(istemci, "/api/kayit/durdur")


def test_ayni_anda_gelen_ayarlar_cakismaz(istemci):
    def yaz(i):
        return istemci.post("/api/genel", json={"kayit_adi": f"ad{i}"}).status_code
    with ThreadPoolExecutor(12) as h:
        assert set(h.map(yaz, range(120))) == {200}


def test_foto_ve_liste(istemci):
    bekle(lambda: istemci.app.state.u.kamera.son is not None)
    ad = gonder(istemci, "/api/foto")["dosya"]
    l = istemci.get("/api/kayitlar").json()
    assert l[0]["ad"] == ad and l[0]["foto"]
    assert istemci.get("/api/dosya", params={"yol": l[0]["yol"]}).status_code == 200


def test_disaridan_erisim_kapali(istemci):
    assert istemci.post("/api/foto", headers={"origin": "http://kotu.example"}).status_code == 403
    assert istemci.get("/api/kayitlar", headers={"host": "kotu.example"}).status_code == 403
    assert istemci.get("/api/dosya", params={"yol": "../../kamera.py"}).status_code == 404
