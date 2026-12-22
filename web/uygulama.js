// Kamera Kayıt arayüzü.
const $ = (id) => document.getElementById(id);
let D = null;                 // sunucudan gelen son durum
let kaliteler = [];
let kayitNo = -1;
let bekleyen = false;         // başlat/durdur isteği yolda mı

// ---------- sunucu ----------
async function istek(yol, govde) {
  const r = await fetch(yol, govde === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(govde ?? {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : r.status === 422 ? "Bu değer geçerli değil." : "İşlem tamamlanamadı. Yeniden dene.");
  return j;
}
async function gonder(yol, govde = {}) {
  try {
    const j = await istek(yol, govde);
    if (j.durum) ciz(j);
    return j;
  } catch (e) {
    bildir(e instanceof TypeError ? "Uygulamanın sunucusuna ulaşılamıyor. Uygulamayı yeniden aç." : e.message, { hata: true });
    return null;
  }
}
// Kaydırıcı sürüklenirken her piksel için istek atma; hep en son değeri gönder.
const sira = {};
function yumusakGonder(yol, govde) {
  const s = (sira[yol] ??= { bekleyen: null, calisiyor: false });
  s.bekleyen = { ...s.bekleyen, ...govde };
  if (s.calisiyor) return;
  s.calisiyor = true;
  (async () => {
    while (s.bekleyen) {
      const g = s.bekleyen; s.bekleyen = null;
      await gonder(yol, g);
    }
    s.calisiyor = false;
  })();
}
const kamera = (g) => yumusakGonder("/api/kamera", g);
const genel = (g) => yumusakGonder("/api/genel", g);

let bildirimZ;
function bildir(metin, { hata = false, yol = null } = {}) {
  const b = $("bildirim"), d = b.querySelector("button");
  b.querySelector("span").textContent = metin;
  b.classList.toggle("hata", hata);
  d.hidden = !yol;
  d.onclick = () => gonder("/api/goster", { yol });
  b.hidden = false;
  clearTimeout(bildirimZ);
  bildirimZ = setTimeout(() => (b.hidden = true), hata ? 8000 : 6000);
}

// ---------- biçimler ----------
const tr = (s, n = 0) => Number(s).toLocaleString("tr-TR", { maximumFractionDigits: n });
const sayi = (m) => { const v = parseFloat(String(m).trim().replace(",", ".")); return Number.isFinite(v) ? v : null; };
const duz = (s, n) => String(+Number(s).toFixed(n)).replace(".", ",");
function bayt(b) {
  if (b >= 1e9) return tr(b / 1e9, b < 1e10 ? 1 : 0) + " GB";
  if (b >= 1e6) return tr(b / 1e6, b < 1e7 ? 1 : 0) + " MB";
  return tr(b / 1e3) + " KB";
}
function saat(sn) {
  sn = Math.floor(sn);
  const p = (n) => String(n).padStart(2, "0"), s = Math.floor(sn / 3600);
  return (s ? p(s) + ":" : "") + p(Math.floor(sn / 60) % 60) + ":" + p(sn % 60);
}
function sureMetni(sn) {
  if (sn >= 172800) return "günlerce";
  if (sn >= 7200) return `yaklaşık ${tr(sn / 3600)} saat`;
  if (sn >= 120) return `yaklaşık ${tr(sn / 60)} dakika`;
  return `yaklaşık ${tr(sn)} saniye`;
}

// ---------- canlı görüntü ----------
const tuval = $("goruntu"), cizgi = $("cizim"), sahne = $("sahne");
const tc = tuval.getContext("2d", { alpha: false });
let bolge = null;             // {W,H,x,y,w,h}: tam kare ve gösterilen parça
let cozuluyor = false;

async function kareGeldi(tampon) {
  if (cozuluyor) return;      // yetişemezsek eski kareyi atla, gecikme birikmesin
  cozuluyor = true;
  try {
    const [W, H, x, y, w, h] = new Uint16Array(tampon, 0, 6);
    const resim = await createImageBitmap(new Blob([new Uint8Array(tampon, 12)], { type: "image/jpeg" }));
    if (tuval.width !== resim.width || tuval.height !== resim.height) { tuval.width = resim.width; tuval.height = resim.height; }
    tc.drawImage(resim, 0, 0);
    resim.close();
    tuval.hidden = false;
    const eski = bolge;
    bolge = { W, H, x, y, w, h };
    if (!eski || eski.w !== w || eski.h !== h || eski.W !== W || eski.H !== H) yerlestir();
  } finally { cozuluyor = false; }
}
function yerlestir() {
  if (!bolge) return;
  const duzenle = !!D?.roi_duzenle, ust = 60, alt = duzenle ? 76 : 16;
  const en = sahne.clientWidth - 32, boy = sahne.clientHeight - ust - alt;
  const o = Math.min(en / bolge.w, boy / bolge.h);
  const w = Math.max(1, Math.round(bolge.w * o)), h = Math.max(1, Math.round(bolge.h * o));
  const s = { left: `${Math.round((sahne.clientWidth - w) / 2)}px`, top: `${Math.round(ust + (boy - h) / 2)}px`, width: `${w}px`, height: `${h}px` };
  Object.assign(tuval.style, s);
  Object.assign(cizgi.style, s);
  cizgi.setAttribute("viewBox", `0 0 ${w} ${h}`);
  roiCiz();
}
new ResizeObserver(yerlestir).observe(sahne);

let soket;
function baglan() {
  soket = new WebSocket(`ws://${location.host}/ws`);
  soket.binaryType = "arraybuffer";
  soket.onmessage = (e) => (typeof e.data === "string" ? ciz(JSON.parse(e.data)) : kareGeldi(e.data));
  soket.onclose = () => {
    engelGoster("Uygulama yanıt vermiyor", "Sunucu kapandı. Bağlantı kendiliğinden yeniden denenecek; düzelmezse uygulamayı yeniden aç.");
    setTimeout(baglan, 1500);
  };
}

// ---------- ROI çizimi ----------
let kutu = null;              // sensör pikselinde taslak
let surukle = null;
const SVG = "http://www.w3.org/2000/svg";

function oturt(k) {           // sunucudaki roi_oturt ile aynı kural
  const s = D.sinir, y = (d, a) => Math.round(d / a) * a, sk = (d, a, b) => Math.min(Math.max(d, a), b);
  const w = sk(y(k.w, s.adim_w), s.min_w, s.genislik), h = sk(y(k.h, s.adim_h), s.min_h, s.yukseklik);
  return {
    x: sk(y(k.x, s.adim_x), 0, Math.floor((s.genislik - w) / s.adim_x) * s.adim_x),
    y: sk(y(k.y, s.adim_y), 0, Math.floor((s.yukseklik - h) / s.adim_y) * s.adim_y), w, h,
  };
}
const tamKutu = () => ({ x: 0, y: 0, w: D.sinir.genislik, h: D.sinir.yukseklik });

function roiCiz() {
  cizgi.replaceChildren();
  cizgi.classList.toggle("etkin", !!D?.roi_duzenle);
  if (!D?.roi_duzenle || !kutu || !bolge) return;
  const g = cizgi.viewBox.baseVal, o = g.width / D.sinir.genislik;
  const x = kutu.x * o, y = kutu.y * o, w = kutu.w * o, h = kutu.h * o;
  const c = Math.min(14, w / 4, h / 4);       // kesik köşe
  const sekiz = `M${x + c} ${y}H${x + w - c}L${x + w} ${y + c}V${y + h - c}L${x + w - c} ${y + h}H${x + c}L${x} ${y + h - c}V${y + c}Z`;
  const ekle = (ad, oz) => { const e = document.createElementNS(SVG, ad); for (const a in oz) e.setAttribute(a, oz[a]); cizgi.append(e); return e; };
  ekle("path", { class: "golge", "fill-rule": "evenodd", d: `M0 0H${g.width}V${g.height}H0Z M${x} ${y}H${x + w}V${y + h}H${x}Z` });
  ekle("path", { class: "cerceve", d: sekiz, "data-t": "tasi", style: "cursor:move" });
  const u = Math.min(26, w / 3, h / 3);
  for (const d of [`M${x} ${y + u}V${y + c}L${x + c} ${y}H${x + u}`, `M${x + w - u} ${y}H${x + w - c}L${x + w} ${y + c}V${y + u}`,
    `M${x + w} ${y + h - u}V${y + h - c}L${x + w - c} ${y + h}H${x + w - u}`, `M${x + u} ${y + h}H${x + c}L${x} ${y + h - c}V${y + h - u}`]) ekle("path", { class: "kose", d });
  const T = 11, tut = (t, a, b, en, boy, im) => ekle("rect", { class: "tutamak", "data-t": t, x: a, y: b, width: Math.max(en, 1), height: Math.max(boy, 1), style: `cursor:${im}` });
  tut("n", x + T, y - T, w - 2 * T, 2 * T, "ns-resize"); tut("s", x + T, y + h - T, w - 2 * T, 2 * T, "ns-resize");
  tut("w", x - T, y + T, 2 * T, h - 2 * T, "ew-resize"); tut("e", x + w - T, y + T, 2 * T, h - 2 * T, "ew-resize");
  tut("nw", x - T, y - T, 2 * T, 2 * T, "nwse-resize"); tut("se", x + w - T, y + h - T, 2 * T, 2 * T, "nwse-resize");
  tut("ne", x + w - T, y - T, 2 * T, 2 * T, "nesw-resize"); tut("sw", x - T, y + h - T, 2 * T, 2 * T, "nesw-resize");
}
function kutuDegisti() {
  roiCiz(); haritaCiz(kutu); alanlariYaz(kutu, true);
  $("roi-ipucu").textContent = `${kutu.w} × ${kutu.h} piksel`;
}
function sensorNoktasi(e) {
  const r = cizgi.getBoundingClientRect(), s = D.sinir;
  const sk = (d, b) => Math.min(Math.max(d, 0), b);
  return { x: sk((e.clientX - r.left) / r.width * s.genislik, s.genislik), y: sk((e.clientY - r.top) / r.height * s.yukseklik, s.yukseklik) };
}
cizgi.addEventListener("pointerdown", (e) => {
  if (!D?.roi_duzenle || e.button) return;
  e.preventDefault();
  document.activeElement?.blur();
  cizgi.setPointerCapture(e.pointerId);
  const p = sensorNoktasi(e);
  let t = e.target.dataset?.t ?? "yeni";
  // Kutu bütün sensörü kaplıyorsa içine basmak taşımak değil, yeni kutu çizmektir.
  if (t === "tasi" && kutu.w === D.sinir.genislik && kutu.h === D.sinir.yukseklik) t = "yeni";
  surukle = { t, p, k: { ...kutu } };
});
cizgi.addEventListener("pointermove", (e) => {
  if (!surukle) return;
  const p = sensorNoktasi(e), { t, p: b, k } = surukle, dx = p.x - b.x, dy = p.y - b.y;
  if (t === "yeni") {
    if (Math.hypot(dx, dy) < 12) return;      // yanlışlıkla tıklama kutuyu bozmasın
    kutu = oturt({ x: Math.min(b.x, p.x), y: Math.min(b.y, p.y), w: Math.abs(dx), h: Math.abs(dy) });
  } else if (t === "tasi") {
    kutu = oturt({ ...k, x: k.x + dx, y: k.y + dy });
  } else {
    let x1 = k.x, y1 = k.y, x2 = k.x + k.w, y2 = k.y + k.h;
    const s = D.sinir;
    if (t.includes("w")) x1 = Math.min(x1 + dx, x2 - s.min_w);
    if (t.includes("e")) x2 = Math.max(x2 + dx, x1 + s.min_w);
    if (t.includes("n")) y1 = Math.min(y1 + dy, y2 - s.min_h);
    if (t.includes("s")) y2 = Math.max(y2 + dy, y1 + s.min_h);
    x1 = Math.max(x1, 0); y1 = Math.max(y1, 0); x2 = Math.min(x2, s.genislik); y2 = Math.min(y2, s.yukseklik);
    kutu = oturt({ x: x1, y: y1, w: x2 - x1, h: y2 - y1 });
  }
  kutuDegisti();
});
const birak = () => (surukle = null);
cizgi.addEventListener("pointerup", birak);
cizgi.addEventListener("pointercancel", birak);

async function roiDuzenle(acik) {
  if (acik) kutu = D.roi_istek ? { ...D.roi_istek } : tamKutu();
  await gonder("/api/roi/duzenle", { acik });
}
const roiUygula = (k) => gonder("/api/roi", { roi: k });

$("d-roi").onclick = $("p-roi").onclick = () => (D.roi_duzenle ? roiUygula(kutu) : roiDuzenle(true));
$("roi-uygula").onclick = () => roiUygula(kutu);
$("roi-vazgec").onclick = () => roiDuzenle(false);
$("p-tam").onclick = () => { if (D.roi_duzenle) { kutu = tamKutu(); kutuDegisti(); } else roiUygula(null); };
$("p-ortala").onclick = () => {
  const k = D.roi_duzenle ? kutu : D.roi_istek ?? tamKutu();
  const y = oturt({ ...k, x: (D.sinir.genislik - k.w) / 2, y: (D.sinir.yukseklik - k.h) / 2 });
  if (D.roi_duzenle) { kutu = y; kutuDegisti(); } else roiUygula(y);
};
const ALAN = { x: $("r-x"), y: $("r-y"), w: $("r-w"), h: $("r-h") };
function alanlariYaz(k, zorla = false) {
  for (const a in ALAN) if (zorla || document.activeElement !== ALAN[a]) ALAN[a].value = k[a];
}
for (const a in ALAN) {
  ALAN[a].addEventListener("change", () => {
    const simdi = D.roi_duzenle ? kutu : D.roi_istek ?? tamKutu();
    const v = sayi(ALAN[a].value);
    if (v === null || v < 0) { bildir("ROI için sıfır ya da daha büyük bir sayı yaz.", { hata: true }); alanlariYaz(simdi, true); return; }
    const k = { ...simdi, [a]: v };
    // Yazılan konum korunsun: gerekirse boyut kısalır, konum geri itilmez.
    if (a === "x") k.w = Math.min(k.w, Math.max(D.sinir.genislik - v, D.sinir.min_w));
    if (a === "y") k.h = Math.min(k.h, Math.max(D.sinir.yukseklik - v, D.sinir.min_h));
    const y = oturt(k);
    if (D.roi_duzenle) { kutu = y; kutuDegisti(); } else { alanlariYaz(y, true); roiUygula(y); }
  });
  ALAN[a].addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });
}
function haritaCiz(k) {
  const s = D.sinir, h = $("harita"), c = Math.min(110, k.w / 4, k.h / 4), { x, y, w, h: b } = k;
  h.setAttribute("viewBox", `0 0 ${s.genislik} ${s.yukseklik}`);
  h.innerHTML = `<rect class="sensor" width="${s.genislik}" height="${s.yukseklik}" rx="60"/>` +
    `<path class="secili" d="M${x + c} ${y}H${x + w - c}L${x + w} ${y + c}V${y + b - c}L${x + w - c} ${y + b}H${x + c}L${x} ${y + b - c}V${y + c}Z"/>`;
}

