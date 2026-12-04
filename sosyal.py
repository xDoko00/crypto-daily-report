# -*- coding: utf-8 -*-
"""
Sosyal medya + ManyChat otomasyonu (günlük, best-effort)
=========================================================

İki iş:
  1. `paylas`  — Günün dikey videosunu GitHub Release asset'i olarak barındırır
     ve Buffer üzerinden Instagram HİKÂYE + X + TikTok'a `SOSYAL_GECIKME_DK`
     (vars. 30) dakika sonrasına zamanlar. Admin Telegram'a saat + gönderi
     id'leri gider; iptal Buffer'dan silerek yapılır.
  2. `manychat` — ManyChat bot alanı `bugun_ozet`'i günün 3 başlığı + "günün kavramı"
     (kavramlar.json, akademi sözlüğünden; tarihe göre deterministik) ile günceller.
     Önce günlük sayaç `bugun_gun_sayac`ı okur, admin'e "Dün N kişi..." yazar, sıfırlar.

Metinler şablonla üretilir (LLM yok). Kanal çizgisi: kâr vaadi / al-sat /
fiyat tahmini yok — şüpheli kelime görülen platforma gönderilmez, admin uyarılır.

Bayraklar (ortam):
  BUFFER_API_KEY / MANYCHAT_API_KEY   gizli anahtarlar (yoksa uyarıyla atlanır)
  SOSYAL_YAYIN=kapali                 sosyal paylaşımı tamamen kapatır
  SOSYAL_KURU=1                       kuru deneme: istekleri maskeli yazdırır, göndermez
  SOSYAL_GECIKME_DK=30                zamanlama gecikmesi (dakika)
  SOSYAL_SAAT_TR=08:30                sabit yayın saati (TSİ). Doluysa gönderi bu saate zamanlanır;
                                      saat geçmişse / çok yakınsa şimdi + SOSYAL_MIN_PAY_DK (vars. 10)
  TIKTOK_KISA=kapali                  TikTok'a 20 sn fragman yerine eski tam video
  IG_FRAGMAN=kapali                   IG hikâyesine ~20 sn fragman yerine eski tam video varyantı
  ELEVENLABS_API_KEY                  IG fragmanının seslendirmesi (yoksa eski varyanta düşer)
  SOSYAL_TASLAK=1                     taslak testi: Buffer'da TASLAK (saveToDraft) oluşturur,
                                      yayınlamaz; çift gönderi kilidi okunmaz/yazılmaz,
                                      release asset adları `-test` ekli
  GH_TOKEN + GITHUB_REPOSITORY        release asset yükleme (`gh` CLI)

Hiçbir hata rapor akışını bozmaz: CLI her durumda 0 ile çıkar.

Kullanım:
  python sosyal.py manychat --rapor rapor.json
  python sosyal.py paylas --rapor rapor.json --video gunaydin.mp4 [--ig-cikti yol]
"""

import argparse
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

KOK = os.path.dirname(os.path.abspath(__file__))
IST = ZoneInfo("Europe/Istanbul")
TR_AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
            "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

SITE_BUGUN = "dogukanlive.com/bugun"
UYARI = "Yatırım tavsiyesi değildir."
X_SINIR = 280
TIKTOK_SINIR = 2200
MANYCHAT_SINIR = 600
BASLIK_SINIR = 90                 # tek başlık en fazla (karakter)
# TikTok "#kriptopara"yı Topluluk Kuralları gerekçesiyle kaldırdı (Eki 2026, hesaba
# uyarı): TikTok'ta kriptoyla ilgili HİÇBİR etiket kullanılmaz, yalnız nötr etiketler.
TIKTOK_ETIKETLER = ["#günaydın", "#gündem", "#ekonomi", "#haber"]
_YASAK_ETIKET_RE = re.compile(r"kripto|crypto|bitcoin|btc|coin")
# X bağlantılı gönderinin erişimini düşürüyor: bağlantı ana gönderide değil,
# altına yanıt (Buffer thread'inin 2. parçası) olarak gider.
X_YANIT = "Detaylı rapor ve grafikler: https://dogukanlive.com/bugun/"

BUFFER_API = "https://api.buffer.com"
ORG_ID = "6ac5fc216cdfcd627dfdac35"
# Kanal kimlikleri sabit DEĞİL: hesap Buffer'a yeniden bağlanınca id değişir
# (8 Eki 2026'da IG hikâyesi böyle kayboldu). Her çalışmada `channels`
# sorgusuyla servis (+ hesap adı) eşleşmesinden bulunur.
PLATFORMLAR = ("instagram", "x", "tiktok")       # gönderim: önce X + TikTok, sonra IG (paylas)
BUFFER_SERVIS = {"instagram": "instagram", "x": "twitter", "tiktok": "tiktok"}
BEKLENEN_HESAP = {"instagram": "dogukanlive", "x": "DogukanDogan", "tiktok": "gercekdogukandogan"}
VIA_BUFFER = ("api", "buffer")
CANLI_DURUMLAR = ("scheduled", "sending", "sent", "needs_approval")
PLATFORM_AD = {"instagram": "Instagram hikâye", "x": "X", "tiktok": "TikTok"}
VARSAYILAN_GECIKME_DK = 30

MANYCHAT_API = "https://api.manychat.com/fb/page/setBotField"
MANYCHAT_ALAN_ID = 5115106        # bugun_ozet
MANYCHAT_ALANLAR_API = "https://api.manychat.com/fb/page/getBotFields"
MANYCHAT_ADLA_API = "https://api.manychat.com/fb/page/setBotFieldByName"
# DM'de BUGÜN yazanlar: flow her çalışmada ikisini de +1 yapar. Günlük olanı her sabah
# okunup admin'e raporlanır ve sıfırlanır; toplam olanı (akademi haftalık huni okur) dokunulmaz.
GUNLUK_SAYAC_ALANI = "bugun_gun_sayac"
TOPLAM_SAYAC_ALANI = "bugun_sayac"

# Günün kavramı: akademi sözlüğünden (src/sozluk.json) sadeleştirilmiş kopya; Actions'ta
# akademi reposu yok. Slug eşleşmesi test_sosyal'da denetlenir.
KAVRAM_DOSYASI = os.path.join(KOK, "kavramlar.json")
SOZLUK_URL = "akademi.dogukanlive.com/sozluk"

RELEASE_TAG = "gunluk-video"
ASSET_SAKLAMA_GUN = 7
_ASSET_RE = re.compile(r"^gunaydin-(\d{4}-\d{2}-\d{2})(-test)?(-ig|-tt)?\.mp4$")

DURUM_DOSYASI = os.path.join(KOK, "state", "sosyal-son.json")
HTTP_TIMEOUT = 30

# Kanal çizgisi filtresi: tam kelime/ifade eşleşmesi (Türkçe küçük harfle).
# "aldı", "satış", "satın aldı" gibi haber dili TAKILMAZ; emir/vaat kipi takılır.
SUPHELI_IFADELER = [
    "al", "sat", "alın", "satın", "al-sat", "al sat", "satın al", "satın alın",
    "kesin", "kesinlikle", "garanti", "garantili", "garantisi", "uçacak", "patlayacak",
    "kaçırma", "kaçırmayın", "hedef fiyat", "fiyat tahmini", "kazandırır",
    "kazandıracak", "zengin", "kâr vaadi", "kar et", "kâr et", "100x", "10x",
]
_SUPHELI_RE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(k) for k in sorted(SUPHELI_IFADELER, key=len, reverse=True))
    + r")(?![\w-])")
# "satın" yalnız başına haberde "satın aldı" olarak geçer; tek başına emir değil.
_SATIN_ALDI_RE = re.compile(r"satın\s+al(?:dı|dığı|ıyor|acak|ım|ma)\w*")


def log(m):
    print(m, file=sys.stderr, flush=True)


def aktions_uyari(m):
    """Actions'ta görünür uyarı satırı (yerelde de zararsız)."""
    print(f"::warning::{m}", flush=True)


# --------------------------------------------------------------------------- #
# Maskeleme
# --------------------------------------------------------------------------- #

