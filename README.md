# Kamera Kayıt

**Türkçe** · [English](README.en.md)

Basler kameradan POC videosu almak için Mac uygulaması. Basler acA2500-60uc ile denendi.

![Uygulamanın ana ekranı: solda canlı görüntü, sağda ayarlar, altta kayıt düğmesi](docs/ekran.png)

*Ekran görüntüsü deneme modundan: çizgili desen Basler'ın kamera taklidinden geliyor.*

## Açmak

Uygulama video yazmak için ffmpeg kullanıyor. Yoksa önce onu kur:

```bash
brew install ffmpeg
```

Sonra `Kamera Kayıt.command` dosyasına çift tıkla. İlk açılışta gereken paketleri kendisi kurar; bu birkaç
dakika sürebilir.

## Kamerayı takarken

Bu kamera yalnızca USB 3.0 ile çalışır. Araya USB 2.0 çoklayıcı ya da kablo girerse hiç açılmaz; uygulama bunu ekranda söyler.

## Ayarlar

| Ayar | Ne yapar |
|---|---|
| Kayıt alanı (ROI) | "Kutu çiz" ile fareyle çiz, köşelerden boyutlandır, Enter ile uygula. İstersen X, Y, genişlik ve yüksekliği elle yaz. Değerler kameranın adımlarına yuvarlanır (yatay 32, dikey 2 piksel). Alan küçüldükçe ulaşılabilen FPS artar. |
| Otomatik parlaklık | Pozlama ve kazancı birlikte yönetir. Hedefi sen seçersin. İkisini ayrı ayrı da otomatik ya da elle yapabilirsin. |
| Pozlama | Sensörün ışık topladığı süre. Hareketli parçada bulanıklık varsa pozlamayı elle kısalt, kazancı otomatikte bırak. |
| FPS | Tam sensörde en çok 60. Pozlama, kare süresinden uzunsa FPS düşer; uygulama uyarır. |
| Otomatik netlik | Görüntüyü yazılımla keskinleştirir ve kayda işler. Lensi çeviremez. |
| Lens ayarı | Lens halkasını elle çevirirken netliği gösteren çubuk. Kamera yer değiştirince "Sıfırla"ya bas. |
| Kalite | Aşağıdaki beş basamak. |

| Kalite | Biçim | Tam sensör, 60 FPS'te yaklaşık boyut |
|---|---|---|
| Düşük | MP4, yarı çözünürlük | 1 MB/sn altı |
| Orta | MP4 | 6 MB/sn |
| Yüksek | MP4 | 16 MB/sn |
| Çok yüksek | ProRes MOV | 150 MB/sn |
| En yüksek | Kayıpsız MKV (VLC ile açılır) | 400 MB/sn |

Boyutlar sahneye göre değişir. Model eğitimi için kayıpsız ya da çok yüksek seç ve otomatik netliği kapalı tut.

## Kısayollar

Boşluk: kaydı başlat ya da durdur. F: fotoğraf. R: ROI çiz. Z ya da çift tık: 1:1 yakınlaş.

## Kayıt dosyaları

`kayitlar/<tarih>/` klasöründe her videonun yanında iki dosya daha olur:
`.json` kamera ayarlarını, `.csv` her karenin kameradaki zamanını tutar.

## Geliştirme

- `kamera.py` kamera, `kayit.py` video yazımı, `goruntu.py` netlik ve ışık ölçümü, `sunucu.py` yerel sunucu, `web/` arayüz.
- Kamera olmadan açmak: `.venv/bin/python uygulama.py --deneme`
- Testler: `uv pip install --python .venv/bin/python pytest httpx httpx2`, sonra `.venv/bin/python -m pytest testler`

## Nasıl yaptım

Basler kameradan düzgün video almak için kendi uygulamamı istedim. Neye ihtiyacım olduğunu ben
belirledim, kodu yapay zekâ asistanıyla (Claude) birlikte yazdım. Beş kalite basamağı da gerçek kamerayla,
tam çözünürlükte ve 60 FPS'te 4–10 saniyelik kayıtlarla denendi, kare düşmedi. Kablo kopması yalnız kamera
taklidiyle denendi.

## Yazı tipi

Arayüzde Tomorrow kullanılır (SIL Open Font License 1.1).