// ---------- kaydırıcılar ----------
// Kullanıcı bir denetimle uğraşırken sunucudan gelen değer onu geri çekmesin.
const dokunuldu = new Map();
const bosta = (e) => document.activeElement !== e && Date.now() - (dokunuldu.get(e) ?? 0) > 900;
function kaydirici(id, { oku, yaz, hane = 0, yolla }) {
  const goster = (v) => duz(v, typeof hane === "function" ? hane(v) : hane);
  const r = $(id), y = $(id + "-y");
  const boya = () => r.style.setProperty("--d", `${(r.value - r.min) / (r.max - r.min || 1) * 100}%`);
  r.addEventListener("input", () => {
    const v = oku(+r.value);
    dokunuldu.set(r, Date.now()); dokunuldu.set(y, Date.now());
    y.value = goster(v); boya(); yolla(v);
  });
  r.addEventListener("change", () => r.blur());
  y.addEventListener("change", () => {
    const v = sayi(y.value);
    if (v === null) { bildir("Buraya bir sayı yaz.", { hata: true }); return; }
    yolla(v); dokunuldu.delete(r); y.blur();
  });
  y.addEventListener("keydown", (e) => { if (e.key === "Enter") y.blur(); });
  return (v, kapali) => {
    r.disabled = y.disabled = kapali;
    if (Date.now() - (dokunuldu.get(r) ?? 0) > 900) { r.value = yaz(v); boya(); }
    if (bosta(y)) y.value = goster(v);
  };
}
// Pozlama logaritmik: 0,1 ms ile 100 ms aynı kaydırıcıda rahat ayarlansın.
const pozSinir = () => { const [a, b] = D.sinir.pozlama; return [a / 1000, Math.min(b / 1000, 500)]; };
const yazPoz = kaydirici("poz", {
  hane: (v) => (v < 1 ? 3 : v < 10 ? 2 : 1), yolla: (v) => kamera({ pozlama: Math.max(v, 0.001) * 1000 }),
  oku: (s) => { const [a, b] = pozSinir(); return +(a * (b / a) ** (s / 1000)).toPrecision(3); },
  yaz: (v) => { const [a, b] = pozSinir(); return Math.log(Math.max(v, a) / a) / Math.log(b / a) * 1000; },
});
const ayni = { oku: (v) => v, yaz: (v) => v };
const yazKaz = kaydirici("kaz", { ...ayni, hane: 1, yolla: (v) => kamera({ kazanc: Math.max(v, 0) }) });
const yazHedef = kaydirici("hedef", { ...ayni, yolla: (v) => kamera({ hedef_parlaklik: Math.round(Math.min(Math.max(v, D.sinir.hedef[0]), D.sinir.hedef[1])) }) });
const yazFps = kaydirici("fps", { ...ayni, hane: 1, yolla: (v) => kamera({ fps: Math.min(Math.max(v, 1), D.sinir.fps_en_yuksek), fps_en_yuksek: false }) });