def _gizli_degerler(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return [v for k in ("BUFFER_API_KEY", "MANYCHAT_API_KEY", "TELEGRAM_BOT_TOKEN", "GH_TOKEN", "GITHUB_TOKEN",
                        "ELEVENLABS_API_KEY", "COINGECKO_DEMO_API_KEY")
            if (v := (ortam.get(k) or "").strip())]


def gizle(s, ortam=None):
    s = str(s)
    for v in _gizli_degerler(ortam):
        s = s.replace(v, "***")
    s = re.sub(r"bot\d{6,12}:[A-Za-z0-9_-]{10,}", "bot***", s)
    return re.sub(r"(Bearer\s+)\S+", r"\1***", s)


def maskeli_baslik(basliklar):
    return {k: ("Bearer ***" if k.lower() == "authorization" else v) for k, v in basliklar.items()}


# --------------------------------------------------------------------------- #
# Metinler
# --------------------------------------------------------------------------- #

def tr_kucuk(s):
    return (s or "").replace("İ", "i").replace("I", "ı").lower()


def tarih_kisa(rapor):
    g = date.fromisoformat(rapor["id"])
    return f"{g.day} {TR_AYLAR[g.month - 1]}"


def _kisalt(s, sinir):
    s = re.sub(r"\s+", " ", (s or "").strip()).rstrip(".")
    if len(s) <= sinir:
        return s
    kes = s[:sinir - 1]
    if " " in kes:
        kes = kes[:kes.rfind(" ")]
    return kes.rstrip(" ,;:-") + "…"


def basliklar(rapor, adet=3):
    """Günün başlıkları: önce gündem (agenda) başlıkları, eksikse kritik olaylar."""
    sonuc, gorulen = [], set()
    adaylar = [h.get("title") for h in ((rapor.get("sections") or {}).get("agenda") or [])]
    adaylar += [o.get("title") for o in ((rapor.get("brief") or {}).get("criticalEvents") or [])]
    for b in adaylar:
        b = _kisalt(b, BASLIK_SINIR)
        if b and tr_kucuk(b) not in gorulen:
            sonuc.append(b)
            gorulen.add(tr_kucuk(b))
        if len(sonuc) == adet:
            break
    return sonuc


def supheli_kelimeler(metin):
    """Kanal çizgisine aykırı olabilecek ifadeler (boş liste = temiz)."""
    k = _SATIN_ALDI_RE.sub(" ", tr_kucuk(metin))
    return sorted({m.group(1) for m in _SUPHELI_RE.finditer(k)})


def _madde_metni(ust, bas, alt, sinir, en_az=2):
    """`ust` + başlık maddeleri + `alt`; sınıra sığana kadar başlık azaltır/kısaltır."""
    for n in range(len(bas), 0, -1):
        govde = "\n".join(f"• {b}" for b in bas[:n])
        metin = f"{ust}\n\n{govde}\n\n{alt}" if govde else f"{ust}\n\n{alt}"
        if len(metin) <= sinir and (n >= min(en_az, len(bas)) or n == 1):
            return metin
    # en kısa hâli bile sığmıyorsa: tek başlığı kısalt
    bos = len(f"{ust}\n\n• \n\n{alt}")
    tek = _kisalt(bas[0], max(sinir - bos, 10)) if bas else ""
    return (f"{ust}\n\n• {tek}\n\n{alt}" if tek else f"{ust}\n\n{alt}")[:sinir]


def guvenli_etiketler(etiketler):
    """TikTok etiketlerinden kripto çağrışımlı olanları atar (kripto/crypto/bitcoin/btc/coin)."""
    temiz = [e for e in etiketler if not _YASAK_ETIKET_RE.search(tr_kucuk(e))]
    atilan = [e for e in etiketler if e not in temiz]
    if atilan:
        log(f"[sosyal] uyarı: TikTok'tan yasak etiket atıldı: {' '.join(atilan)}")
    return temiz


# --------------------------------------------------------------------------- #
# Sabah postu A/B testi (5-18 Ara 2026; RAPOR: workspace/sabah-postlari/RAPOR.md)
#   A "Günün tek sayısı + soru" (kripto): Pzt, Çar, Cuma, Cmt. Sayı YALNIZ API'den
#     (rapor.market: Korku/Açgözlülük, BTC dominansı, 24 saatlik değişim, hacim).
#   B "Sabah 1 AI aracı" (Salı, Per) / Pazar: "1 haber 1 anlam" (rapor.sabahPostu,
#     yoksa araç). Araç yalnız AI_ARACLARI listesinden; deneyim cümlesi yalnız doğruysa.
# Metin: kanca + 1 net bilgi + kısa soru, <= 80 kelime, em/en tire yok, UTM yok.
# Her post state/sabah-postlari.csv'ye format etiketiyle yazılır.
# --------------------------------------------------------------------------- #

FORMAT_GUNLERI = {0: "A", 1: "B", 2: "A", 3: "B", 4: "A", 5: "A", 6: "B"}   # weekday -> format
POST_KELIME_SINIR = 80
KISA_UYARI = UYARI
TIKTOK_ETIKETLER_B = ["#günaydın", "#yapayzeka", "#teknoloji"]
SABAH_KAYIT_ADI = "sabah-postlari.csv"
SABAH_KAYIT_ALANLARI = ["tarih", "gun", "format", "tur", "konu", "x_id", "tiktok_id", "instagram_id",
                        "tiktok_video", "kelime", "kalip", "metin"]
_TR_GUNLER = ["Pzt", "Salı", "Çar", "Per", "Cuma", "Cmt", "Pazar"]
_TIRE_RE = re.compile(r"\s*[\u2012\u2013\u2014\u2015]\s*")

# Yalnız gerçekten kullanılan araçlar. "bilgi" genel ve doğru bir yetenek; "deneyim"
# yalnız sistemde/üretimde gerçekten olan kullanım (yoksa boş bırakılır, uydurma yok).
AI_ARACLARI = [
    {"ad": "Claude", "bilgi": "Uzun metni okuyor, özetliyor, kod da yazıyor.",
     "deneyim": "Her sabahki kripto raporumun haber kısmını Claude hazırlıyor. "
                "Rakamlar ise doğrudan veri sitelerinden.",
     "soru": "Sen yapay zekaya hangi işini bırakırdın?"},
    {"ad": "ElevenLabs", "bilgi": "Yazıyı sese çeviriyor. İstersen kendi sesinin kopyasıyla.",
     "deneyim": "Bu videodaki sesi ben okumadım. Benim sesimin kopyası, ElevenLabs ile.",
     "soru": "Sen kendi sesinin bir kopyasını ister miydin?"},
    {"ad": "Gemini", "bilgi": "Google'ın yapay zekası. Bir YouTube linki veriyorsun, videoyu özetliyor.",
     "deneyim": "",
     "soru": "En son hangi uzun videoyu yarıda bıraktın?"},
    {"ad": "Remotion", "bilgi": "Videoyu kodla yapıyorsun. Yazı, grafik, geçiş, hepsi kod.",
     "deneyim": "Yüzsüz videolarımda kodu yapay zekaya yazdırıyorum, Remotion videoya çeviriyor.",
     "soru": "Kamera açmadan video yapmayı dener miydin?"},
    {"ad": "Higgsfield", "bilgi": "Yazdığın sahneyi kısa videoya çeviriyor.",
     "deneyim": "Yapay zeka dizilerimdeki sahneleri Higgsfield ile üretiyorum.",
     "soru": "Sen yapay zekayla hangi sahneyi çekmek isterdin?"},
]
B_ARAC_BASLANGIC = date(2026, 12, 5)      # testin ilk günü; B günleri (Salı/Per/Pazar) sırayla döner

A_SORULARI = {
    "korku": ["Sen böyle günlerde piyasaya bakıyor musun, yoksa uzak mı duruyorsun?",
              "Bu sabah sen hangisisin: korkan mı, sakin olan mı?",
              "Sence bu sayı bu hafta değişir mi?"],
    "dominans": ["Sen hangisini daha çok takip ediyorsun: Bitcoin mi, diğerleri mi?",
                 "Bu oranı daha önce duymuş muydun?"],
    "degisim": ["Sen bu sabah fiyata baktın mı, yoksa hiç açmadın mı?",
                "Böyle bir günde sen ne yapıyorsun?"],
    "hacim": ["Sence bu kadar para neden bu kadar hızlı dönüyor?",
              "Bu rakamı tahmin etsen kaç derdin?"],
}


def _sayi_tr(x, ondalik=1):
    """Türkçe sayı: binlik nokta, ondalık virgül (12.345,6)."""
    m = f"{abs(x):,.{ondalik}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if ondalik and m.endswith("," + "0" * ondalik):
        m = m[: -(ondalik + 1)]
    return ("-" if x < 0 else "") + m


def tire_temizle(s):
    """Em/en tireleri virgüle çevirir (metin kuralı)."""
    return _TIRE_RE.sub(", ", s or "").strip()


def kelime_sayisi(metin):
    return len([k for k in (metin or "").split() if not k.startswith("#")])


def gun_formati(gun):
    """'YYYY-MM-DD' ya da date -> 'A' / 'B'."""
    g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
    return FORMAT_GUNLERI[g.weekday()]


def kayit_yolu(durum_yolu=None):
    return os.path.join(os.path.dirname(durum_yolu or DURUM_DOSYASI), SABAH_KAYIT_ADI)


def kayit_oku(yol=None):
    import csv
    try:
        with open(yol or kayit_yolu(), encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def son_kayitlar(gun, gun_sayisi=3, yol=None):
    """`gun`den önceki `gun_sayisi` günün kayıtları (bugün hariç)."""
    g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
    alt = g - timedelta(days=gun_sayisi)
    sonuc = []
    for r in kayit_oku(yol):
        try:
            t = date.fromisoformat(r.get("tarih", ""))
        except ValueError:
            continue
        if alt <= t < g:
            sonuc.append(r)
    return sonuc


def son_konular(gun, gun_sayisi=3, yol=None):
    """Son günlerin sabah postu konuları (report.py istemine 'aynı haberi seçme' diye gider)."""
    return [r.get("konu", "") for r in son_kayitlar(gun, gun_sayisi, yol)]


def kayit_yaz(satir, yol=None):
    import csv
    yol = yol or kayit_yolu()
    os.makedirs(os.path.dirname(yol), exist_ok=True)
    satirlar = [r for r in kayit_oku(yol) if r.get("tarih") != satir.get("tarih")]
    satirlar.append({k: satir.get(k, "") for k in SABAH_KAYIT_ALANLARI})
    satirlar.sort(key=lambda r: r.get("tarih", ""))
    with open(yol, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SABAH_KAYIT_ALANLARI, extrasaction="ignore")
        w.writeheader()
        w.writerows(satirlar)


def _sec(liste, gun):
    g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
    return liste[g.toordinal() % len(liste)]


# --------------------------------------------------------------------------- #
# Çeşitlilik (tekrar/spam koruması). X açık kaynak sıralama kodu: aynı ya da çok
# benzer metni her gün atmak copypasta/spam filtresine girer. Bu yüzden her gün:
#   * açılış kalıbı 8 kalıptan döner (son 7 günde kullanılan kalıp tekrar seçilmez),
#   * cümle yapısı (3), bilgi cümlesi (2-3 söyleyiş), soru ve uyarı söyleyişi döner,
#   * aday metin son 7 günün X metinleriyle karşılaştırılır (rakamlar maskeli);
#     benzerlik BENZERLIK_ESIK'i geçerse sıradaki kalıba geçilir.
# Pazar haberinde Claude'un "hook" alanı (günün kancası) varsa önce o denenir.
# Link ana postta YOK: X'te ilk yanıtta (x_yanit_metni), söyleyişi de günden güne döner.
# --------------------------------------------------------------------------- #

BENZERLIK_GUN = 7
BENZERLIK_ESIK = 0.5

ACILIS_KALIPLARI = {
    "A": [
        ("A1", "Günaydın. Bugünün sayısı: {sayi}."),
        ("A2", "{sayi}. Kripto bu sabah bu sayıyla açıldı."),
        ("A3", "Bu sabahın tek sayısı {sayi}."),
        ("A4", "Günaydın. Tek bir rakam bırakıyorum: {sayi}."),
        ("A5", "Bugünü tek sayıyla anlatsam: {sayi}."),
        ("A6", "Ekranda bu sabah {sayi} yazıyor."),
        ("A7", "Rakamla başlayalım: {sayi}."),
        ("A8", "Günün sayısı {sayi}. Kısaca anlatayım."),
    ],
    "B-arac": [
        ("B1", "Günaydın. Bugünün yapay zeka aracı: {ad}."),
        ("B2", "Bugün tek bir araç anlatıyorum: {ad}."),
        ("B3", "Hiç {ad} kullandın mı?"),
        ("B4", "Sabahın aracı {ad}."),
        ("B5", "Kısa bir öneri: {ad}."),
        ("B6", "Bir araç, iki cümle: {ad}."),
        ("B7", "Yapay zeka köşesi, bugün {ad}."),
        ("B8", "Günaydın. Bu sabah {ad} var."),
    ],
    "B-haber": [
        ("H1", "Günaydın. Bugünün haberi: {baslik}."),
        ("H2", "Bu sabahın haberi: {baslik}."),
        ("H3", "Son 24 saatte şu oldu: {baslik}."),
        ("H4", "Tek haber bırakıyorum: {baslik}."),
        ("H5", "Gözden kaçmasın: {baslik}."),
        ("H6", "{baslik}."),
        ("H7", "Kısa haber: {baslik}."),
        ("H8", "Önemli bir gelişme: {baslik}."),
    ],
}

# Bilgi bloğunun yerleşimi. Hepsi kanca + 1 bilgi + soru; yalnız satır düzeni değişir.
YAPILAR = [
    ("uc", "{acilis}\n\n{bilgi}\n\n{soru}"),
    ("iki", "{acilis} {bilgi}\n\n{soru}"),
    ("sik", "{acilis}\n{bilgi}\n\n{soru}"),
]

ANLAM_KOPRULERI = ["Ne demek? {anlam}.", "Kısaca şöyle. {anlam}.", "Senin için anlamı şu. {anlam}.",
                   "Neden önemli? {anlam}."]

UYARI_SOYLEYISLERI = [UYARI, "Not: yatırım tavsiyesi değildir.", "Bilgi amaçlı, yatırım tavsiyesi değildir.",
                      "Yatırım tavsiyesi değil, sadece bilgi."]

# X ilk yanıtı (link burada). Aynı yanıtın her gün tekrarı da copypasta sayılır.
X_YANITLARI = [
    X_YANIT,
    "Raporun tamamı, grafiklerle: https://dogukanlive.com/bugun/",
    "Bugünün tüm başlıkları burada: https://dogukanlive.com/bugun/",
    "Detayını merak eden için: https://dogukanlive.com/bugun/",
    "Günün kripto raporu: https://dogukanlive.com/bugun/",
]

_SAYI_MASKE_RE = re.compile(r"[%]?\d+(?:[.,]\d+)*")
_KELIME_RE = re.compile(r"\w+", re.UNICODE)


def _gun_sira(gun):
    g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
    return g.toordinal()


def x_yanit_metni(gun):
    """X ilk yanıtı (bağlantı). Söyleyiş günden güne döner; bağlantı hep aynı."""
    try:
        return X_YANITLARI[_gun_sira(str(gun)[:10]) % len(X_YANITLARI)]
    except ValueError:
        return X_YANIT


def _normal_kelimeler(metin):
    """Benzerlik için: küçük harf, rakamlar maskeli (aynı şablon farklı sayıyla da yakalanır)."""
    return _KELIME_RE.findall(_SAYI_MASKE_RE.sub(" 0 ", tr_kucuk(metin or "")))


def benzerlik(a, b):
    """0..1. Kelime dizisi benzerliği (difflib), rakamlar maskeli."""
    import difflib
    ka, kb = _normal_kelimeler(a), _normal_kelimeler(b)
    if not ka or not kb:
        return 0.0
    return difflib.SequenceMatcher(None, ka, kb, autojunk=False).ratio()


def en_yuksek_benzerlik(metin, onceki):
    return max((benzerlik(metin, o) for o in onceki if o), default=0.0)


def _nokta(s):
    s = (s or "").strip()
    return s if not s or s[-1] in ".?!:" else s + "."


def gunun_sayilari(rapor):
    """rapor.market'ten aday sayılar: [(anahtar, puan, sayı_metni, [bilgi söyleyişleri])].
    Puan büyük = daha çarpıcı. Her söyleyiş aynı API verisini söyler, yalnız cümle değişir."""
    m = rapor.get("market") or {}
    adaylar = []
    fg = m.get("fearGreed") or {}
    v = fg.get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = int(round(v))
        etiket = tr_kucuk(fg.get("label") or "")
        ek_etiket = f" Bu \"{etiket}\" demek." if etiket else ""
        dun, hafta = fg.get("previousValue"), fg.get("weekAgoValue")
        ek_gecmis = (f" Dün {int(dun)}, bir hafta önce {int(hafta)} idi."
                     if isinstance(dun, (int, float)) and isinstance(hafta, (int, float)) else "")
        ek_dun = f" Dün {int(dun)} idi." if isinstance(dun, (int, float)) else ""
        bilgiler = [
            f"Kripto Korku ve Açgözlülük Endeksi 100 üzerinden {v}.{ek_etiket}{ek_gecmis}",
            f"Korku ve Açgözlülük Endeksi bu sabah 100 üzerinden {v}.{ek_dun}{ek_etiket}",
            f"Piyasanın ruh hali endeksi 100 üzerinden {v}. Sıfır tam korku, 100 tam açgözlülük demek.{ek_dun}",
        ]
        puan = 3 if (v <= 20 or v >= 80) else 1
        adaylar.append(("korku", puan, str(v), bilgiler))
    btc = ((m.get("coins") or {}).get("BTC") or {}).get("change24h")
    if isinstance(btc, (int, float)) and not isinstance(btc, bool) and abs(btc) >= 1:
        yon = "düştü" if btc < 0 else "yükseldi"
        sayi = "%" + _sayi_tr(abs(btc))
        tm = m.get("totalMarketCapUsd")
        ek_tm = (f" Tüm kripto piyasasının değeri şu an {_sayi_tr(tm / 1e12, 2)} trilyon dolar."
                 if isinstance(tm, (int, float)) and tm > 0 else "")
        ek_tm2 = (f" Kriptonun toplam değeri {_sayi_tr(tm / 1e12, 2)} trilyon dolar."
                  if isinstance(tm, (int, float)) and tm > 0 else "")
        bilgiler = [
            f"Bitcoin son 24 saatte {sayi} {yon}.{ek_tm}",
            f"Dünden bu yana Bitcoin {sayi} {yon}.{ek_tm2}",
            f"Bitcoin 24 saatte {sayi} {yon}. Yorum yok, sadece olanı yazıyorum.",
        ]
        adaylar.append(("degisim", 4 if abs(btc) >= 7 else (2 if abs(btc) >= 4 else 0), sayi, bilgiler))
    dom = m.get("btcDominance")
    if isinstance(dom, (int, float)) and not isinstance(dom, bool) and 0 < dom < 100:
        sayi = "%" + _sayi_tr(dom)
        bilgiler = [
            f"Kripto piyasasındaki paranın {sayi} kadarı Bitcoin'de. Buna Bitcoin dominansı denir. "
            f"Kalanı diğer tüm coinlerde.",
            f"Bitcoin dominansı {sayi}. Yani kriptodaki her 100 liranın yaklaşık {int(round(dom))} lirası Bitcoin'de.",
            f"Bütün coinler bir pasta olsa, pastanın {sayi} kadarı Bitcoin. Buna dominans deniyor.",
        ]
        adaylar.append(("dominans", 1, sayi, bilgiler))
    hacim = m.get("volume24hUsd")
    if isinstance(hacim, (int, float)) and not isinstance(hacim, bool) and hacim > 0:
        sayi = f"{_sayi_tr(hacim / 1e9, 0)} milyar dolar"
        bilgiler = [
            f"Son 24 saatte kripto piyasasında {sayi} el değiştirdi.",
            f"Kripto piyasasında son 24 saatte {sayi} değerinde alım satım yapıldı.",
            f"Bir günde el değiştiren para bu kadar. Sadece kripto piyasasında, son 24 saatte.",
        ]
        adaylar.append(("hacim", 0, sayi, bilgiler))
    return adaylar


def format_a(rapor, gecmis=()):
    """-> ham post (format, tur, konu, grup, degerler, bilgiler, sorular) ya da None.
    Son günlerde kullanılan sayı türü, başka aday varsa tekrar seçilmez."""
    adaylar = gunun_sayilari(rapor)
    if not adaylar:
        return None
    kullanilan = {r.get("tur") for r in gecmis}
    taze = [a for a in adaylar if f"A-{a[0]}" not in kullanilan] or adaylar
    taze.sort(key=lambda a: -a[1])
    anahtar, _, sayi, bilgiler = taze[0]
    return {"format": "A", "tur": f"A-{anahtar}", "konu": f"{anahtar}: {sayi}", "grup": "A",
            "degerler": {"sayi": sayi}, "bilgiler": bilgiler, "sorular": A_SORULARI[anahtar]}


def _b_arac_sirasi(gun):
    """Testin B günleri (Salı/Per/Pazar) araç listesini sırayla döner."""
    g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
    n = sum(1 for i in range((g - B_ARAC_BASLANGIC).days)
            if (B_ARAC_BASLANGIC + timedelta(days=i)).weekday() in (1, 3, 6)) if g >= B_ARAC_BASLANGIC else 0
    return n


def format_b_arac(rapor, gecmis=()):
    kullanilan = {r.get("konu") for r in gecmis}
    sira = _b_arac_sirasi(rapor["id"])
    for i in range(len(AI_ARACLARI)):
        a = AI_ARACLARI[(sira + i) % len(AI_ARACLARI)]
        if f"araç: {a['ad']}" not in kullanilan:
            break
    bilgi = " ".join(x for x in (a["bilgi"], a["deneyim"]) if x)
    return {"format": "B", "tur": "B-arac", "konu": f"araç: {a['ad']}", "grup": "B-arac",
            "degerler": {"ad": a["ad"]}, "bilgiler": [bilgi], "sorular": [a["soru"]]}


def format_b_haber(rapor, gecmis=()):
    """rapor.sabahPostu (report.py istemi, kaynaklı) -> '1 haber 1 anlam'. Uygun değilse None.
    sabahPostu.hook (günün kancası) varsa ilk aday açılış odur."""
    sp = rapor.get("sabahPostu")
    if not isinstance(sp, dict):
        return None
    baslik = tire_temizle(_kisalt(sp.get("title"), BASLIK_SINIR)).rstrip(".")
    anlam = tire_temizle(sp.get("meaning") or "").rstrip(".")
    soru = tire_temizle(sp.get("question") or "")
    if not (baslik and anlam and soru.endswith("?")):
        return None
    if tr_kucuk(baslik) in {tr_kucuk(r.get("konu", "")).replace("haber: ", "", 1) for r in gecmis}:
        return None
    kanca = tire_temizle(sp.get("hook") or "")
    p = {"format": "B", "tur": "B-haber", "konu": f"haber: {baslik}", "grup": "B-haber",
         "degerler": {"baslik": baslik}, "sorular": [soru],
         "bilgiler": [k.format(anlam=anlam) for k in ANLAM_KOPRULERI]}
    if kanca and not supheli_kelimeler(kanca) and "günaydın" not in tr_kucuk(kanca)[:12]:
        # Kanca açılışta; haber başlığı bilgi bloğunun başına geçer.
        p["kanca"] = _nokta(kanca)
    return p


def _metin_gecerli(govde, uyari=None):
    metin = govde + "\n\n" + (uyari or max(UYARI_SOYLEYISLERI, key=len))
    return (kelime_sayisi(metin) <= POST_KELIME_SINIR and len(metin) <= X_SINIR
            and not _TIRE_RE.search(metin) and not supheli_kelimeler(metin))


def cesitlendir(ham, gun, gecmis7=()):
    """Ham posttan günün metnini kurar. Son 7 günde kullanılan açılış kalıbını ve
    BENZERLIK_ESIK'i aşan metni eler; hepsi elenirse en az benzeyeni seçer.
    -> post dict (govde, kalip, uyari, benzerlik eklenmiş) ya da None."""
    if not ham:
        return None
    s = _gun_sira(gun)
    onceki = [r.get("metin", "") for r in gecmis7 if r.get("metin")]
    kullanilan = {r.get("kalip", "").split("/")[0] for r in gecmis7 if r.get("kalip")}
    kaliplar = list(ACILIS_KALIPLARI[ham["grup"]])
    bas = s % len(kaliplar)
    sira = kaliplar[bas:] + kaliplar[:bas]
    if ham.get("kanca"):
        sira = [("kanca", ham["kanca"])] + sira
    bilgiler, sorular = ham["bilgiler"], ham["sorular"]
    adaylar = []
    for j, (kid, sablon) in enumerate(sira):
        yid, yapi = YAPILAR[(s + j) % len(YAPILAR)]
        bilgi = bilgiler[(s + j) % len(bilgiler)]
        soru = sorular[(s + j) % len(sorular)]
        uyarilar = ham.get("uyarilar") or UYARI_SOYLEYISLERI
        uyari = uyarilar[(s + j) % len(uyarilar)]
        if kid == "kanca":
            # Kanca açılışta, başlık arkasında; sığmazsa anlam cümlesi düşer.
            acilis, baslik = sablon, _nokta(ham["degerler"]["baslik"])
            govde = next((g for g in (yapi.format(acilis=acilis, bilgi=f"{baslik} {bilgi}", soru=soru),
                                      f"{acilis}\n\n{baslik}\n\n{soru}")
                          if _metin_gecerli(g, uyari)), None)
            if not govde:
                continue
        else:
            acilis = _nokta(sablon.format(**ham["degerler"]))
            if "{btc_durum}" in sablon and ham.get("bilgi_btc_sonra"):
                bilgi = ham["bilgi_btc_sonra"]
            govde = yapi.format(acilis=acilis, bilgi=bilgi, soru=soru)
            if not _metin_gecerli(govde, uyari) and ham.get("bilgi_yedek"):
                govde = yapi.format(acilis=acilis, bilgi=ham["bilgi_yedek"], soru=soru)
        if not _metin_gecerli(govde, uyari):
            continue
        benz = en_yuksek_benzerlik(govde, onceki)
        adaylar.append(((benz >= BENZERLIK_ESIK, kid in kullanilan, j), govde, kid, yid, uyari, benz))
    if not adaylar:
        return None
    _, govde, kid, yid, uyari, benz = min(adaylar, key=lambda a: a[0])
    p = {k: v for k, v in ham.items() if k not in ("bilgiler", "sorular", "degerler", "kanca", "grup", "uyarilar", "bilgi_yedek", "bilgi_btc_sonra")}
    return dict(p, govde=govde, kalip=f"{kid}/{yid}", uyari=uyari, benzerlik=round(benz, 2))


def _gecerli(p):
    return bool(p) and _metin_gecerli(p["govde"], p.get("uyari"))


def sabah_postu(rapor, gecmis=None, kayit=None, ortam=None):
    """Günün postu: dict(format, plan, tur, konu, govde, kalip, uyari, benzerlik).
    `gecmis` verilmezse son 7 günün kaydı (konu/tür tekrarı için son 3 gün, metin
    benzerliği ve açılış kalıbı için son 7 gün). A günü API verisi yoksa B aracına düşer."""
    gecmis = son_kayitlar(rapor["id"], BENZERLIK_GUN, kayit) if gecmis is None else list(gecmis)
    g = date.fromisoformat(rapor["id"])
    alt3 = (g - timedelta(days=3)).isoformat()
    gecmis3 = [r for r in gecmis if (r.get("tarih") or alt3) >= alt3]
    plan = gun_formati(g)
    hamlar = []
    if g.weekday() in hava_gunleri(ortam):
        plan = "C"
        hamlar = [format_c(rapor, gecmis3), format_a(rapor, gecmis3)]
    elif plan == "A":
        hamlar = [format_a(rapor, gecmis3)]
    elif g.weekday() == 6:
        hamlar = [format_b_haber(rapor, gecmis3)]
    hamlar.append(format_b_arac(rapor, gecmis3))
    for ham in hamlar:
        p = cesitlendir(ham, g, gecmis)
        if _gecerli(p):
            return dict(p, plan=plan)
    p = cesitlendir(format_b_arac(rapor, ()), g, ())
    return dict(p, plan=plan)


def x_metni(rapor, post=None):
    """X ana gönderisi: kanca + 1 bilgi + soru + kısa uyarı. Bağlantı YOK (ilk yanıtta)."""
    post = post or sabah_postu(rapor)
    return f"{post['govde']}\n\n{post.get('uyari') or KISA_UYARI}"


def tiktok_metni(rapor, post=None):
    post = post or sabah_postu(rapor)
    etiket = TIKTOK_ETIKETLER if post["format"] in ("A", "C") else TIKTOK_ETIKETLER_B
    return f"{post['govde']}\n\n{post.get('uyari') or KISA_UYARI}\n\n" + " ".join(guvenli_etiketler(etiket))


# --------------------------------------------------------------------------- #
# Format C "Kripto hava durumu" (ödünç format: TV hava durumu sunumu).
# Yalnız son 24 saatin GERÇEK verisi hava diliyle anlatılır: yağış = düşüş,
# güneş = yükseliş, sis = yönler karışık, hissedilen sıcaklık = korku endeksi.
# Tahmin yok ("haftalık tahmin" değil "dünün raporu"), al-sat yok; metin sondaki
# uyarı bandına kadar formattan çıkmaz. Varsayılan KAPALI (A/B testi bozulmasın):
#   SABAH_HAVA=acik               formatı açar
#   SABAH_HAVA_GUNLERI=2,5        hangi günler (weekday, 0=Pzt; vars. Çar + Cmt, A günlerinin yerine)
# --------------------------------------------------------------------------- #

VARSAYILAN_HAVA_GUNLERI = (2, 5)

ACILIS_KALIPLARI["C"] = [
    ("C1", "Günaydın, kripto hava durumu."),
    ("C2", "Bugün Bitcoin cephesinde {btc_durum}."),
    ("C3", "Kripto hava durumu. Haftalık tahmin yok, dünün raporu var."),
    ("C4", "Dünün kripto hava raporu geldi."),
    ("C5", "Günaydın. Piyasada hava nasıldı, son 24 saat."),
    ("C6", "Kripto haritasına bakalım, son 24 saat."),
    ("C7", "Bu sabahki hava bülteni Bitcoin'den: {btc_durum}."),
    ("C8", "Günaydın. Kripto meteorolojisinden dünün raporu."),
]

HAVA_SORULARI = ["Senin ekranda hava nasıl?",
                 "Sen böyle havada piyasaya bakar mısın?",
                 "Dünün havasını sen nasıl geçirdin?"]

HAVA_UYARILARI = ["Uyarı bandı: tahmin değil, dünün raporu. Yatırım tavsiyesi değil.",
                  "Alt bant: son 24 saatin kaydı, yatırım tavsiyesi değil.",
                  "Uyarı: yalnız geçmiş 24 saat. Yatırım tavsiyesi değil."]


def hava_gunleri(ortam=None):
    """SABAH_HAVA=acik ise format C günleri (weekday kümesi), kapalıysa boş küme."""
    ortam = os.environ if ortam is None else ortam
    if tr_kucuk((ortam.get("SABAH_HAVA") or "").strip()) not in ("acik", "açık", "1", "true", "on"):
        return set()
    ham = (ortam.get("SABAH_HAVA_GUNLERI") or "").strip()
    try:
        gunler = {int(x) for x in ham.split(",") if x.strip()} if ham else set(VARSAYILAN_HAVA_GUNLERI)
    except ValueError:
        gunler = set(VARSAYILAN_HAVA_GUNLERI)
    return {g for g in gunler if 0 <= g <= 6}


def _hava_durumu(degisim):
    """24 saatlik % değişim -> hava. Yalnız olmuş hareketi anlatır."""
    if degisim <= -7:
        return "fırtına uyarısı"
    if degisim <= -3:
        return "sağanak yağış"
    if degisim <= -1:
        return "hafif yağmur"
    if degisim < 1:
        return "parçalı bulutlar"
    if degisim < 3:
        return "güneşli aralıklar"
    if degisim < 7:
        return "bol güneş"
    return "kavurucu sıcak"


def _hareket(degisim):
    if abs(degisim) < 1:
        return "neredeyse yatay"
    return f"%{_sayi_tr(abs(degisim))} {'düşüş' if degisim < 0 else 'yükseliş'}"


def _hissedilen(v):
    return "buz gibi" if v <= 25 else "serin" if v <= 45 else "ılık" if v <= 55 else "sıcak" if v <= 75 else "bunaltıcı"


def format_c(rapor, gecmis=()):
    """Kripto hava durumu. BTC + ETH değişimi yoksa None (A'ya düşer)."""
    m = rapor.get("market") or {}
    coins = m.get("coins") or {}

    def ch(k):
        v = (coins.get(k) or {}).get("change24h")
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    btc, eth = ch("BTC"), ch("ETH")
    if btc is None or eth is None:
        return None
    alt = [v for k, v in ((k, ch(k)) for k in coins if k not in ("BTC", "ETH")) if v is not None]
    if alt and max(alt) > 0.5 and min(alt) < -0.5:
        alt_d = "sis var, yönler karışık"
    elif alt:
        alt_d = _hava_durumu(sum(alt) / len(alt))
    else:
        alt_d = ""
    fg = (m.get("fearGreed") or {}).get("value")
    his = ""
    if isinstance(fg, (int, float)) and not isinstance(fg, bool):
        his = f"{int(round(fg))}, {_hissedilen(fg)}"
    bd, ed = _hava_durumu(btc), _hava_durumu(eth)
    bh, eh = _hareket(btc), _hareket(eth)
    v0 = [f"Bitcoin: {bd}, {bh}.", f"Ethereum: {ed}, {eh}."]
    v1 = [f"Bitcoin'de {bd} var, {bh}.", f"ETH'de {ed}, {eh}."]
    v2 = [f"Bitcoin'de {bd}: {bh}. Ethereum'da {ed}: {eh}."]
    kisa = " ".join(v2)                       # sığmazsa yalnız BTC + ETH
    if alt_d:
        v0.append(f"Altcoinler: {alt_d}.")
        v2.append(f"Altcoinlerde {alt_d}.")
    if his:
        v1.append(f"Hissedilen: {his} (korku endeksi).")
        v2.append(f"Korku endeksi {his}.")
    bilgiler = ["\n".join(v0), "\n".join(v1), " ".join(v2)]
    # Açılış BTC havasını zaten söylediyse (C2/C7) gövde onu tekrar etmez.
    btc_sonra = " ".join([f"Son 24 saatte {bh}.", f"Ethereum'da {ed}: {eh}."] + v2[1:])
    return {"format": "C", "tur": f"C-hava", "konu": f"hava: BTC {bd}, ETH {ed}", "grup": "C",
            "degerler": {"btc_durum": bd}, "bilgiler": bilgiler, "sorular": HAVA_SORULARI,
            "uyarilar": HAVA_UYARILARI, "bilgi_yedek": kisa, "bilgi_btc_sonra": btc_sonra}


def son_acilislar(gun, gun_sayisi=BENZERLIK_GUN, yol=None):
    """Son günlerin X metinlerinin ilk satırı (report.py istemine 'bunlara benzeme' diye gider)."""
    return [(r.get("metin") or "").strip().split("\n")[0] for r in son_kayitlar(gun, gun_sayisi, yol)
            if (r.get("metin") or "").strip()]


@functools.lru_cache(maxsize=4)
def kavramlar(yol=KAVRAM_DOSYASI):
    """-> tuple(dict(slug, ad, aciklama)). Dosya sırası = seçim sırası."""
    with open(yol, encoding="utf-8") as f:
        veri = json.load(f)
    return tuple({"slug": k["slug"], "ad": k["ad"], "aciklama": k["aciklama"]} for k in veri["kavramlar"])


def gunun_kavrami(gun, liste=None):
    """Tarihe göre deterministik kavram (aynı gün hep aynı; ardışık günler sırayla döner).

    `gun`: date ya da 'YYYY-MM-DD'. -> dict ya da None (veri okunamazsa; asla fırlatmaz)."""
    try:
        liste = kavramlar() if liste is None else liste
        if not liste:
            return None
        g = gun if isinstance(gun, date) else date.fromisoformat(str(gun))
        return liste[g.toordinal() % len(liste)]
    except Exception as e:                    # noqa: BLE001
        log(f"[uyarı] günün kavramı seçilemedi: {type(e).__name__}: {e}")
        return None


def kavram_blogu(kavram):
    return (f"🧠 Günün kavramı: {kavram['ad']}\n{kavram['aciklama']}\n"
            f"→ {SOZLUK_URL}/{kavram['slug']}/")


def manychat_metni(rapor, kavram=None):
    """📅 tarih + 3 başlık (+ boş satır + günün kavramı bloğu). Sınırı aşarsa önce başlıklar
    kısaltılır, sonra azaltılır; kavram bloğu korunur. kavram=False: bloksuz (eski metin)."""
    bas = basliklar(rapor, 3)
    ust = f"📅 {tarih_kisa(rapor)}"
    if kavram is None:
        kavram = gunun_kavrami(rapor.get("id"))
    alt = f"\n\n{kavram_blogu(kavram)}" if kavram else ""

    def kur(b):
        return "\n".join([ust] + [f"• {x}" for x in b]) + alt

    for sinir in (BASLIK_SINIR, 70, 55, 40, 30):
        metin = kur([_kisalt(b, sinir) for b in bas])
        if len(metin) <= MANYCHAT_SINIR:
            return metin
    for n in range(len(bas) - 1, -1, -1):
        metin = kur([_kisalt(b, 30) for b in bas[:n]])
        if len(metin) <= MANYCHAT_SINIR:
            return metin
    return (ust + alt)[:MANYCHAT_SINIR]


# --------------------------------------------------------------------------- #
# Zamanlama + çift gönderi koruması
# --------------------------------------------------------------------------- #

def gecikme_dk(ortam=None):
    ortam = os.environ if ortam is None else ortam
    try:
        return max(int((ortam.get("SOSYAL_GECIKME_DK") or VARSAYILAN_GECIKME_DK)), 1)
    except ValueError:
        return VARSAYILAN_GECIKME_DK


def due_at(simdi=None, dakika=VARSAYILAN_GECIKME_DK):
    """-> (Buffer için ISO UTC 'Z' metni, TSİ datetime)."""
    simdi = simdi or datetime.now(timezone.utc)
    if simdi.tzinfo is None:
        simdi = simdi.replace(tzinfo=timezone.utc)
    zaman = (simdi + timedelta(minutes=dakika)).astimezone(timezone.utc).replace(second=0, microsecond=0)
    return zaman.strftime("%Y-%m-%dT%H:%M:%S.000Z"), zaman.astimezone(IST)


SAAT_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
VARSAYILAN_MIN_PAY_DK = 10


def hedef_due(simdi=None, ortam=None):
    """SOSYAL_SAAT_TR doluysa bugün o saat (TSİ); geçmiş/çok yakınsa şimdi + SOSYAL_MIN_PAY_DK.
    Boşsa eski davranış: şimdi + SOSYAL_GECIKME_DK. -> (ISO UTC, TSİ datetime)."""
    ortam = os.environ if ortam is None else ortam
    simdi = simdi or datetime.now(timezone.utc)
    if simdi.tzinfo is None:
        simdi = simdi.replace(tzinfo=timezone.utc)
    m = SAAT_RE.match((ortam.get("SOSYAL_SAAT_TR") or "").strip())
    if not m:
        return due_at(simdi, gecikme_dk(ortam))
    try:
        pay = max(int(ortam.get("SOSYAL_MIN_PAY_DK") or VARSAYILAN_MIN_PAY_DK), 1)
    except ValueError:
        pay = VARSAYILAN_MIN_PAY_DK
    yerel = simdi.astimezone(IST)
    hedef = yerel.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    en_erken = simdi + timedelta(minutes=pay)
    if hedef < en_erken:
        return due_at(simdi, pay)
    z = hedef.astimezone(timezone.utc)
    return z.strftime("%Y-%m-%dT%H:%M:%S.000Z"), hedef


def gun_araligi(gun):
    """TSİ günün [00:00, ertesi 00:00) aralığı, UTC ISO."""
    bas = datetime.combine(date.fromisoformat(gun), datetime.min.time(), IST)
    son = bas + timedelta(days=1)
    f = "%Y-%m-%dT%H:%M:%S.000Z"
    return bas.astimezone(timezone.utc).strftime(f), son.astimezone(timezone.utc).strftime(f)


def durum_oku(yol=DURUM_DOSYASI):
    try:
        with open(yol, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def durum_yaz(gun, platform, post_id, yol=DURUM_DOSYASI):
    d = durum_oku(yol)
    if d.get("tarih") != gun:
        d = {"tarih": gun, "gonderiler": {}}
    d.setdefault("gonderiler", {})[platform] = post_id
    os.makedirs(os.path.dirname(yol), exist_ok=True)
    with open(yol, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.write("\n")


def durumda_gonderilmis(gun, yol=DURUM_DOSYASI):
    d = durum_oku(yol)
    return set((d.get("gonderiler") or {}).keys()) if d.get("tarih") == gun else set()


# --------------------------------------------------------------------------- #
# HTTP (requests; testlerde sahte nesne enjekte edilir)
# --------------------------------------------------------------------------- #

def _http():
    import requests
    return requests


class Buffer:
    POSTLAR_Q = ("query Postlar($input: PostsInput!, $first: Int) { posts(input: $input, first: $first) "
                 "{ edges { node { id channelId status dueAt via text } } } }")
    OLUSTUR_Q = ("mutation Olustur($input: CreatePostInput!) { createPost(input: $input) { "
                 "... on PostActionSuccess { post { id dueAt status channelId error { message } } } "
                 "... on MutationError { __typename message } } }")
    KANALLAR_Q = ("query Kanallar($input: ChannelsInput!) { channels(input: $input) "
                  "{ id service name isDisconnected isLocked } }")

    def __init__(self, anahtar, http=None, kuru=False, taslak=False, kanallar=None):
        self.anahtar = anahtar or ""
        self.http = http
        self.kuru = kuru
        self.taslak = taslak
        self.kanallar = dict(kanallar or {})      # platform -> kanal id (kanallari_bul doldurur)

    def kanallari_bul(self):
        """Buffer'daki kanallardan platform -> id eşlemesini kurar.

        -> (eşleme, sorunlar). Kopuk/kilitli ya da bulunamayan platform eşlemeye
        girmez, sorunlara yazılır. Sorgu başarısızsa fırlatır (çağıran hiçbir
        platforma göndermez)."""
        veri = self._istek(self.KANALLAR_Q, {"input": {"organizationId": ORG_ID}})
        if veri is None:                          # kuru deneme: yer tutucu id
            self.kanallar = {p: f"<{BUFFER_SERVIS[p]}-kanal>" for p in PLATFORMLAR}
            return dict(self.kanallar), []
        kanallar = veri.get("channels")
        if not isinstance(kanallar, list):
            raise RuntimeError("Buffer kanal listesi beklenmeyen biçimde")
        eslesme, sorunlar = {}, []
        for p in PLATFORMLAR:
            adaylar = [k for k in kanallar if (k.get("service") or "").lower() == BUFFER_SERVIS[p]]
            beklenen = BEKLENEN_HESAP[p].lower()
            if len(adaylar) > 1:
                adli = [k for k in adaylar if (k.get("name") or "").lower() == beklenen]
                adaylar = adli or adaylar
                # aynı ada birden çok kanal varsa bağlı olan önce
                adaylar.sort(key=lambda k: bool(k.get("isDisconnected") or k.get("isLocked")))
            if not adaylar:
                sorunlar.append(f"Buffer'da {PLATFORM_AD[p]} kanalı bulunamadı — "
                                f"{BEKLENEN_HESAP[p]} hesabını Buffer'a bağla.")
                continue
            k = adaylar[0]
            if (k.get("name") or "").lower() != beklenen:
                log(f"[sosyal] uyarı: {PLATFORM_AD[p]} kanal adı '{k.get('name')}' "
                    f"(beklenen '{BEKLENEN_HESAP[p]}') — yine de kullanılıyor.")
            if k.get("isDisconnected") or k.get("isLocked"):
                neden = "bağlantısı kopmuş" if k.get("isDisconnected") else "kanalı kilitli"
                sorunlar.append(f"Buffer'da {PLATFORM_AD[p]} ({k.get('name')}) {neden}, yeniden bağla — "
                                f"bugün {PLATFORM_AD[p]} gönderilmedi.")
                continue
            eslesme[p] = k["id"]
        self.kanallar = eslesme
        return dict(eslesme), sorunlar

    def _istek(self, sorgu, degiskenler):
        basliklar = {"Authorization": f"Bearer {self.anahtar}", "Content-Type": "application/json"}
        govde = {"query": sorgu, "variables": degiskenler}
        if self.kuru:
            log("[sosyal][KURU] POST " + BUFFER_API + " " + json.dumps(maskeli_baslik(basliklar)))
            log(json.dumps(govde, ensure_ascii=False, indent=1))
            return None
        http = self.http or _http()
        r = http.post(BUFFER_API, json=govde, headers=basliklar, timeout=HTTP_TIMEOUT)
        d = r.json()
        if d.get("errors"):
            raise RuntimeError("Buffer hatası: " + gizle("; ".join(
                str(e.get("message")) + (f" [{c}]" if (c := (e.get("extensions") or {}).get("code")) else "")
                for e in d["errors"])))
        return d.get("data") or {}

    def bugun_zamanlanmis(self, gun):
        """O TSİ günü için Buffer üzerinden oluşturulmuş canlı gönderisi olan platformlar.

        API ile oluşturulan gönderiler yanıtta `via=buffer` geliyor (8 Eki 2026'da
        doğrulandı; `api` de kabul edilir). `network` = uygulamadan doğrudan
        paylaşım, sayılmaz. Buffer arayüzünden elle zamanlanan gönderi de
        sayılır: o gün o platforma ikinci kez gönderilmez.

        Yalnız canlı durumlar sayılır; taslak (draft) SAYILMAZ (taslak testi
        gerçek zamanlamayı engellememeli), `error` da sayılmaz. Durum süzgeci
        istemcide: Buffer `status` filtresine birden çok değer verilince boş
        dönüyor (8 Eki 2026'da doğrulandı)."""
        bas, son = gun_araligi(gun)
        if not self.kanallar:
            return set()
        ters = {v: k for k, v in self.kanallar.items()}
        veri = self._istek(self.POSTLAR_Q, {"first": 50, "input": {
            "organizationId": ORG_ID,
            "filter": {"channelIds": list(self.kanallar.values()),
                       "dueAt": {"start": bas, "end": son}}}})
        if veri is None:
            return set()
        bulunan = set()
        for e in (veri.get("posts") or {}).get("edges") or []:
            n = e.get("node") or {}
            if n.get("via") in VIA_BUFFER and n.get("channelId") in ters and n.get("status") in CANLI_DURUMLAR:
                bulunan.add(ters[n["channelId"]])
        return bulunan

    def gonderi_girdisi(self, platform, video_url, metin, due):
        if platform not in self.kanallar:
            raise RuntimeError(f"{PLATFORM_AD[platform]} için Buffer kanalı çözülmedi")
        girdi = {"channelId": self.kanallar[platform], "schedulingType": "automatic",
                 "mode": "customScheduled", "dueAt": due,
                 "assets": [{"video": {"url": video_url}}]}
        if platform == "instagram":
            girdi["metadata"] = {"instagram": {"type": "story", "shouldShareToFeed": False}}
        else:
            girdi["text"] = metin
        if platform == "x":
            # Buffer thread: ilk parça ana gönderi (video burada), ikincisi ona yanıt.
            # Doküman: tüm parçalar `thread`te olmalı, üst `text` = ilk parça.
            girdi["metadata"] = {"twitter": {"thread": [
                {"text": metin, "assets": girdi["assets"]},
                {"text": x_yanit_metni(due), "assets": []}]}}
        if self.taslak:
            girdi["saveToDraft"] = True       # yayınlanmaz; dueAt yalnız bilgi amaçlı kalır
        return girdi

    def gonderi_olustur(self, platform, video_url, metin, due):
        veri = self._istek(self.OLUSTUR_Q, {"input": self.gonderi_girdisi(platform, video_url, metin, due)})
        if veri is None:
            return "KURU"
        sonuc = veri.get("createPost") or {}
        post = sonuc.get("post") or {}
        if post.get("id"):
            hata = (post.get("error") or {}).get("message")
            if post.get("status") == "error" or hata:
                raise RuntimeError(f"Buffer gönderiyi oluşturdu ama hatalı işaretledi (id {post['id']}, "
                                   f"durum {post.get('status')}): " + gizle(hata or "ayrıntı yok"))
            return post["id"]
        raise BufferReddi(sonuc.get("__typename") or "MutationError",
                          gizle(sonuc.get("message") or "bilinmeyen yanıt"))


class BufferReddi(RuntimeError):
    """createPost MutationError (ör. InvalidInputError) döndü."""

    def __init__(self, tur, mesaj):
        self.tur, self.mesaj = tur, mesaj
        super().__init__(f"Buffer reddetti ({tur}): {mesaj}")


def manychat_govdesi(metin):
    return {"field_id": MANYCHAT_ALAN_ID, "field_value": metin}


def _manychat_basliklari(anahtar):
    return {"Authorization": f"Bearer {anahtar}", "Content-Type": "application/json",
            "Accept": "application/json"}


def manychat_guncelle(rapor, anahtar, http=None, kuru=False):
    metin = manychat_metni(rapor)
    basliklar_ = _manychat_basliklari(anahtar)
    govde = manychat_govdesi(metin)
    if kuru:
        log("[manychat][KURU] POST " + MANYCHAT_API + " " + json.dumps(maskeli_baslik(basliklar_)))
        log(json.dumps(govde, ensure_ascii=False, indent=1))
        return metin
    http = http or _http()
    r = http.post(MANYCHAT_API, json=govde, headers=basliklar_, timeout=HTTP_TIMEOUT)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if d.get("status") != "success":
        raise RuntimeError(f"ManyChat yanıtı: HTTP {getattr(r, 'status_code', '?')} {gizle(d)[:300]}")
    return metin


def manychat_alanlari(anahtar, http=None):
    """GET getBotFields -> {alan adı: değer}. Hata/başarısız yanıtta fırlatır."""
    http = http or _http()
    r = http.get(MANYCHAT_ALANLAR_API, headers=_manychat_basliklari(anahtar), timeout=HTTP_TIMEOUT)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if d.get("status") != "success":
        raise RuntimeError(f"ManyChat getBotFields: HTTP {getattr(r, 'status_code', '?')} {gizle(d)[:300]}")
    return {a.get("name"): a.get("value") for a in (d.get("data") or []) if isinstance(a, dict)}


def manychat_alan_yaz(anahtar, ad, deger, http=None):
    """POST setBotFieldByName. Başarısızsa fırlatır."""
    http = http or _http()
    r = http.post(MANYCHAT_ADLA_API, json={"field_name": ad, "field_value": deger},
                  headers=_manychat_basliklari(anahtar), timeout=HTTP_TIMEOUT)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if d.get("status") != "success":
        raise RuntimeError(f"ManyChat setBotFieldByName({ad}): HTTP {getattr(r, 'status_code', '?')} "
                           f"{gizle(d)[:300]}")


def _sayi(v):
    """Bot alanı değeri -> int (boş/None = 0). Sayıya çevrilemezse ValueError."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return 0
    return int(float(v))


def gunluk_sayac(anahtar, http=None, bildir=None, kuru=False):
    """`bugun_gun_sayac`ı okur -> admin'e "Dün N kişi..." -> 0'a sıfırlar. -> N ya da None.

    Alan yoksa / hata olursa yalnız uyarı loglanır (admin'e bildirim yok); asla fırlatmaz."""
    if kuru:
        log(f"[manychat][KURU] GET {MANYCHAT_ALANLAR_API} → {GUNLUK_SAYAC_ALANI} okunur, admin'e "
            f"bildirilir, POST {MANYCHAT_ADLA_API} ile 0'a sıfırlanır")
        return None
    try:
        alanlar = manychat_alanlari(anahtar, http=http)
        if GUNLUK_SAYAC_ALANI not in alanlar:
            m = f"ManyChat '{GUNLUK_SAYAC_ALANI}' alanı yok — günlük sayaç raporu atlandı."
            log("[uyarı] " + m)
            aktions_uyari("[manychat] " + m)
            return None
        n = _sayi(alanlar[GUNLUK_SAYAC_ALANI])
        try:
            toplam = _sayi(alanlar.get(TOPLAM_SAYAC_ALANI)) if TOPLAM_SAYAC_ALANI in alanlar else None
        except ValueError:
            toplam = None
        metin = f"Dün {n} kişi DM'den BUGÜN yazdı" + (f" (toplam: {toplam})" if toplam is not None else "")
        if bildir:
            bildir(metin)
        log(f"[manychat] {metin}")
        if n != 0:
            try:
                manychat_alan_yaz(anahtar, GUNLUK_SAYAC_ALANI, 0, http=http)
            except Exception as e:            # noqa: BLE001
                m = f"ManyChat günlük sayaç sıfırlanamadı: {type(e).__name__}: {gizle(e)[:300]}"
                log("[uyarı] " + m)
                aktions_uyari("[manychat] " + m)
                if bildir:
                    bildir(f"⚠️ {GUNLUK_SAYAC_ALANI} sıfırlanamadı, yarınki sayı birikimli olacak.")
                return n
            log(f"[manychat] {GUNLUK_SAYAC_ALANI} sıfırlandı.")
        return n
    except Exception as e:                    # noqa: BLE001
        m = f"ManyChat günlük sayaç okunamadı/sıfırlanamadı: {type(e).__name__}: {gizle(e)[:300]}"
        log("[uyarı] " + m)
        aktions_uyari("[manychat] " + m)
        return None


# --------------------------------------------------------------------------- #
# Telegram (admin) — düz metin
# --------------------------------------------------------------------------- #

def telegram_bildir(metin, ortam=None, http=None, kuru=False):
    ortam = os.environ if ortam is None else ortam
    if kuru:
        log("[sosyal][KURU] Telegram admin mesajı:\n" + metin)
        return
    tok, chat = (ortam.get("TELEGRAM_BOT_TOKEN") or "").strip(), (ortam.get("TELEGRAM_ADMIN_CHAT_ID") or "").strip()
    if not (tok and chat):
        log("[sosyal] Telegram admin bilgisi yok — bildirim atlandı.")
        return
    try:
        http = http or _http()
        r = http.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": metin[:4000], "disable_web_page_preview": True},
                      timeout=HTTP_TIMEOUT)
        if not r.json().get("ok"):
            raise RuntimeError(str(r.json().get("description")))
    except Exception as e:                    # noqa: BLE001
        log(f"[uyarı] Telegram bildirimi gönderilemedi: {gizle(e)}")


# --------------------------------------------------------------------------- #
# GitHub Release asset barındırma (`gh` CLI)
# --------------------------------------------------------------------------- #

def asset_adlari(gun, test=False):
    ek = "-test" if test else ""
    return f"gunaydin-{gun}{ek}.mp4", f"gunaydin-{gun}{ek}-ig.mp4"


def tiktok_asset_adi(gun, test=False):
    return f"gunaydin-{gun}{'-test' if test else ''}-tt.mp4"


def silinecek_assetler(adlar, bugun, gun_sayisi=ASSET_SAKLAMA_GUN):
    """Adı `gunaydin-YYYY-MM-DD(-test)(-ig).mp4` olup `gun_sayisi` günden eski assetler."""
    sinir = date.fromisoformat(bugun) - timedelta(days=gun_sayisi)
    sil = []
    for ad in adlar:
        m = _ASSET_RE.match(ad)
        if m and date.fromisoformat(m.group(1)) < sinir:
            sil.append(ad)
    return sorted(sil)


def depo_adi(ortam=None):
    ortam = os.environ if ortam is None else ortam
    if ortam.get("GITHUB_REPOSITORY"):
        return ortam["GITHUB_REPOSITORY"]
    try:
        url = subprocess.run(["git", "-C", KOK, "remote", "get-url", "origin"], capture_output=True,
                             text=True, check=True).stdout.strip()
        m = re.search(r"github\.com[:/]([^/]+/[^/.]+)", url)
        if m:
            return m.group(1)
    except Exception:                         # noqa: BLE001
        pass
    return "xDoko00/crypto-daily-report"


def asset_url(depo, ad):
    return f"https://github.com/{depo}/releases/download/{RELEASE_TAG}/{ad}"


class Release:
    def __init__(self, depo, calistir=None, kuru=False):
        self.depo = depo
        self.kuru = kuru
        self.calistir = calistir or (lambda a: subprocess.run(a, capture_output=True, text=True))

    def _gh(self, *args, kontrol=True):
        komut = ["gh", "release", *args, "--repo", self.depo]
        if self.kuru:
            log("[sosyal][KURU] " + " ".join(komut))
            return None
        p = self.calistir(komut)
        if kontrol and p.returncode != 0:
            raise RuntimeError(f"gh release {args[0]} başarısız: {gizle(p.stderr or p.stdout)[:300]}")
        return p

    def hazirla(self):
        p = self._gh("view", RELEASE_TAG, "--json", "assets", kontrol=False)
        if p is None:
            return []
        if p.returncode != 0:
            self._gh("create", RELEASE_TAG, "--prerelease", "--latest=false",
                     "--title", "Günlük video (otomatik)",
                     "--notes", "Günaydın Kripto günlük videoları — sosyal medya zamanlaması için "
                                "geçici barındırma. 7 günden eski dosyalar otomatik silinir.")
            return []
        try:
            return [a["name"] for a in json.loads(p.stdout or "{}").get("assets") or []]
        except ValueError:
            return []

    def yukle(self, yollar):
        self._gh("upload", RELEASE_TAG, *yollar, "--clobber")

    def temizle(self, adlar, bugun):
        silinen = []
        for ad in silinecek_assetler(adlar, bugun):
            try:
                self._gh("delete-asset", RELEASE_TAG, ad, "--yes")
                silinen.append(ad)
            except Exception as e:            # noqa: BLE001
                log(f"[uyarı] Eski asset silinemedi ({ad}): {e}")
        return silinen


def url_erisilebilir(url, http=None):
    try:
        http = http or _http()
        r = http.head(url, allow_redirects=True, timeout=HTTP_TIMEOUT)
        return r.status_code == 200
    except Exception:                         # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# Instagram hikâyesi: ~20 sn'lik FRAGMAN (video/fragman.py: kanca + başlıklar +
# BTC grafikli "DM'den BUGÜN yaz" kapanışı). Fragman üretilemezse eski varyant:
# tam video boyunca küçük "Günün kavramı DM'de · BUGÜN yaz" hapı (her ~5 sn kısa nabız) + son
# ~3 sn'de büyük çağrı (60 sn sınırı için hızlandırma). X ve TikTok'a tam video gider.
# --------------------------------------------------------------------------- #

IG_CAGRI_SN = 3.0
IG_CAGRI_METIN = "DM'den BUGÜN yaz"
# Küçük hap: günün kavramı DM'de. Uzun metin sığmazsa kısa varyant, o da sığmazsa yazı
# küçülür (hap_metni_sec). Genişlik sınırı gölgesiz; nabızla %12 büyüse de 1080'e sığar.
IG_HAP_METIN = "Günün kavramı DM'de · BUGÜN yaz"
IG_HAP_METIN_KISA = "Günün kavramı DM'de → BUGÜN yaz"
IG_HAP_MAKS_GEN = 900
# Son saniyelerin iki satırlı çağrısı (kavram varsa): "Bugün: RSI nedir?" + "DM'den BUGÜN yaz".
IG_CAGRI2_Y = 1548                # y 1548-1698: boş bant içinde, IG yanıt kutusunun (y>1720) üstü
IG_CAGRI2_YUKSEKLIK = 150
IG_CAGRI2_MAKS_GEN = 1000
# Yerleşim (1080x1920): kartlar/altyazı (merkez cizim.ALTYAZI_Y=1430, iki satırda
# alt kenar ~1500), Doğan balonu (y 1096-1328) ve ilerleme çubuğu (üst) dışında
# kalan boş bant y≈1540-1700. IG hikâye arayüzü üst ~250 px ve alt ~200 px'i
# (y>1720) kapattığı için ikisi de bu bandın içinde.
IG_CAGRI_Y = 1560                 # büyük çağrı: y 1560-1672, yatay ortalı
IG_CAGRI_YUKSEKLIK = 112
IG_HAP_MERKEZ = (540, 1610)       # küçük hap: ~494x76 (gölgesiz), x≈293-787, y≈1572-1648
IG_HAP_YUKSEKLIK = 76
IG_NABIZ_ARALIK = 5.0             # sn
IG_NABIZ_SURE = 0.5               # sn
IG_NABIZ_GENLIK = 0.12            # %12 büyüyüp küçülür
# Buffer IG hikâyesini 1 dk'dan uzunsa reddeder (9 Eki 2026: 63,8 sn → InvalidInputError).
IG_MAX_SN = 59.5                  # bunu aşan varyant hızlandırılır
IG_HEDEF_SN = 59.0                # hızlandırma hedefi (katsayı = süre / 59)
IG_MAX_HIZ = 1.15                 # daha fazlası (~68 sn üstü) bozuk duyulur: IG atlanır
IG_FRAGMAN_BAYRAK = "IG_FRAGMAN"  # =kapali: fragman yerine eski tam video varyantı
IG_FRAGMAN_SURE_SN = 240          # fragman alt süreci üst sınırı (adım sınırı 10 dk)


def hap_genisligi(metin, yazi_boyut, ic, ok_gen):
    """hap_ciz'in gölgesiz genişliği (px)."""
    from video import cizim as cz
    return int(ic + cz.font(yazi_boyut, 800).getlength(metin) + int(ok_gen * 0.55) + ok_gen + ic)


def hap_metni_sec(yazi_boyut, ic, ok_gen, maks=IG_HAP_MAKS_GEN):
    """-> (metin, yazı boyutu): önce uzun, sonra kısa varyant; ikisi de sığmazsa yazı küçülür."""
    for boyut in range(yazi_boyut, 19, -2):
        for metin in (IG_HAP_METIN, IG_HAP_METIN_KISA):
            if hap_genisligi(metin, boyut, ic, ok_gen) <= maks:
                return metin, boyut
    return IG_HAP_METIN, 20


def _asagi_ok(d, ox, orta, ok_gen):
    sap = max(ok_gen * 0.3, 4)
    u = ok_gen * 0.8
    d.rectangle((ox + ok_gen / 2 - sap / 2, orta - u * 0.95, ox + ok_gen / 2 + sap / 2, orta + u * 0.15),
                fill=(0, 0, 0, 255))
    d.polygon([(ox, orta + u * 0.05), (ox + ok_gen, orta + u * 0.05), (ox + ok_gen / 2, orta + u * 0.8)],
              fill=(0, 0, 0, 255))


def hap_ciz(yukseklik, yazi_boyut, ic, ok_gen, golge=True, metin=IG_CAGRI_METIN):
    """Kırpılmış RGBA hap: sarı zemin, siyah yazı + çizilmiş aşağı ok (emoji fontuna güvenmez)."""
    from PIL import Image, ImageDraw
    from video import cizim as cz
    f = cz.font(yazi_boyut, 800)
    yazi_gen = f.getlength(metin)
    bosluk = int(ok_gen * 0.55)
    gen = hap_genisligi(metin, yazi_boyut, ic, ok_gen)
    pay = 8 if golge else 0
    im = Image.new("RGBA", (gen + pay, yukseklik + pay), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = yukseklik // 2
    if golge:
        d.rounded_rectangle((4, 6, gen + 3, yukseklik + 5), radius=r, fill=(0, 0, 0, 110))
    d.rounded_rectangle((0, 0, gen - 1, yukseklik - 1), radius=r, fill=cz.ACCENT + (255,))
    orta = yukseklik // 2
    d.text((ic, orta), metin, font=f, fill=(0, 0, 0, 255), anchor="lm")
    _asagi_ok(d, ic + yazi_gen + bosluk, orta, ok_gen)
    return im


def kavram_sorusu(kavram):
    return f"Bugün: {kavram['ad']} nedir?"


def cagri_iki_satir(kavram, ikon=None, maks=IG_CAGRI2_MAKS_GEN):
    """İki satırlı RGBA çağrı hapı: "Bugün: <kavram> nedir?" + "DM'den BUGÜN yaz".
    `ikon` (RGBA, ör. 📩 emojisi) verilirse solda; yoksa sağda çizilmiş aşağı ok."""
    from PIL import Image, ImageDraw
    from video import cizim as cz
    Y, ic, ara, ok_gen = IG_CAGRI2_YUKSEKLIK, 48, 22, 40
    ust = kavram_sorusu(kavram)
    sabit = ic * 2 + ((ikon.width + ara) if ikon is not None else (ara + ok_gen))
    b1, b2 = 44, 56
    while True:
        f1, f2 = cz.font(b1, 700), cz.font(b2, 800)
        yazi = max(f1.getlength(ust), f2.getlength(IG_CAGRI_METIN))
        if sabit + yazi <= maks or b1 <= 24:
            break
        b1, b2 = b1 - 2, max(b2 - 2, 40)
    gen = int(sabit + yazi)
    im = Image.new("RGBA", (gen + 8, Y + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = 48
    d.rounded_rectangle((4, 6, gen + 3, Y + 5), radius=r, fill=(0, 0, 0, 110))
    d.rounded_rectangle((0, 0, gen - 1, Y - 1), radius=r, fill=cz.ACCENT + (255,))
    x = ic
    if ikon is not None:
        im.alpha_composite(ikon, (ic, (Y - ikon.height) // 2))
        x = ic + ikon.width + ara
    d.text((x, int(Y * 0.31)), ust, font=f1, fill=(0, 0, 0, 255), anchor="lm")
    d.text((x, int(Y * 0.69)), IG_CAGRI_METIN, font=f2, fill=(0, 0, 0, 255), anchor="lm")
    if ikon is None:
        _asagi_ok(d, x + yazi + ara, Y // 2, ok_gen)
    return im


def cagri_katmani(yol, w=1080, h=1920, kavram=None):
    """Son saniyelerin büyük çağrısı: saydam 1080x1920 PNG. Kavram varsa iki satırlı."""
    from PIL import Image
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if kavram:
        hap = cagri_iki_satir(kavram)
        im.alpha_composite(hap, ((w - hap.width) // 2, IG_CAGRI2_Y))
    else:
        hap = hap_ciz(IG_CAGRI_YUKSEKLIK, 58, 44, 40)
        im.alpha_composite(hap, ((w - hap.width) // 2, IG_CAGRI_Y))
    im.save(yol)
    return yol


def kucuk_hap(yol):
    """Video boyunca duran küçük hap (kırpılmış PNG): "Günün kavramı DM'de · BUGÜN yaz"."""
    metin, boyut = hap_metni_sec(40, 30, 28)
    hap_ciz(IG_HAP_YUKSEKLIK, boyut, 30, 28, metin=metin).save(yol)
    return yol


def _sure(yol):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", yol],
                       capture_output=True, text=True, check=True)
    return float(p.stdout.strip())


def nabiz_olcegi(t, aralik=IG_NABIZ_ARALIK, sure=IG_NABIZ_SURE, genlik=IG_NABIZ_GENLIK):
    """Python karşılığı (test için): her `aralik` sn'de bir `sure` sn'lik yumuşak büyüme."""
    import math
    m = t % aralik
    return 1 + genlik * math.sin(math.pi * m / sure) if (t >= aralik and m < sure) else 1.0


def _nabiz_ifadesi():
    a, s_, g = IG_NABIZ_ARALIK, IG_NABIZ_SURE, IG_NABIZ_GENLIK
    return f"(1+{g}*sin(PI*mod(t,{a})/{s_})*lt(mod(t,{a}),{s_})*gte(t,{a}))"


def ig_varyant_komutu(girdi, kucuk, buyuk, cikti, sure, cagri_sn=IG_CAGRI_SN, nabiz=True):
    bas = max(sure - cagri_sn, 0.0)
    cx, cy = IG_HAP_MERKEZ
    if nabiz:
        olcek = _nabiz_ifadesi()
        hap = f"[1:v]format=rgba,scale=w='trunc(iw*{olcek}/2)*2':h='trunc(ih*{olcek}/2)*2':eval=frame[h];"
    else:
        hap = "[1:v]format=rgba[h];"
    filtre = (hap
              + f"[2:v]format=rgba,fade=t=in:st={bas:.2f}:d=0.3:alpha=1[c];"
              + f"[0:v][h]overlay=x='{cx}-w/2':y='{cy}-h/2':enable='lt(t,{bas:.2f})'[a];"
              + f"[a][c]overlay=0:0:enable='gte(t,{bas:.2f})'[v]")
    return ["ffmpeg", "-y", "-v", "error", "-i", girdi,
            "-framerate", "30", "-loop", "1", "-t", f"{sure:.2f}", "-i", kucuk,
            "-framerate", "30", "-loop", "1", "-t", f"{sure:.2f}", "-i", buyuk,
            "-filter_complex", filtre, "-map", "[v]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-profile:v", "high", "-level", "4.1", "-c:a", "copy", "-movflags", "+faststart", cikti]


class IgCokUzun(RuntimeError):
    """Video IG hikâye sınırına makul hızlandırmayla sığmıyor."""

    def __init__(self, sure):
        self.sure = sure
        super().__init__(f"IG hikâyesi için video çok uzun: {sure:.1f} sn "
                         f"(sınır {IG_MAX_SN:g} sn, en fazla {IG_MAX_HIZ:g}x hızlandırılır)")


def ig_hiz_katsayisi(sure, sinir=IG_MAX_SN, hedef=IG_HEDEF_SN, en_fazla=IG_MAX_HIZ):
    """IG hikâyesi (Buffer: en fazla 1 dk) için hız katsayısı.

    -> None (sığıyor) ya da sure/hedef. Katsayı `en_fazla`yı aşarsa IgCokUzun."""
    if sure <= sinir:
        return None
    k = sure / hedef
    if k > en_fazla:
        raise IgCokUzun(sure)
    return k


def ig_hizlandir_komutu(girdi, cikti, katsayi, ses=True):
    """Tüm varyantı (hap, nabız, son çağrı dahil) orantılı hızlandırır."""
    k = f"{katsayi:.4f}"
    if ses:
        filtre = f"[0:v]setpts=PTS/{k}[v];[0:a]atempo={k}[a]"
        eslem = ["-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    else:
        filtre = f"[0:v]setpts=PTS/{k}[v]"
        eslem = ["-map", "[v]"]
    return (["ffmpeg", "-y", "-v", "error", "-i", girdi, "-filter_complex", filtre] + eslem
            + ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
               "-profile:v", "high", "-level", "4.1", "-movflags", "+faststart", cikti])


def _ses_var_mi(yol):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", yol], capture_output=True, text=True, check=True)
    return bool(p.stdout.strip())


def ig_varyant_uret(girdi, cikti, calisma, kavram=None):
    sure = _sure(girdi)
    katsayi = ig_hiz_katsayisi(sure)          # çok uzunsa boşuna üretmeden IgCokUzun
    kucuk = kucuk_hap(os.path.join(calisma, "ig-hap.png"))
    cagri_yolu = os.path.join(calisma, "ig-cagri.png")
    buyuk = cagri_katmani(cagri_yolu, kavram=kavram) if kavram else cagri_katmani(cagri_yolu)
    hedef = os.path.join(calisma, "ig-ham.mp4") if katsayi else cikti
    try:
        subprocess.run(ig_varyant_komutu(girdi, kucuk, buyuk, hedef, sure), check=True)
    except subprocess.CalledProcessError:
        # Eski ffmpeg'de scale `t` değişkeni yok: nabızsız (sabit hap) üret.
        log("[sosyal] nabızlı IG varyantı üretilemedi, sabit hapla deneniyor")
        subprocess.run(ig_varyant_komutu(girdi, kucuk, buyuk, hedef, sure, nabiz=False), check=True)
    if katsayi:
        subprocess.run(ig_hizlandir_komutu(hedef, cikti, katsayi, ses=_ses_var_mi(hedef)), check=True)
        yeni = _sure(cikti)
        log(f"[sosyal] IG varyantı {sure:.2f} sn → {yeni:.2f} sn ({katsayi:.4f}x hızlandırıldı)")
        if yeni > IG_MAX_SN:
            raise RuntimeError(f"IG varyantı hızlandırmadan sonra hâlâ {yeni:.2f} sn (sınır {IG_MAX_SN:g})")
    return cikti


def fragman_kapali_mi(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return tr_kucuk((ortam.get(IG_FRAGMAN_BAYRAK) or "").strip()) in ("kapali", "kapalı", "0", "false", "off")


class FragmanZamanAsimi(RuntimeError):
    pass


def ig_fragman_uret(rapor, cikti, calisma, sure_siniri=None, popen=subprocess.Popen):
    """Fragmanı AYRI süreçte, zaman sınırıyla üretir (takılırsa öldürülür, adım sınırını
    yemez). Hata/zaman aşımında fırlatır; ig_hikaye_uret eski varyanta düşer."""
    from video.calistir import _oldur
    sure_siniri = IG_FRAGMAN_SURE_SN if sure_siniri is None else sure_siniri
    rapor_yolu = os.path.join(calisma, "fragman-rapor.json")
    with open(rapor_yolu, "w", encoding="utf-8") as f:
        json.dump(rapor, f, ensure_ascii=False)
    p = popen([sys.executable, "-m", "video.fragman", "--rapor", rapor_yolu, "--cikti", cikti,
               "--calisma", calisma], cwd=KOK, start_new_session=(os.name != "nt"))
    try:
        kod = p.wait(timeout=sure_siniri)
    except subprocess.TimeoutExpired:
        _oldur(p)
        raise FragmanZamanAsimi(f"IG fragmanı {sure_siniri:g} sn içinde bitmedi, durduruldu")
    if kod != 0:
        raise RuntimeError(f"fragman alt süreci başarısız (çıkış {kod})")
    if not os.path.isfile(cikti):
        raise RuntimeError("fragman dosyası üretilmedi")
    return cikti


def ig_hikaye_uret(rapor, girdi, cikti, calisma, fragman=None, eski=None, ortam=None, notlar=None,
                   bilgi=None):
    """IG hikâyesi: önce fragman; üretilemezse (ya da IG_FRAGMAN=kapali) eski tam video
    varyantı. Fragman hatası `notlar`a (admin bildirimi) yazılır, akışı durdurmaz.
    `bilgi` dict verilirse bilgi["tur"] = "fragman" / "eski" yazılır (TikTok bunu kullanır)."""
    fragman = fragman or ig_fragman_uret
    eski = eski or ig_varyant_uret
    bilgi = {} if bilgi is None else bilgi
    bilgi["tur"] = "eski"
    if fragman_kapali_mi(ortam):
        log("[sosyal] IG_FRAGMAN=kapali — IG'ye tam video varyantı gidiyor")
    else:
        try:
            yol = fragman(rapor, cikti, calisma)
            log("[sosyal] IG hikâyesi: fragman")
            bilgi["tur"] = "fragman"
            return yol
        except Exception as e:                # noqa: BLE001
            m = f"IG fragmanı üretilemedi, tam video varyantı gidiyor: {type(e).__name__}: {gizle(e)[:200]}"
            log("[uyarı] " + m)
            if notlar is not None:
                notlar.append(m)
    return eski(girdi, cikti, calisma, kavram=gunun_kavrami(rapor.get("id")))


TIKTOK_KISA_SN = 20


def tiktok_kisa_kapali_mi(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return tr_kucuk((ortam.get("TIKTOK_KISA") or "").strip()) in ("kapali", "kapalı", "0", "false", "off")


def ilk_saniyeler(girdi, cikti, sure=TIKTOK_KISA_SN):
    """Fragman yoksa TikTok için tam videonun ilk `sure` saniyesi (yeniden kodlar, kare tam)."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", girdi, "-t", str(sure),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", cikti],
                   check=True, timeout=180)
    if not os.path.isfile(cikti):
        raise RuntimeError("TikTok kısa video üretilmedi")
    return cikti


# --------------------------------------------------------------------------- #
# Akışlar
# --------------------------------------------------------------------------- #

def kapali_mi(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return tr_kucuk((ortam.get("SOSYAL_YAYIN") or "").strip()) in ("kapali", "kapalı", "0", "false", "off")


def kuru_mu(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return (ortam.get("SOSYAL_KURU") or "").strip() == "1"


def taslak_mi(ortam=None):
    ortam = os.environ if ortam is None else ortam
    return (ortam.get("SOSYAL_TASLAK") or "").strip() == "1"


def _maddeler(sorunlar):
    return "\n".join(f"• {m}" for m in sorunlar)


def paylas(rapor, video, ortam=None, buffer=None, release=None, bildir=None, simdi=None,
           durum_yolu=DURUM_DOSYASI, ig_uret=None, erisim=url_erisilebilir, ig_cikti=None,
           kirp=ilk_saniyeler):
    """Sosyal zamanlama. -> {platform: post_id}. Asla fırlatmaz.
    ig_uret(girdi, cikti, calisma): vars. ig_hikaye_uret (fragman, olmazsa eski varyant).
    X'e tam video; TikTok'a ~20 sn fragman (IG ile aynı dosya), fragman yoksa tam videonun
    ilk 20 sn'si (kirp), o da olmazsa tam video."""
    ortam = os.environ if ortam is None else ortam
    kuru = kuru_mu(ortam)
    taslak = taslak_mi(ortam)
    bildir = bildir or (lambda m: telegram_bildir(m, ortam, kuru=kuru))
    if taslak:                                # test mesajları gerçeğiyle karışmasın
        _bildir = bildir
        bildir = lambda m: _bildir(m if m.startswith("TEST:") else "TEST: " + m)  # noqa: E731
    _telegram = bildir

    def bildir(m):                            # admin mesajı Actions günlüğünde de görünsün
        log("[sosyal] admin bildirimi:\n" + m)
        _telegram(m)

    sonuc, sorunlar = {}, []
    ig_bilgi = {}
    if ig_uret is None:
        def ig_uret(girdi, cikti, calisma):
            return ig_hikaye_uret(rapor, girdi, cikti, calisma, ortam=ortam, notlar=sorunlar, bilgi=ig_bilgi)
    try:
        if kapali_mi(ortam):
            log("[sosyal] SOSYAL_YAYIN=kapali — sosyal paylaşım atlandı.")
            return sonuc
        anahtar = (ortam.get("BUFFER_API_KEY") or "").strip()
        if not anahtar and not kuru:
            aktions_uyari("BUFFER_API_KEY tanımlı değil — sosyal paylaşım atlandı.")
            return sonuc
        if not (video and os.path.isfile(video)):
            log("[sosyal] video dosyası yok — sosyal paylaşım atlandı.")
            return sonuc
        gun = rapor["id"]
        buffer = buffer or Buffer(anahtar, kuru=kuru, taslak=taslak)
        release = release or Release(depo_adi(ortam), kuru=kuru)

        # Taslak testi yayınlamadığı için çift gönderi riski yok: kilit okunmaz
        # (bugünün gerçek gönderileri testi engellemesin) ve aşağıda yazılmaz.
        bekleyen = list(PLATFORMLAR) if taslak else [p for p in PLATFORMLAR
                                                     if p not in durumda_gonderilmis(gun, durum_yolu)]
        if bekleyen:
            # Kanal id'leri her çalışmada Buffer'dan; sorgu başarısızsa hiçbir yere gönderme.
            try:
                kanallar, kanal_sorunlari = buffer.kanallari_bul()
            except Exception as e:            # noqa: BLE001
                m = f"Buffer kanal listesi alınamadı, hiçbir platforma gönderilmedi: {gizle(e)[:300]}"
                aktions_uyari("[sosyal] " + m)
                bildir("⚠️ Sosyal medya: " + m)
                return sonuc
            sorunlar += kanal_sorunlari
            bekleyen = [p for p in bekleyen if p in kanallar]
        if bekleyen and not taslak:
            try:
                zaten = buffer.bugun_zamanlanmis(gun)
            except Exception as e:            # noqa: BLE001
                sorunlar.append(f"Buffer gönderi kontrolü yapılamadı, güvenli tarafta kalındı: {gizle(e)}")
                zaten = set(bekleyen)
            bekleyen = [p for p in bekleyen if p not in zaten]
        if not bekleyen:
            log(f"[sosyal] {gun} için gönderilecek platform kalmadı (zaten zamanlanmış ya da kanal sorunu).")
            if sorunlar:
                bildir("⚠️ Sosyal medya: hiçbir platforma gönderilmedi.\n" + _maddeler(sorunlar))
            return sonuc

        post = sabah_postu(rapor, kayit=kayit_yolu(durum_yolu), ortam=ortam)
        log(f"[sosyal] sabah postu: format {post['format']} (plan {post['plan']}, {post['tur']}) "
            f"konu: {post['konu']} · kalıp {post.get('kalip')} · 7 gün benzerlik {post.get('benzerlik')}")
        metinler = {"instagram": "", "x": x_metni(rapor, post), "tiktok": tiktok_metni(rapor, post)}
        # Videolarda (tam video + fragman) günün başlıkları var: başlıklar filtreye
        # takılırsa o videoyu taşıyan platform da gönderilmez.
        video_basliklari = "\n".join(basliklar(rapor, 3))
        denetlenen = {p: (metinler[p] + "\n" + video_basliklari).strip() for p in metinler}
        for p in list(bekleyen):
            supheli = supheli_kelimeler(denetlenen[p])
            if supheli:
                bekleyen.remove(p)
                sorunlar.append(f"{PLATFORM_AD[p]} gönderilmedi — şüpheli ifade: {', '.join(supheli)}")

        with tempfile.TemporaryDirectory(prefix="sosyal-") as calisma:
            ad, ig_ad = asset_adlari(gun, test=taslak)
            tt_ad = tiktok_asset_adi(gun, test=taslak)
            depo = release.depo
            urller = {"instagram": asset_url(depo, ig_ad), "x": asset_url(depo, ad), "tiktok": asset_url(depo, ad)}
            due, yerel = hedef_due(simdi, ortam)
            mevcut = release.hazirla()
            tt_video = ""
            ana = {"yuklendi": False}

            def yukle_ve_dogrula(yol, url):
                release.yukle([yol])
                if not kuru and not erisim(url):
                    raise RuntimeError(f"video URL'i erişilebilir değil: {url}")

            def ana_yukle():
                if not ana["yuklendi"]:
                    kopya = os.path.join(calisma, ad)
                    shutil.copyfile(video, kopya)
                    yukle_ve_dogrula(kopya, urller["x"])
                    ana["yuklendi"] = True

            def zamanla(p):
                try:
                    pid = buffer.gonderi_olustur(p, urller[p], metinler[p], due)
                    sonuc[p] = pid
                    if not (kuru or taslak):
                        durum_yaz(gun, p, pid, durum_yolu)
                except BufferReddi as e:
                    if p == "instagram":
                        sorunlar.append(f"Instagram hikâye GÖNDERİLEMEDİ: {e.mesaj[:300]} ({e.tur})")
                    else:
                        sorunlar.append(f"{PLATFORM_AD[p]} zamanlanamadı: {gizle(e)[:300]}")
                except Exception as e:        # noqa: BLE001
                    sorunlar.append(f"{PLATFORM_AD[p]} zamanlanamadı: {gizle(e)[:300]}")

            # 1) X: tam video (fragman beklemez).
            if "x" in bekleyen:
                try:
                    ana_yukle()
                    zamanla("x")
                except Exception as e:        # noqa: BLE001
                    sorunlar.append(f"X gönderilmedi: {gizle(e)[:300]}")

            # 2) Kısa video (IG hikâyesi + TikTok): fragman ayrı süreçte, zaman sınırlı.
            kisa_yol, ig_hata = None, ""
            if "instagram" in bekleyen or ("tiktok" in bekleyen and not tiktok_kisa_kapali_mi(ortam)):
                try:
                    kisa_yol = ig_uret(video, os.path.join(calisma, ig_ad), calisma)
                    if ig_cikti:
                        shutil.copyfile(kisa_yol, ig_cikti)
                    yukle_ve_dogrula(kisa_yol, urller["instagram"])
                except IgCokUzun as e:
                    kisa_yol, ig_hata = None, str(e)
                except Exception as e:        # noqa: BLE001
                    kisa_yol, ig_hata = None, gizle(e)[:200]

            # 3) TikTok: fragman > ilk 20 sn > tam video.
            if "tiktok" in bekleyen:
                try:
                    if tiktok_kisa_kapali_mi(ortam):
                        ana_yukle()
                        tt_video = "tam"
                    elif kisa_yol and ig_bilgi.get("tur", "fragman") == "fragman":
                        urller["tiktok"] = urller["instagram"]
                        tt_video = "fragman"
                    else:
                        try:
                            tt_yol = kirp(video, os.path.join(calisma, tt_ad))
                            urller["tiktok"] = asset_url(depo, tt_ad)
                            yukle_ve_dogrula(tt_yol, urller["tiktok"])
                            tt_video = f"ilk{TIKTOK_KISA_SN}sn"
                        except Exception as e:  # noqa: BLE001
                            sorunlar.append(f"TikTok kısa video yapılamadı, tam video gidiyor: {gizle(e)[:150]}")
                            urller["tiktok"] = urller["x"]
                            ana_yukle()
                            tt_video = "tam"
                    zamanla("tiktok")
                except Exception as e:        # noqa: BLE001
                    sorunlar.append(f"TikTok gönderilmedi: {gizle(e)[:300]}")

            # 4) IG hikâyesi.
            if "instagram" in bekleyen:
                if kisa_yol:
                    zamanla("instagram")
                else:
                    sorunlar.append(f"Instagram hikâye GÖNDERİLEMEDİ: {ig_hata or 'video üretilemedi'}")

            try:
                silinen = release.temizle(mevcut, gun)
                if silinen:
                    log(f"[sosyal] eski assetler silindi: {', '.join(silinen)}")
            except Exception as e:            # noqa: BLE001
                log(f"[uyarı] eski assetler temizlenemedi: {gizle(e)[:200]}")

        if sonuc and not (kuru or taslak):
            try:
                eski = next((r for r in kayit_oku(kayit_yolu(durum_yolu)) if r.get("tarih") == gun), {})
                kayit_yaz({"tarih": gun, "gun": _TR_GUNLER[date.fromisoformat(gun).weekday()],
                           "format": post["format"], "tur": post["tur"], "konu": post["konu"],
                           "x_id": sonuc.get("x") or eski.get("x_id", ""),
                           "tiktok_id": sonuc.get("tiktok") or eski.get("tiktok_id", ""),
                           "instagram_id": sonuc.get("instagram") or eski.get("instagram_id", ""),
                           "tiktok_video": tt_video or eski.get("tiktok_video", ""),
                           "kelime": kelime_sayisi(metinler["x"]),
                           "kalip": post.get("kalip", ""), "metin": post["govde"]}, kayit_yolu(durum_yolu))
            except Exception as e:            # noqa: BLE001
                log(f"[uyarı] sabah postu kaydı yazılamadı: {gizle(e)[:200]}")
        sirali = {p: sonuc[p] for p in PLATFORMLAR if p in sonuc}   # mesajlarda sabit sıra
        sonuc.clear()
        sonuc.update(sirali)
        if sonuc and taslak:
            satirlar = [f"TEST: Buffer'da {len(sonuc)} taslak oluşturuldu "
                        f"({', '.join(PLATFORM_AD[p] for p in sonuc)}). Kontrol edip silebilirsin."]
            satirlar += [f"{PLATFORM_AD[p]}: {pid}" for p, pid in sonuc.items()]
            if sorunlar:
                satirlar += ["", "⚠️ Sorunlar:", _maddeler(sorunlar)]
            bildir("\n".join(satirlar))
        elif sonuc:
            satirlar = ["⚠️ " + m for m in sorunlar if m.startswith("Instagram hikâye GÖNDERİLEMEDİ")]
            satirlar += [f"Sosyal medya: {yerel:%H:%M}'de yayınlanacak "
                        f"({', '.join(PLATFORM_AD[p] for p in sonuc)}). İptal için Buffer'dan sil."]
            satirlar += [f"Sabah postu format {post['format']} ({post['tur']}), TikTok videosu: {tt_video or '-'}"]
            satirlar += [f"{PLATFORM_AD[p]}: {pid}" for p, pid in sonuc.items()]
            if sorunlar:
                satirlar += ["", "⚠️ Sorunlar:", _maddeler(sorunlar)]
            bildir("\n".join(satirlar))
        elif sorunlar:
            bildir("⚠️ Sosyal medya: hiçbir platforma gönderilmedi.\n" + _maddeler(sorunlar))
    except Exception as e:                    # noqa: BLE001
        m = f"Sosyal medya adımı başarısız: {type(e).__name__}: {gizle(e)[:400]}"
        log("[uyarı] " + m)
        aktions_uyari("[sosyal] " + m)
        bildir("⚠️ " + m + ("\n" + _maddeler(sorunlar) if sorunlar else ""))
    finally:
        for m in sorunlar:                    # Actions özetinde sarı uyarı olarak görünür
            aktions_uyari("[sosyal] " + m)
        if sonuc:
            log("[sosyal] zamanlandı: " + ", ".join(f"{PLATFORM_AD[p]}={pid}" for p, pid in sonuc.items()))
    return sonuc


def manychat(rapor, ortam=None, http=None, bildir=None):
    """Önce günlük sayaç raporu + sıfırlama, sonra bugun_ozet güncellemesi.
    -> metin ya da None. Asla fırlatmaz.

    Günde bir kez çalışır: iş akışı bu adımı yalnız rapor O çalışmada gönderildiyse
    (VIDEO_RAPOR dosyası varsa) koşar; geç nöbetçiler atlar. Taslak testinde
    (SOSYAL_TASLAK=1) sayaç okunmaz/sıfırlanmaz."""
    ortam = os.environ if ortam is None else ortam
    kuru = kuru_mu(ortam)
    bildir = bildir or (lambda m: telegram_bildir(m, ortam, kuru=kuru))
    anahtar = (ortam.get("MANYCHAT_API_KEY") or "").strip()
    if not anahtar and not kuru:
        aktions_uyari("MANYCHAT_API_KEY tanımlı değil — ManyChat güncellemesi atlandı.")
        return None
    if taslak_mi(ortam):
        log("[manychat] taslak testi — günlük sayaç raporu/sıfırlama atlandı.")
    else:
        gunluk_sayac(anahtar, http=http, bildir=bildir, kuru=kuru)
    try:
        metin = manychat_guncelle(rapor, anahtar, http=http, kuru=kuru)
        log("[manychat] bugun_ozet güncellendi.")
        return metin
    except Exception as e:                    # noqa: BLE001
        m = f"ManyChat bugun_ozet güncellenemedi: {gizle(e)[:300]}"
        log("[uyarı] " + m)
        bildir("⚠️ " + m)
        return None


def ornek_metinler(rapor, baslangic=None, gun_sayisi=7, raporlar=None, ortam=None):
    """Kuru deneme: ardışık günlerin X/TikTok metni (son-7-gün kuralları bellekte, Buffer'a gitmez).
    `raporlar` {tarih: rapor} verilirse o günün gerçek rapor verisi kullanılır."""
    bas = date.fromisoformat(baslangic or rapor["id"])
    gecmis, satirlar = [], []
    for i in range(gun_sayisi):
        g = (bas + timedelta(days=i)).isoformat()
        r = dict((raporlar or {}).get(g) or rapor, id=g)
        alt = (bas + timedelta(days=i - BENZERLIK_GUN)).isoformat()
        post = sabah_postu(r, gecmis=[k for k in gecmis if k["tarih"] >= alt], ortam=ortam)
        x = x_metni(r, post)
        satirlar += [f"===== {g} {_TR_GUNLER[date.fromisoformat(g).weekday()]} · format {post['format']} "
                     f"(plan {post['plan']}, {post['tur']}) · kalıp {post['kalip']} · 7 gün benzerlik "
                     f"{post['benzerlik']} · {kelime_sayisi(x)} kelime · {len(x)} karakter =====",
                     "--- X ---", x, "--- X ilk yanıt (link) ---", x_yanit_metni(g),
                     "--- TikTok ---", tiktok_metni(r, post), ""]
        gecmis.append({"tarih": g, "tur": post["tur"], "konu": post["konu"], "kalip": post["kalip"],
                       "metin": post["govde"]})
    return satirlar


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sosyal medya zamanlama + ManyChat")
    alt = ap.add_subparsers(dest="komut", required=True)
    m = alt.add_parser("manychat")
    m.add_argument("--rapor", required=True)
    p = alt.add_parser("paylas")
    p.add_argument("--rapor", required=True)
    p.add_argument("--video", required=True)
    p.add_argument("--ig-cikti", default=None, help="IG varyantının bir kopyasını buraya yaz (deneme)")
    o = alt.add_parser("ornek", help="KURU: N günlük sabah postu metni (Buffer'a GÖNDERMEZ)")
    o.add_argument("--rapor", required=True)
    o.add_argument("--baslangic", default=None, help="YYYY-MM-DD (vars. rapor günü)")
    o.add_argument("--gun", type=int, default=7)
    o.add_argument("--hava", action="store_true", help="format C (kripto hava durumu) açık say")
    a = ap.parse_args(argv)
    if a.komut == "ornek":
        with open(a.rapor, encoding="utf-8") as f:
            rapor = json.load(f)
        ortam = dict(os.environ, SABAH_HAVA="acik") if a.hava else None
        print("\n".join(ornek_metinler(rapor, a.baslangic, a.gun, ortam=ortam)))
        return 0
    try:
        with open(a.rapor, encoding="utf-8") as f:
            rapor = json.load(f)
        if a.komut == "manychat":
            manychat(rapor)
        else:
            paylas(rapor, a.video, ig_cikti=a.ig_cikti)
    except Exception as e:                    # noqa: BLE001
        log(f"[uyarı] sosyal adımı atlandı: {type(e).__name__}: {gizle(e)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
