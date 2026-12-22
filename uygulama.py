"""Kamera Kayıt: sunucuyu açar ve uygulama penceresini gösterir.

    python uygulama.py              uygulama penceresi
    python uygulama.py --tarayici   pencere yerine tarayıcı
    python uygulama.py --deneme     kamera yokken Basler emülatörü
"""
import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

ap = argparse.ArgumentParser(description="Kamera Kayıt")
ap.add_argument("--deneme", action="store_true", help="gerçek kamera yerine Basler emülatörü")
ap.add_argument("--tarayici", action="store_true", help="pencere yerine tarayıcıda aç")
ap.add_argument("--sessiz", action="store_true", help="hiçbir pencere açma")
ap.add_argument("--port", type=int, default=8420)
arg = ap.parse_args()
if arg.deneme:
    os.environ["PYLON_CAMEMU"] = "1"    # pylon yüklenmeden önce ayarlanmalı

import uvicorn  # noqa: E402

from sunucu import olustur  # noqa: E402

ADRES = f"http://127.0.0.1:{arg.port}"


def dinliyor() -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", arg.port)) == 0


def main():
    if dinliyor():
        print("Uygulama zaten açık:", ADRES)
        if not arg.sessiz:
            webbrowser.open(ADRES)
        return
    sunucu = uvicorn.Server(uvicorn.Config(olustur(arg.deneme), host="127.0.0.1", port=arg.port,
                                           log_level="warning", timeout_graceful_shutdown=2))
    if arg.sessiz or arg.tarayici:
        if arg.tarayici:
            threading.Timer(1.5, webbrowser.open, [ADRES]).start()
        print("Adres:", ADRES, flush=True)
        sunucu.run()
        return
    ip = threading.Thread(target=sunucu.run)
    ip.start()
    while not dinliyor():
        if not ip.is_alive():
            sys.exit("Sunucu başlatılamadı.")
        time.sleep(0.1)
    import webview
    webview.create_window("Kamera Kayıt", ADRES, width=1440, height=900,
                          min_size=(1080, 680), background_color="#eef2f5")
    try:
        webview.start()
    finally:                            # pencere kapanınca süren kayıt da düzgün kapanır
        sunucu.should_exit = True
        ip.join()


if __name__ == "__main__":
    main()