const kutucuk = (id, f) => $(id).addEventListener("change", (e) => { dokunuldu.set(e.target, Date.now()); f(e.target.checked); e.target.blur(); });
kutucuk("a-parlaklik", (v) => kamera({ oto_pozlama: v, oto_kazanc: v }));
kutucuk("a-poz", (v) => kamera({ oto_pozlama: v }));
kutucuk("a-kaz", (v) => kamera({ oto_kazanc: v }));
kutucuk("a-beyaz", (v) => kamera({ oto_beyaz: v }));
kutucuk("a-fps", (v) => kamera({ fps_en_yuksek: v }));
kutucuk("a-yatay", (v) => kamera({ yatay_cevir: v }));
kutucuk("a-dikey", (v) => kamera({ dikey_cevir: v }));
kutucuk("a-netlik", (v) => genel({ oto_netlestirme: v }));
kutucuk("a-vurgu", (v) => genel({ netlik_vurgusu: v }));
function isaretle(id, v, kapali = false, yarim = false) {
  const e = $(id);
  e.disabled = kapali;
  if (Date.now() - (dokunuldu.get(e) ?? 0) > 700) { e.checked = v; e.indeterminate = yarim; }
}

// ---------- kalite ----------
istek("/api/kaliteler").then((k) => {
  kaliteler = k;
  k.forEach((q, i) => {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.id = q.id; b.title = q.ad;
    b.style.setProperty("--b", `${28 + i * 18}%`);
    b.setAttribute("role", "radio"); b.setAttribute("aria-label", q.ad);
    b.onclick = () => genel({ kalite: q.id });
    b.onkeydown = (e) => {
      const y = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
      const h = y && $("kalite").children[i + y];
      if (h) { e.preventDefault(); e.stopPropagation(); h.focus(); h.click(); }
    };
    $("kalite").append(b);
  });
  if (D) ciz(D);
});

// ---------- kayıt ----------
async function kayitDugmesi() {
  if (bekleyen || $("kayit-dugme").disabled) return;
  bekleyen = true;
  if (!D.kayit) await gonder("/api/genel", { kayit_adi: $("kayit-adi").value });
  await gonder(D.kayit ? "/api/kayit/durdur" : "/api/kayit/baslat");
  bekleyen = false;
}
async function foto() {
  if ($("d-foto").disabled) return;
  const r = await gonder("/api/foto");
  if (r) bildir(`Fotoğraf kaydedildi: ${r.dosya}`);
}
$("kayit-dugme").onclick = kayitDugmesi;
$("d-foto").onclick = foto;
$("kayit-adi").addEventListener("change", (e) => genel({ kayit_adi: e.target.value }));
$("sure-siniri").addEventListener("change", (e) => { genel({ sure_siniri: +e.target.value }); e.target.blur(); });
$("d-netlik-sifir").onclick = () => gonder("/api/netlik/sifirla");
$("d-yakin").onclick = () => gonder("/api/yakin", { nokta: D.yakin ? null : [0.5, 0.5] });
tuval.addEventListener("dblclick", (e) => {
  if (!bolge) return;
  const r = tuval.getBoundingClientRect();
  gonder("/api/yakin", { nokta: D.yakin ? null : [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height] });
});

document.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || $("oynatici").open || !D) return;
  const yazi = e.target.matches("input:not([type=checkbox]):not([type=range]), select");
  if (D.roi_duzenle && !yazi) {
    if (e.key === "Enter" && e.target.tagName !== "BUTTON") { e.preventDefault(); return void roiUygula(kutu); }
    if (e.key === "Escape") return void roiDuzenle(false);
    const o = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (o && e.target.type !== "range") {
      e.preventDefault();
      const n = e.shiftKey ? 10 : 1;
      kutu = oturt({ ...kutu, x: kutu.x + o[0] * D.sinir.adim_x * n, y: kutu.y + o[1] * D.sinir.adim_y * n });
      return void kutuDegisti();
    }
  }
  if (yazi || e.repeat) return;
  if (e.key === " " && e.target.tagName !== "BUTTON" && e.target.type !== "checkbox") { e.preventDefault(); kayitDugmesi(); }
  const t = e.key.toLowerCase();
  if (t === "f") foto();
  if (t === "z" && !$("d-yakin").disabled) $("d-yakin").click();
  if (t === "r" && !$("d-roi").disabled && !D.roi_duzenle) roiDuzenle(true);
});

// ---------- tema ----------
function temaUygula(t) {
  if (document.documentElement.dataset.tema === t && $("tema").dataset.t === t) return;
  document.documentElement.dataset.tema = $("tema").dataset.t = t;
  $("tema").title = t === "koyu" ? "Açık temaya geç" : "Koyu temaya geç";
  $("tema").setAttribute("aria-label", $("tema").title);
  try { localStorage.tema = t; } catch { /* gizli pencerede saklanamaz, sunucudaki değer geçerli */ }
}
$("tema").onclick = () => {
  const t = D?.genel.tema === "koyu" ? "acik" : "koyu";
  temaUygula(t);
  gonder("/api/genel", { tema: t });
};

// ---------- kayıtlar sekmesi ----------
function sekme(ad) {
  for (const a of ["ayar", "kayit"]) { $("t-" + a).setAttribute("aria-selected", a === ad); $("p-" + a).hidden = a !== ad; }
}
$("t-ayar").onclick = () => sekme("ayar");
$("t-kayit").onclick = () => { sekme("kayit"); listele(); };
$("d-klasor-ac").onclick = () => gonder("/api/goster", {});
$("d-klasor").onclick = () => gonder("/api/klasor");
const oge = (ad, sinif, metin) => { const e = document.createElement(ad); if (sinif) e.className = sinif; if (metin) e.textContent = metin; return e; };
async function listele() {
  let l;
  try { l = await istek("/api/kayitlar"); } catch { return; }
  $("liste").replaceChildren(...(l.length ? l.map(satir) : [oge("li", "bos", "Henüz kayıt yok. Kaydı başlattığında videoların burada listelenir.")]));
}
function satir(k) {
  const li = oge("li"), q = encodeURIComponent(k.yol), sag = oge("div"), img = oge("img");
  img.src = `/api/kucuk?yol=${q}`; img.alt = "";
  img.onerror = () => img.replaceWith(oge("div", "bos-resim"));
  sag.append(oge("b", "", k.ad));
  const m = [k.foto ? "Fotoğraf" : null, k.sure_sn ? `${tr(k.sure_sn, 1)} sn` : null, k.fps ? `${tr(k.fps, 1)} FPS` : null, bayt(k.bayt)].filter(Boolean).join(", ");
  sag.append(oge("div", "meta", m));
  if (k.dusen_kare) sag.append(oge("div", "meta kotu", `${tr(k.dusen_kare)} kare düştü`));
  if (k.hata) sag.append(oge("div", "meta kotu", k.hata));
  const is = oge("div", "islem");
  if (k.oynar && document.createElement("video").canPlayType(k.ad.endsWith(".mov") ? "video/quicktime" : "video/mp4")) {
    const o = oge("button", "baglanti-dugme", "Oynat"); o.onclick = () => oynat(k); is.append(o);
  }
  const g = oge("button", "baglanti-dugme", "Finder'da göster"); g.onclick = () => gonder("/api/goster", { yol: k.yol });
  is.append(g); sag.append(is); li.append(img, sag);
  return li;
}
function oynat(k) {
  $("oy-ad").textContent = k.ad;
  $("oy-video").src = `/api/dosya?yol=${encodeURIComponent(k.yol)}`;
  $("oynatici").showModal();
  $("oy-video").play().catch(() => {});
}
$("oy-kapat").onclick = () => $("oynatici").close();
$("oynatici").addEventListener("close", () => { $("oy-video").removeAttribute("src"); $("oy-video").load(); });

// ---------- ekranı duruma göre çiz ----------
function engelGoster(baslik, icerik) {
  $("engel").hidden = false;
  if ($("e-baslik").textContent !== baslik) { $("e-baslik").textContent = baslik; $("e-metin").innerHTML = icerik; }
}
const ENGEL = {
  araniyor: ["Kamera aranıyor", "Basler kamerayı USB 3.0 kablosuyla bilgisayara tak. Takılınca görüntü kendiliğinden gelir."],
  usb2: ["Kamera USB 2.0 hızında takılı", `Bu kamera yalnızca USB 3.0 ile çalışır.<ol>
    <li>Arada USB çoklayıcı varsa çıkar, kamerayı doğrudan bilgisayara tak.</li>
    <li>Kamera tarafındaki fişi sonuna kadar bastır, USB-C ucunu çıkarıp hızlıca yeniden tak.</li>
    <li>Düzelmezse 5 Gbps yazan bir kablo ya da dönüştürücü kullan.</li></ol>`],
  mesgul: ["Kamera açılamıyor", "Kamera başka bir programda açık olabilir. pylon Viewer gibi programları kapat; bağlantı kendiliğinden yeniden denenir."],
};
let oncekiDuzenle = false, oncekiOdak = 0, odakYon = 0;

function ciz(d) {
  D = d;
  temaUygula(d.genel.tema);
  const hazir = d.durum === "hazir", kayitta = !!d.kayit, duz_ = d.roi_duzenle;
  $("baglanti").dataset.durum = d.durum;
  $("b-model").textContent = hazir || d.durum === "usb2" ? (d.bilgi.deneme ? "Deneme kamerası" : d.bilgi.model) : ENGEL[d.durum][0];
  $("b-usb").textContent = hazir ? (d.bilgi.usb3 ? "USB 3.0" : "") : "";
  $("b-isi").textContent = hazir && d.canli.sicaklik ? `${tr(d.canli.sicaklik)} °C` : "";
  if (hazir) { $("engel").hidden = true; $("e-baslik").textContent = ""; } else { tuval.hidden = true; engelGoster(...ENGEL[d.durum]); }
  $("sahne-ust").hidden = !hazir;
  document.querySelectorAll("#p-ayar fieldset").forEach((f) => (f.disabled = !hazir));

  // kayıt çubuğu
  const kd = $("kayit-dugme"), bitiyor = d.kayit?.bitiyor;
  kd.disabled = !kayitta && (!hazir || duz_) || !!bitiyor;
  kd.classList.toggle("kayitta", kayitta);
  $("kd-yazi").textContent = bitiyor ? "Dosya kapanıyor" : kayitta ? "Kaydı durdur" : "Kaydı başlat";
  sahne.classList.toggle("kayitta", kayitta && !bitiyor);
  $("d-foto").disabled = !hazir;
  $("kayit-adi").disabled = $("sure-siniri").disabled = kayitta;
  if (document.activeElement !== $("kayit-adi")) $("kayit-adi").value = d.genel.kayit_adi;
  if (document.activeElement !== $("sure-siniri")) $("sure-siniri").value = d.genel.sure_siniri;
  $("sayac").hidden = !kayitta;
  if (kayitta) {
    const k = d.kayit, metin = saat(k.sure);
    $("s-sure").innerHTML = [...metin].map((c) => `<span${c === ":" ? ' class="iki"' : ""}>${c}</span>`).join("");
    $("s-boyut").textContent = `${bayt(k.bayt)}, ${tr(k.kare)} kare`;
    $("s-dusen").textContent = k.dusen ? `${tr(k.dusen)} kare düştü` : k.kuyruk > 0.5 ? "Disk yetişemiyor" : "";
    $("s-dusen").className = "kotu";
  }
  if (kayitNo !== d.kayit_no) {
    if (kayitNo >= 0 && d.son_kayit && d.son_kayit !== null && sonKayitImza !== JSON.stringify(d.son_kayit)) {
      const s = d.son_kayit, neden = { "süre doldu": "Süre doldu. ", "disk doldu": "Disk doldu. ", "kamera bağlantısı koptu": "Kamera bağlantısı koptu. " }[s.bitis] ?? "";
      if (s.hata) bildir(s.hata, { hata: true });
      else bildir(`${neden}Kaydedildi: ${s.dosya} (${tr(s.sure_sn, 1)} sn${s.dusen_kare ? `, ${tr(s.dusen_kare)} kare düştü` : ""})`, { yol: `${s.baslangic.slice(0, 10)}/${s.dosya}` });
    }
    sonKayitImza = JSON.stringify(d.son_kayit);
    kayitNo = d.kayit_no;
    listele();
  }
  $("klasor-yol").textContent = d.genel.klasor.replace(/^\/Users\/[^/]+/, "~");
  $("d-klasor").disabled = kayitta;
  if (!hazir) return;

  const a = d.ayar, s = d.sinir, i = d.bilgi;
  // görüntü üstü
  $("o-fps").textContent = tr(d.fps_olculen, 1);
  $("o-boyut").textContent = `${d.roi.w} × ${d.roi.h}`;
  $("d-yakin").setAttribute("aria-pressed", d.yakin);
  $("d-yakin").disabled = duz_;
  $("d-roi").disabled = kayitta; $("d-roi").hidden = duz_;
  $("roi-cubuk").hidden = !duz_;

  // ROI
  if (duz_ && !kutu) kutu = d.roi_istek ? { ...d.roi_istek } : tamKutu();
  if (duz_ !== oncekiDuzenle) {
    oncekiDuzenle = duz_;
    if (duz_) $("roi-ipucu").textContent = "Kaydedilecek alanı fareyle çiz";
    else kutu = null;
    $("p-roi").textContent = duz_ ? "Uygula" : "Kutu çiz";
    yerlestir();
  }
  const r = duz_ ? kutu : d.roi_istek ?? tamKutu();
  haritaCiz(r); alanlariYaz(r);
  for (const x of ["p-roi", "p-ortala", "p-tam"]) $(x).disabled = kayitta;
  for (const x in ALAN) ALAN[x].disabled = kayitta;
  $("roi-not").textContent = kayitta ? "Kayıt sürerken alan değişmez."
    : `Değerler kameranın adımlarına yuvarlanır: yatayda ${s.adim_x}, dikeyde ${s.adim_y} piksel.`;

  // ışık
  const ikisi = a.oto_pozlama && a.oto_kazanc, biri = a.oto_pozlama || a.oto_kazanc;
  isaretle("a-parlaklik", ikisi, !i.oto_pozlama && !i.oto_kazanc, biri && !ikisi);
  isaretle("a-poz", a.oto_pozlama, !i.oto_pozlama); isaretle("a-kaz", a.oto_kazanc, !i.oto_kazanc);
  $("k-hedef").hidden = !s.hedef; $("k-kaz").hidden = !s.kazanc; $("k-beyaz").hidden = !i.oto_beyaz;
  if (s.hedef) { $("hedef").min = s.hedef[0]; $("hedef").max = s.hedef[1]; yazHedef(a.hedef_parlaklik, !biri); }
  yazPoz((a.oto_pozlama ? d.canli.pozlama : a.pozlama) / 1000, a.oto_pozlama);
  if (s.kazanc) { $("kaz").min = s.kazanc[0]; $("kaz").max = s.kazanc[1]; yazKaz(a.oto_kazanc ? d.canli.kazanc : a.kazanc, a.oto_kazanc); }
  isaretle("a-beyaz", a.oto_beyaz);
  if (d.isik.hist.length) $("hist").firstElementChild.setAttribute("d", "M0 24" + d.isik.hist.map((v, n) => `V${(24 - v * 22).toFixed(1)}H${n + 1}`).join("") + "V24Z");
  const p = d.isik.patlayan, kr = d.isik.karanlik;
  $("isik-not").textContent = p >= 2 ? `Görüntünün %${tr(p, 1)} kadarı bembeyaz, ayrıntı kayboluyor. ${a.oto_pozlama ? "Hedef parlaklığı düşür." : "Pozlamayı kısalt."}`
    : kr >= 25 ? `Görüntünün %${tr(kr, 1)} kadarı simsiyah. Işığı artır ya da ${a.oto_pozlama ? "hedef parlaklığı yükselt" : "pozlamayı uzat"}.` : "";
  $("isik-not").className = "not uyar";

  // hız
  $("fps").max = Math.max(Math.floor(s.fps_en_yuksek), 1);
  isaretle("a-fps", a.fps_en_yuksek, kayitta);
  yazFps(a.fps_en_yuksek ? s.fps_en_yuksek : Math.min(a.fps, s.fps_en_yuksek), kayitta || a.fps_en_yuksek);
  const istenen = a.fps_en_yuksek ? s.fps_en_yuksek : Math.min(a.fps, s.fps_en_yuksek), yavas = d.canli.fps_verilen < istenen * 0.97;
  $("fps-not").textContent = yavas ? `Pozlama ${duz(d.canli.pozlama / 1000, 1)} ms olduğu için hız ${tr(d.canli.fps_verilen, 1)} FPS'te kalıyor. Pozlamayı kısalt.`
    : `Bu alanla en çok ${tr(s.fps_en_yuksek, 1)} FPS. Alanı daraltırsan sınır yükselir.`;
  $("fps-not").className = yavas ? "not uyar" : "not";

  // netlik
  isaretle("a-netlik", d.genel.oto_netlestirme, kayitta); isaretle("a-vurgu", d.genel.netlik_vurgusu);
  const o = d.netlik.tepe ? d.netlik.puan / d.netlik.tepe : 0, od = $("odak-dolu"), olculmez = p > 60 || kr > 60, tepede = o > 0.93 && !olculmez;
  od.style.transform = `scaleX(${o.toFixed(3)})`; od.classList.toggle("tepe", tepede);
  if (Math.abs(o - oncekiOdak) > 0.03) { odakYon = o > oncekiOdak ? 1 : -1; oncekiOdak = o; }
  $("odak-not").textContent = olculmez ? "Görüntü çok parlak ya da çok karanlık, netlik ölçülemiyor. Önce ışığı ayarla." : tepede ? "Şu ana kadarki en net nokta. Halkayı iki yöne yavaşça çevir, çubuk düşerse buraya dön."
    : odakYon > 0 ? "Netlik artıyor, aynı yöne çevirmeye devam et." : "Netlik en iyi noktanın altında. Halkayı ters yöne çevir.";
  $("odak-not").className = tepede ? "not iyi" : "not";

  // kalite
  const n = kaliteler.findIndex((q) => q.id === d.genel.kalite);
  [...$("kalite").children].forEach((b, j) => { b.classList.toggle("dolu", j <= n); b.setAttribute("aria-checked", j === n); b.tabIndex = j === n ? 0 : -1; b.disabled = kayitta; });
  if (n >= 0) { $("q-ad").textContent = kaliteler[n].ad + "."; $("q-aciklama").textContent = kaliteler[n].aciklama; }
  $("q-not").textContent = `Dakikada tahminen ${bayt(d.tahmini_bayt_sn * 60)}.` + (d.bos_alan ? ` Diskteki ${bayt(d.bos_alan)} boş alana ${sureMetni(Math.max(d.bos_alan - 2e9, 0) / d.tahmini_bayt_sn)} kayıt sığar.` : "");

  isaretle("a-yatay", a.yatay_cevir, kayitta); isaretle("a-dikey", a.dikey_cevir, kayitta);
}
let sonKayitImza = null;
istek("/api/durum").then((d) => D || ciz(d)).catch(() => {});   // ilk ekran canlı bağlantıyı beklemesin
baglan();
