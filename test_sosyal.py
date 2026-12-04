# -*- coding: utf-8 -*-
"""sosyal.py birim testleri (ağ, secret, gh veya ffmpeg GEREKTİRMEZ)."""
import json
import os
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from types import SimpleNamespace

import sosyal as s

RAPOR = {
    "id": "2026-10-08",
    "brief": {"criticalEvents": [{"timeTr": "15:30", "title": "PCE enflasyon verisi"}]},
    "sections": {"agenda": [
        {"title": "CFTC kripto piyasası için kural teklifine gitti"},
        {"title": "ISM hizmet PMI beklentinin altında kaldı"},
        {"title": "BTC ETF'leri 3. haftada girişte, ETH'de çıkış"},
        {"title": "Dördüncü başlık burada"},
    ]},
}


IG_ID, X_ID, TT_ID = "6ac732776a5c39ccb64cfdb6", "6ac5fcb16a5c39ccb63d823e", "6ac5fc7f6a5c39ccb63d7f09"
TEST_KANALLARI = {"instagram": IG_ID, "x": X_ID, "tiktok": TT_ID}
KANAL_LISTESI = [
    {"id": IG_ID, "service": "instagram", "name": "dogukanlive", "isDisconnected": False, "isLocked": False},
    {"id": X_ID, "service": "twitter", "name": "DogukanDogan", "isDisconnected": False, "isLocked": False},
    {"id": TT_ID, "service": "tiktok", "name": "gercekdogukandogan", "isDisconnected": False, "isLocked": False},
]


class SahteYanit:
    def __init__(self, veri, kod=200):
        self.veri, self.status_code = veri, kod

    def json(self):
        return self.veri


class SahteHttp:
    def __init__(self, *yanitlar):
        self.yanitlar = list(yanitlar)
        self.cagrilar = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.cagrilar.append({"url": url, "json": json, "headers": headers})
        return SahteYanit(self.yanitlar.pop(0) if self.yanitlar else {})


class SahteBuffer:
    def __init__(self, zaten=(), hata=None, kanal_sorunlari=(), kanal_hatasi=None, kopuk=()):
        self.zaten, self.hata = set(zaten), hata
        self.kanal_sorunlari, self.kanal_hatasi, self.kopuk = list(kanal_sorunlari), kanal_hatasi, set(kopuk)
        self.olusturulan = []

    def kanallari_bul(self):
        if self.kanal_hatasi:
            raise self.kanal_hatasi
        return {p: i for p, i in TEST_KANALLARI.items() if p not in self.kopuk}, self.kanal_sorunlari

    def bugun_zamanlanmis(self, gun):
        if self.hata:
            raise self.hata
        return self.zaten

    def gonderi_olustur(self, platform, url, metin, due):
        self.olusturulan.append((platform, url, metin, due))
        return f"id-{platform}"


class SahteRelease:
    depo = "xDoko00/crypto-daily-report"

    def __init__(self, mevcut=()):
        self.mevcut = list(mevcut)
        self.yuklenen = []
        self.silinen = []

    def hazirla(self):
        return self.mevcut

    def yukle(self, yollar):
        self.yuklenen.extend(os.path.basename(y) for y in yollar)

    def temizle(self, adlar, bugun):
        self.silinen = s.silinecek_assetler(adlar, bugun)
        return self.silinen


def sahte_ig(girdi, cikti, calisma):
    with open(cikti, "wb") as f:
        f.write(b"ig")
    return cikti


RAPOR_A = dict(RAPOR, id="2026-12-05", market={
    "coins": {"BTC": {"priceUsd": 51835, "change24h": -2.1}},
    "btcDominance": 55.2279, "totalMarketCapUsd": 1.887e12, "volume24hUsd": 2.289e11,
    "fearGreed": {"value": 6, "label": "Aşırı Korku", "previousValue": 13, "weekAgoValue": 12}})


class SabahPostuTestleri(unittest.TestCase):
    def test_gun_formatlari(self):
        # 5-11 Ara 2026: Cmt A, Paz B, Pzt A, Sal B, Çar A, Per B, Cuma A
        self.assertEqual([s.gun_formati(f"2026-12-{g:02d}") for g in range(5, 12)],
                         ["A", "B", "A", "B", "A", "B", "A"])

    def test_format_a_api_sayisi_ve_kurallar(self):
        p = s.sabah_postu(RAPOR_A, gecmis=[])
        self.assertEqual((p["format"], p["plan"], p["tur"]), ("A", "A", "A-korku"))
        t = s.x_metni(RAPOR_A, p)
        self.assertIn("6", t.split("\n")[0])                 # açılış kalıbı döner, sayı hep ilk satırda
        self.assertIn("100 üzerinden 6", t)
        self.assertLessEqual(s.kelime_sayisi(t), 80)
        self.assertLessEqual(len(t), 280)
        self.assertNotRegex(t, "[\u2013\u2014]")
        self.assertEqual(s.supheli_kelimeler(t), [])
        self.assertNotRegex(s.tr_kucuk(t), r"hedef|tahmin|destek|direnç|\$")

    def test_format_a_son_3_gunde_ayni_sayi_turu_tekrarlanmaz(self):
        p = s.sabah_postu(RAPOR_A, gecmis=[{"tarih": "2026-12-04", "tur": "A-korku", "konu": "korku: 13"}])
        self.assertNotEqual(p["tur"], "A-korku")
        self.assertEqual(p["format"], "A")

    def test_buyuk_hareket_once(self):
        r = json.loads(json.dumps(RAPOR_A))
        r["market"]["coins"]["BTC"]["change24h"] = -11.7
        r["market"]["fearGreed"]["value"] = 45
        p = s.sabah_postu(r, gecmis=[])
        self.assertEqual(p["tur"], "A-degisim")
        self.assertIn("%11,7 düştü", p["govde"])

    def test_a_gunu_veri_yoksa_b_aracina_duser(self):
        p = s.sabah_postu(dict(RAPOR, id="2026-12-05"), gecmis=[])
        self.assertEqual((p["plan"], p["format"], p["tur"]), ("A", "B", "B-arac"))

    def test_b_araci_yalniz_onayli_liste(self):
        izinli = {"Claude", "Higgsfield", "ElevenLabs", "Remotion", "Gemini"}
        self.assertEqual({a["ad"] for a in s.AI_ARACLARI}, izinli)
        gorulen = []
        for g in ("2026-12-06", "2026-12-08", "2026-12-10", "2026-12-13", "2026-12-15", "2026-12-17"):
            p = s.sabah_postu(dict(RAPOR, id=g), gecmis=[])
            self.assertEqual(p["format"], "B")
            gorulen.append(p["konu"])
            t = s.x_metni(dict(RAPOR, id=g), p)
            self.assertLessEqual(len(t), 280)
            self.assertLessEqual(s.kelime_sayisi(t), 80)
            self.assertNotRegex(t, "[\u2013\u2014]")
            self.assertEqual(s.supheli_kelimeler(t), [])
        self.assertEqual(len(set(gorulen[:5])), 5)            # ilk 5 B günü 5 farklı araç

    def test_b_ayni_arac_son_3_gunde_tekrarlanmaz(self):
        p1 = s.sabah_postu(dict(RAPOR, id="2026-12-08"), gecmis=[])
        p2 = s.sabah_postu(dict(RAPOR, id="2026-12-08"),
                           gecmis=[{"tarih": "2026-12-06", "tur": "B-arac", "konu": p1["konu"]}])
        self.assertNotEqual(p1["konu"], p2["konu"])

    def test_pazar_haber_1_anlam(self):
        r = dict(RAPOR, id="2026-12-06", sabahPostu={
            "title": "OpenAI yapay zeka ajanları için ödeme sistemi açtı \u2014 kripto da var",
            "meaning": "Yapay zeka senin yerine küçük ödemeler yapabilecek",
            "question": "Sen yapay zekaya cüzdanını emanet eder miydin?",
            "source": {"url": "https://example.com/a", "title": "x"}})
        p = s.sabah_postu(r, gecmis=[])
        self.assertEqual(p["tur"], "B-haber")
        t = s.x_metni(r, p)
        self.assertNotIn("\u2014", t)
        self.assertTrue(any(k.split("{")[0] in t for k in s.ANLAM_KOPRULERI))
        # aynı haber son 3 günde varsa araç gelir
        p2 = s.sabah_postu(r, gecmis=[{"tarih": "2026-12-05", "tur": "B-haber", "konu": p["konu"]}])
        self.assertEqual(p2["tur"], "B-arac")

    def test_kayit_csv_ve_son_konular(self):
        d = tempfile.mkdtemp()
        yol = os.path.join(d, "sabah-postlari.csv")
        for g, k in (("2026-12-01", "eski"), ("2026-12-03", "a"), ("2026-12-04", "b")):
            s.kayit_yaz({"tarih": g, "format": "A", "tur": "A-korku", "konu": k}, yol)
        s.kayit_yaz({"tarih": "2026-12-04", "format": "B", "tur": "B-arac", "konu": "c"}, yol)   # aynı gün üzerine yazar
        self.assertEqual(s.son_konular("2026-12-05", 3, yol), ["a", "c"])
        self.assertEqual(len(s.kayit_oku(yol)), 3)

    def test_ornek_7_gun(self):
        satirlar = s.ornek_metinler(RAPOR_A, "2026-12-05", 7)
        basliklar = [x for x in satirlar if x.startswith("=====")]
        self.assertEqual(len(basliklar), 7)
        self.assertIn("format A", basliklar[0])
        self.assertIn("format B", basliklar[1])


class CesitlilikTestleri(unittest.TestCase):
    """X copypasta/spam filtresi: her gün farklı açılış, cümle yapısı ve düşük benzerlik."""

    def _yedi_gun(self, rapor=None):
        satirlar = s.ornek_metinler(rapor or RAPOR_A, "2026-12-05", 14)
        return satirlar

    def test_benzerlik_rakamlari_maskeler(self):
        self.assertEqual(s.benzerlik("Günaydın. Bugünün sayısı: 6.", "Günaydın. Bugünün sayısı: 13."), 1.0)
        self.assertLess(s.benzerlik("Bugünün sayısı 6", "Hiç Claude kullandın mı?"), 0.2)

    def test_14_gun_acilis_ve_benzerlik(self):
        gecmis = []
        for i in range(14):
            g = f"2026-12-{5 + i:02d}"
            alt = f"2026-12-{max(5 + i - 7, 1):02d}"
            p = s.sabah_postu(dict(RAPOR_A, id=g), gecmis=[k for k in gecmis if k["tarih"] >= alt])
            t = s.x_metni(dict(RAPOR_A, id=g), p)
            self.assertLessEqual(len(t), 280)
            self.assertLessEqual(s.kelime_sayisi(t), 80)
            self.assertNotRegex(t, "[\u2013\u2014]")
            self.assertNotRegex(t, r"https?://|dogukanlive")
            self.assertEqual(s.supheli_kelimeler(t), [])
            onceki7 = [k["metin"] for k in gecmis if k["tarih"] >= alt]
            self.assertLess(s.en_yuksek_benzerlik(p["govde"], onceki7), s.BENZERLIK_ESIK, (g, p["govde"]))
            ilk = t.split("\n")[0]
            self.assertNotIn(ilk, [k["metin"].split("\n")[0] for k in gecmis[-7:]])
            gecmis.append({"tarih": g, "tur": p["tur"], "konu": p["konu"], "kalip": p["kalip"], "metin": p["govde"]})
        # 7 günlük pencerede açılış kalıbı tekrar etmez
        for i in range(7, 14):
            pencere = [k["kalip"].split("/")[0] for k in gecmis[i - 6:i + 1]]
            self.assertEqual(len(pencere), len(set(pencere)), pencere)

    def test_dunun_metni_tekrar_gelmez(self):
        p1 = s.sabah_postu(dict(RAPOR_A, id="2026-12-07"), gecmis=[])
        p2 = s.sabah_postu(dict(RAPOR_A, id="2026-12-07"),
                           gecmis=[{"tarih": "2026-12-05", "tur": "A-hacim", "konu": "x",
                                    "kalip": p1["kalip"], "metin": p1["govde"]}])
        self.assertNotEqual(p1["kalip"].split("/")[0], p2["kalip"].split("/")[0])
        self.assertLess(s.benzerlik(p1["govde"], p2["govde"]), s.BENZERLIK_ESIK)

    def test_gunun_kancasi_once(self):
        r = dict(RAPOR, id="2026-12-06", sabahPostu={
            "title": "Bir banka yapay zeka ajanlarına kripto cüzdanı açtı",
            "meaning": "Yapay zeka senin yerine küçük ödemeler yapabilecek",
            "question": "Sen buna izin verir miydin?",
            "hook": "Artık bazı ödemeleri insan değil yazılım yapıyor",
            "source": {"url": "https://example.com/a", "title": "x"}})
        p = s.sabah_postu(r, gecmis=[])
        self.assertTrue(p["govde"].startswith("Artık bazı ödemeleri insan değil yazılım yapıyor."))
        self.assertTrue(p["kalip"].startswith("kanca/"))
        self.assertIn("Bir banka yapay zeka ajanlarına kripto cüzdanı açtı.", p["govde"])
        r2 = dict(r, sabahPostu=dict(r["sabahPostu"], hook="Günaydın, bugün şunu konuşalım"))
        self.assertFalse(s.sabah_postu(r2, gecmis=[])["kalip"].startswith("kanca"))

    def test_kaliplarda_tire_ve_yasakli_soz_yok(self):
        hepsi = [k for g in s.ACILIS_KALIPLARI.values() for _, k in g] + s.ANLAM_KOPRULERI + s.UYARI_SOYLEYISLERI
        hepsi += [k for _, k in s.ACILIS_KALIPLARI.get("C", [])] + s.HAVA_UYARILARI + s.HAVA_SORULARI
        for k in hepsi:
            self.assertNotRegex(k, "[\u2012-\u2015]")
            k = s.tr_kucuk(k).replace("tahmin yok", "").replace("tahmin değil", "")   # yalnız olumsuz
            self.assertNotRegex(k, r"hedef|tahmin|al sat|kazan|garanti")
        for g in s.ACILIS_KALIPLARI.values():
            self.assertEqual(len(g), 8)

    def test_x_ilk_yanit_link_ve_doner(self):
        yanitlar = {s.x_yanit_metni(f"2026-12-{g:02d}") for g in range(5, 10)}
        self.assertEqual(len(yanitlar), 5)
        for y in yanitlar:
            self.assertIn("https://dogukanlive.com/bugun/", y)
        self.assertEqual(s.x_yanit_metni("2026-12-05T05:30:00.000Z"), s.x_yanit_metni("2026-12-05"))
        self.assertEqual(s.x_yanit_metni("bozuk"), s.X_YANIT)


class HavaDurumuTestleri(unittest.TestCase):
    """Format C: kripto hava durumu. Varsayılan kapalı; açıkken Çar + Cmt."""
    ACIK = {"SABAH_HAVA": "acik"}

    def test_varsayilan_kapali(self):
        self.assertEqual(s.hava_gunleri({}), set())
        p = s.sabah_postu(dict(RAPOR_A, id="2026-12-09"), gecmis=[], ortam={})
        self.assertEqual(p["plan"], "A")

    def test_acik_gunler_ve_ayar(self):
        self.assertEqual(s.hava_gunleri(self.ACIK), {2, 5})
        self.assertEqual(s.hava_gunleri({"SABAH_HAVA": "acik", "SABAH_HAVA_GUNLERI": "4"}), {4})
        self.assertEqual(s.hava_gunleri({"SABAH_HAVA": "acik", "SABAH_HAVA_GUNLERI": "x"}), {2, 5})

    def test_hava_metni_kurallar(self):
        taban = json.loads(json.dumps(RAPOR_A))
        taban["market"]["coins"] = {"BTC": {"change24h": -11.7}, "ETH": {"change24h": -4.2},
                                    "SOL": {"change24h": -4.2}, "BNB": {"change24h": -9}, "XRP": {"change24h": -8.4}}
        for g in ("2026-12-05", "2026-12-09", "2026-12-12", "2026-12-16"):
            r = dict(taban, id=g)
            p = s.sabah_postu(r, gecmis=[], ortam=self.ACIK)
            self.assertEqual((p["plan"], p["format"], p["tur"]), ("C", "C", "C-hava"))
            t = s.x_metni(r, p)
            self.assertLessEqual(len(t), 280)
            self.assertLessEqual(s.kelime_sayisi(t), 80)
            self.assertNotRegex(t, "[\u2012-\u2015]")
            self.assertEqual(s.supheli_kelimeler(t), [])
            self.assertIn("yatırım tavsiyesi", s.tr_kucuk(t))
            self.assertNotRegex(s.tr_kucuk(t), r"https?://|\bal\b|\bsat\b|hedef|bekleniyor|olacak")
            self.assertIn("fırtına uyarısı", t)                  # BTC -11,7
            self.assertIn("%11,7 düşüş", t)

    def test_hava_esikleri(self):
        self.assertEqual(s._hava_durumu(-11.7), "fırtına uyarısı")
        self.assertEqual(s._hava_durumu(-4), "sağanak yağış")
        self.assertEqual(s._hava_durumu(0.2), "parçalı bulutlar")
        self.assertEqual(s._hava_durumu(8), "kavurucu sıcak")
        self.assertEqual(s._hareket(0.3), "neredeyse yatay")

    def test_altcoin_sis(self):
        r = json.loads(json.dumps(RAPOR_A))
        r["market"]["coins"] = {"BTC": {"change24h": -2}, "ETH": {"change24h": 0.2},
                                "SOL": {"change24h": 3}, "XRP": {"change24h": -3}}
        h = s.format_c(r)
        self.assertIn("sis var", " ".join(h["bilgiler"]))

    def test_veri_yoksa_a_ya_duser(self):
        r = json.loads(json.dumps(RAPOR_A))
        r["market"]["coins"] = {}
        p = s.sabah_postu(dict(r, id="2026-12-09"), gecmis=[], ortam=self.ACIK)
        self.assertEqual((p["plan"], p["format"]), ("C", "A"))


class SaatTestleri(unittest.TestCase):
    def test_sabit_saat_0830(self):
        simdi = datetime(2026, 12, 5, 5, 10, tzinfo=timezone.utc)          # 08:10 TSİ
        iso, yerel = s.hedef_due(simdi, {"SOSYAL_SAAT_TR": "08:30"})
        self.assertEqual(iso, "2026-12-05T05:30:00.000Z")
        self.assertEqual(yerel.strftime("%H:%M"), "08:30")

    def test_saat_gecmisse_pay_eklenir(self):
        simdi = datetime(2026, 12, 5, 5, 25, tzinfo=timezone.utc)          # 08:25 TSİ
        iso, _ = s.hedef_due(simdi, {"SOSYAL_SAAT_TR": "08:30"})
        self.assertEqual(iso, "2026-12-05T05:35:00.000Z")

    def test_saat_bossa_eski_gecikme(self):
        simdi = datetime(2026, 12, 5, 5, 0, tzinfo=timezone.utc)
        self.assertEqual(s.hedef_due(simdi, {})[0], "2026-12-05T05:30:00.000Z")

    def test_workflow_saati(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".github", "workflows",
                               "daily-report.yml"), encoding="utf-8") as f:
            yml = f.read()
        self.assertIn('SOSYAL_SAAT_TR:          "08:30"', yml)
        self.assertIn("state/sabah-postlari.csv", yml)


class MetinTestleri(unittest.TestCase):
    def test_basliklar_uc_tane_ve_tekrarsiz(self):
        r = json.loads(json.dumps(RAPOR))
        r["sections"]["agenda"].insert(1, {"title": "CFTC kripto piyasası için kural teklifine gitti."})
        self.assertEqual(len(s.basliklar(r)), 3)
        self.assertEqual(s.basliklar(r)[1], "ISM hizmet PMI beklentinin altında kaldı")

    def test_basliklar_eksikse_kritik_olay(self):
        r = {"id": "2026-10-08", "brief": RAPOR["brief"], "sections": {"agenda": RAPOR["sections"]["agenda"][:1]}}
        self.assertIn("PCE enflasyon verisi", s.basliklar(r))

    def test_x_metni(self):
        t = s.x_metni(RAPOR)                                  # 8 Eki 2026 Perşembe -> B (araç)
        self.assertTrue(any(a["ad"] in t.split("\n")[0] for a in s.AI_ARACLARI))
        self.assertTrue(t.endswith(tuple(s.UYARI_SOYLEYISLERI)))
        self.assertLessEqual(len(t), 280)
        self.assertLessEqual(s.kelime_sayisi(t), 80)
        self.assertIn("?", t)

    def test_x_ana_metinde_url_yok(self):
        for r in (RAPOR, RAPOR_A):
            t = s.x_metni(r)
            self.assertNotIn("dogukanlive", t)
            self.assertNotRegex(t, r"https?://|www\.|\.com|utm_")
        self.assertEqual(s.X_YANIT, "Detaylı rapor ve grafikler: https://dogukanlive.com/bugun/")

    def test_tiktok_metni(self):
        t = s.tiktok_metni(RAPOR)
        self.assertLessEqual(len(t), 2200)
        etiketler = [k for k in t.split() if k.startswith("#")]
        self.assertEqual(etiketler, ["#günaydın", "#yapayzeka", "#teknoloji"])
        ta = s.tiktok_metni(RAPOR_A)
        self.assertEqual([k for k in ta.split() if k.startswith("#")], ["#günaydın", "#gündem", "#ekonomi", "#haber"])
        for e in etiketler:
            self.assertNotRegex(s.tr_kucuk(e), r"kripto|crypto|bitcoin|btc|coin")
        self.assertIn("yatırım tavsiyesi", s.tr_kucuk(t))

    def test_tiktok_etiket_filtresi(self):
        girdi = ["#günaydın", "#Kripto", "#KRİPTOPARA", "#bitcoin", "#BTC", "#altcoin", "#Crypto", "#haber"]
        self.assertEqual(s.guvenli_etiketler(girdi), ["#günaydın", "#haber"])
        with mock.patch.object(s, "TIKTOK_ETIKETLER", ["#gündem", "#kriptohaber", "#günaydınkripto"]):
            t = s.tiktok_metni(RAPOR_A)
        self.assertEqual([k for k in t.split() if k.startswith("#")], ["#gündem"])

    def test_manychat_metni(self):
        t = s.manychat_metni(RAPOR)
        self.assertEqual(t.split("\n")[0], "📅 8 Ekim")
        self.assertEqual(t.count("\n• "), 3)
        self.assertLess(len(t), 600)

    def test_filtre_yakalar(self):
        self.assertEqual(s.supheli_kelimeler("Şimdi AL, kesin yükselir"), ["al", "kesin"])
        self.assertIn("garanti", s.supheli_kelimeler("Garanti getiri"))
        self.assertIn("hedef fiyat", s.supheli_kelimeler("BTC için hedef fiyat 100 bin"))
        self.assertIn("satın al", s.supheli_kelimeler("Hemen satın al"))

    def test_filtre_haber_dilini_gecirir(self):
        for t in ("Strategy 1.000 BTC satın aldı", "ETF alımları sürdü", "satış baskısı arttı",
                  "kâr realizasyonu geldi", "SEC kararını aldı", "Kesinleşti: ETF onayı"):
            self.assertEqual(s.supheli_kelimeler(t), [], t)
        self.assertEqual(s.supheli_kelimeler(s.x_metni(RAPOR)), [])


class ZamanlamaTestleri(unittest.TestCase):
    def test_due_at(self):
        simdi = datetime(2026, 10, 8, 5, 0, 42, tzinfo=timezone.utc)   # 08:00:42 TSİ
        iso, yerel = s.due_at(simdi, 30)
        self.assertEqual(iso, "2026-10-08T05:30:00.000Z")
        self.assertEqual(yerel.strftime("%H:%M"), "08:30")

    def test_gecikme_ortamdan(self):
        self.assertEqual(s.gecikme_dk({}), 30)
        self.assertEqual(s.gecikme_dk({"SOSYAL_GECIKME_DK": "45"}), 45)
        self.assertEqual(s.gecikme_dk({"SOSYAL_GECIKME_DK": "abc"}), 30)

    def test_gun_araligi_tsi(self):
        self.assertEqual(s.gun_araligi("2026-10-08"), ("2026-10-07T21:00:00.000Z", "2026-10-08T21:00:00.000Z"))


class IstekGovdesiTestleri(unittest.TestCase):
    def test_instagram_hikaye_girdisi(self):
        g = s.Buffer("k", kanallar=TEST_KANALLARI).gonderi_girdisi("instagram", "https://u/ig.mp4", "", "2026-10-08T05:30:00.000Z")
        self.assertEqual(g["channelId"], IG_ID)
        self.assertEqual(g["metadata"], {"instagram": {"type": "story", "shouldShareToFeed": False}})
        self.assertEqual(g["assets"], [{"video": {"url": "https://u/ig.mp4"}}])
        self.assertEqual((g["mode"], g["schedulingType"]), ("customScheduled", "automatic"))
        self.assertNotIn("text", g)

    def test_x_tiktok_girdisi(self):
        for p, kanal in (("x", "6ac5fcb16a5c39ccb63d823e"), ("tiktok", "6ac5fc7f6a5c39ccb63d7f09")):
            g = s.Buffer("k", kanallar=TEST_KANALLARI).gonderi_girdisi(p, "https://u/v.mp4", "metin", "D")
            self.assertEqual((g["channelId"], g["text"], g["dueAt"]), (kanal, "metin", "D"))
        self.assertNotIn("metadata", s.Buffer("k", kanallar=TEST_KANALLARI).gonderi_girdisi("tiktok", "u", "m", "D"))

    def test_x_thread_girdisi(self):
        g = s.Buffer("k", kanallar=TEST_KANALLARI).gonderi_girdisi("x", "https://u/v.mp4", "ana metin", "D")
        thread = g["metadata"]["twitter"]["thread"]
        self.assertEqual(thread, [
            {"text": "ana metin", "assets": [{"video": {"url": "https://u/v.mp4"}}]},
            {"text": "Detaylı rapor ve grafikler: https://dogukanlive.com/bugun/", "assets": []}])
        self.assertEqual(g["text"], thread[0]["text"])          # üst text = ilk parça (Buffer kuralı)
        self.assertEqual(list(g["metadata"]), ["twitter"])

    def test_buffer_istek_ve_yanit(self):
        http = SahteHttp({"data": {"createPost": {"post": {"id": "p1"}}}})
        pid = s.Buffer("GIZLI", http=http, kanallar=TEST_KANALLARI).gonderi_olustur("x", "https://u/v.mp4", "m", "D")
        self.assertEqual(pid, "p1")
        c = http.cagrilar[0]
        self.assertEqual(c["url"], "https://api.buffer.com")
        self.assertEqual(c["headers"]["Authorization"], "Bearer GIZLI")
        self.assertIn("createPost", c["json"]["query"])
        self.assertEqual(c["json"]["variables"]["input"]["channelId"], "6ac5fcb16a5c39ccb63d823e")

    def test_buffer_mutation_hatasi(self):
        http = SahteHttp({"data": {"createPost": {"message": "Invalid"}}})
        with self.assertRaises(RuntimeError):
            s.Buffer("k", http=http, kanallar=TEST_KANALLARI).gonderi_olustur("x", "u", "m", "D")

    def test_buffer_bugun_yalniz_api(self):
        http = SahteHttp({"data": {"posts": {"edges": [
            {"node": {"channelId": "6ac5fcb16a5c39ccb63d823e", "via": "api", "status": "scheduled"}},
            {"node": {"channelId": "6ac5fc7f6a5c39ccb63d7f09", "via": "network", "status": "sent"}},
            {"node": {"channelId": "eski-kanal", "via": "api", "status": "sent"}}]}}})
        self.assertEqual(s.Buffer("k", http=http, kanallar=TEST_KANALLARI).bugun_zamanlanmis("2026-10-08"), {"x"})
        http = SahteHttp({"data": {"posts": {"edges": [   # API gönderileri yanıtta via=buffer geliyor
            {"node": {"channelId": IG_ID, "via": "buffer", "status": "sent"}}]}}})
        self.assertEqual(s.Buffer("k", http=http, kanallar=TEST_KANALLARI).bugun_zamanlanmis("2026-10-08"),
                         {"instagram"})
        f = http.cagrilar[0]["json"]["variables"]["input"]["filter"]
        self.assertEqual(f["dueAt"]["start"], "2026-10-07T21:00:00.000Z")

    def test_manychat_govdesi(self):
        http = SahteHttp({"status": "success"})
        metin = s.manychat_guncelle(RAPOR, "MK", http=http)
        c = http.cagrilar[0]
        self.assertEqual(c["url"], "https://api.manychat.com/fb/page/setBotField")
        self.assertEqual(c["json"], {"field_id": 5115106, "field_value": metin})
        self.assertEqual(c["headers"]["Authorization"], "Bearer MK")

    def test_manychat_hata_firlatmaz(self):
        bildirim = []
        http = SahteHttp({"status": "error", "message": "bad"})
        self.assertIsNone(s.manychat(RAPOR, ortam={"MANYCHAT_API_KEY": "k"}, http=http, bildir=bildirim.append))
        self.assertEqual(len(bildirim), 1)

    def test_manychat_anahtarsiz_atlanir(self):
        self.assertIsNone(s.manychat(RAPOR, ortam={}, http=SahteHttp(), bildir=lambda m: None))

    def test_kuru_istek_gondermez_ve_maskeler(self):
        http = SahteHttp()
        with mock.patch("sys.stderr") as err:
            self.assertEqual(s.Buffer("GIZLI", http=http, kuru=True, kanallar=TEST_KANALLARI).gonderi_olustur("x", "u", "m", "D"), "KURU")
            yazilan = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertEqual(http.cagrilar, [])
        self.assertNotIn("GIZLI", yazilan)
        self.assertIn("Bearer ***", yazilan)

    def test_gizle(self):
        self.assertEqual(s.gizle("x Bearer abc123 y", {}), "x Bearer *** y")
        self.assertNotIn("SIR", s.gizle("hata SIR", {"BUFFER_API_KEY": "SIR"}))


class ReleaseTestleri(unittest.TestCase):
    def test_asset_adlari(self):
        self.assertEqual(s.asset_adlari("2026-10-08"), ("gunaydin-2026-10-08.mp4", "gunaydin-2026-10-08-ig.mp4"))
        self.assertEqual(s.asset_url("a/b", "gunaydin-2026-10-08.mp4"),
                         "https://github.com/a/b/releases/download/gunluk-video/gunaydin-2026-10-08.mp4")

    def test_temizleme_7_gun(self):
        adlar = ["gunaydin-2026-09-30.mp4", "gunaydin-2026-09-30-ig.mp4", "gunaydin-2026-10-01.mp4",
                 "gunaydin-2026-10-07-ig.mp4", "baska.mp4", "gunaydin-x.mp4"]
        self.assertEqual(s.silinecek_assetler(adlar, "2026-10-08"),
                         ["gunaydin-2026-09-30-ig.mp4", "gunaydin-2026-09-30.mp4"])

    def test_release_komutlari(self):
        komutlar = []

        def calistir(a):
            komutlar.append(a)
            if a[2] == "view":
                return SimpleNamespace(returncode=0, stdout=json.dumps(
                    {"assets": [{"name": "gunaydin-2026-09-01.mp4"}]}), stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        r = s.Release("a/b", calistir=calistir)
        mevcut = r.hazirla()
        r.yukle(["/t/gunaydin-2026-10-08.mp4"])
        self.assertEqual(r.temizle(mevcut, "2026-10-08"), ["gunaydin-2026-09-01.mp4"])
        self.assertEqual(komutlar[1][:3], ["gh", "release", "upload"])
        self.assertIn("--clobber", komutlar[1])
        self.assertEqual(komutlar[2][2:5], ["delete-asset", "gunluk-video", "gunaydin-2026-09-01.mp4"])
        self.assertEqual(komutlar[2][-2:], ["--repo", "a/b"])

    def test_release_yoksa_olusturur(self):
        komutlar = []

        def calistir(a):
            komutlar.append(a)
            return SimpleNamespace(returncode=1 if a[2] == "view" else 0, stdout="", stderr="not found")
        self.assertEqual(s.Release("a/b", calistir=calistir).hazirla(), [])
        self.assertEqual(komutlar[1][2:4], ["create", "gunluk-video"])
        self.assertIn("--prerelease", komutlar[1])

    def test_ig_varyant_komutu(self):
        k = s.ig_varyant_komutu("in.mp4", "hap.png", "cagri.png", "out.mp4", 50.0)
        filtre = k[k.index("-filter_complex") + 1]
        self.assertIn("enable='lt(t,47.00)'", filtre)           # küçük hap son 3 sn'ye kadar
        self.assertIn("enable='gte(t,47.00)'", filtre)          # büyük çağrı son 3 sn
        self.assertIn("eval=frame", filtre)                     # nabız
        self.assertIn("x='540-w/2':y='1610-h/2'", filtre)       # nabızda merkez sabit
        self.assertEqual([k[i + 1] for i, v in enumerate(k) if v == "-i"], ["in.mp4", "hap.png", "cagri.png"])
        self.assertEqual(k[-1], "out.mp4")
        sabit = s.ig_varyant_komutu("in.mp4", "hap.png", "cagri.png", "out.mp4", 50.0, nabiz=False)
        self.assertNotIn("eval=frame", sabit[sabit.index("-filter_complex") + 1])

    def test_nabiz_zamanlamasi(self):
        self.assertEqual(s.nabiz_olcegi(2.0), 1.0)              # ilk 5 sn nabız yok
        self.assertAlmostEqual(s.nabiz_olcegi(5.25), 1.12)      # 5. sn tepe
        self.assertEqual(s.nabiz_olcegi(5.6), 1.0)              # 0,5 sn sonra biter
        self.assertAlmostEqual(s.nabiz_olcegi(10.25), 1.12)     # her 5 sn

    def test_hap_guvenli_bantta(self):
        y0 = s.IG_HAP_MERKEZ[1] - s.IG_HAP_YUKSEKLIK * (1 + s.IG_NABIZ_GENLIK) / 2
        y1 = s.IG_HAP_MERKEZ[1] + s.IG_HAP_YUKSEKLIK * (1 + s.IG_NABIZ_GENLIK) / 2
        self.assertGreater(y0, 1500)                            # altyazı altı
        self.assertLess(y1, 1920 - 200)                         # IG yanıt kutusu üstü
        self.assertLess(s.IG_CAGRI_Y + s.IG_CAGRI_YUKSEKLIK, 1920 - 200)


class PaylasTestleri(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.video = os.path.join(self.d, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"v")
        self.durum = os.path.join(self.d, "state", "sosyal-son.json")
        self.ortam = {"BUFFER_API_KEY": "k"}
        self.bildirim = []

    def _paylas(self, buffer, release=None, ortam=None):
        return s.paylas(RAPOR, self.video, ortam=self.ortam if ortam is None else ortam, buffer=buffer,
                        release=release or SahteRelease(), bildir=self.bildirim.append,
                        simdi=datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc), durum_yolu=self.durum,
                        ig_uret=sahte_ig, erisim=lambda u: True)

    def test_uc_platform_zamanlanir(self):
        b, r = SahteBuffer(), SahteRelease(mevcut=["gunaydin-2026-09-20.mp4"])
        sonuc = self._paylas(b, r)
        self.assertEqual(sonuc, {"instagram": "id-instagram", "x": "id-x", "tiktok": "id-tiktok"})
        self.assertEqual(sorted(r.yuklenen), ["gunaydin-2026-10-08-ig.mp4", "gunaydin-2026-10-08.mp4"])
        self.assertEqual(r.silinen, ["gunaydin-2026-09-20.mp4"])
        urller = {p: u for p, u, _, _ in b.olusturulan}
        self.assertTrue(urller["instagram"].endswith("/gunaydin-2026-10-08-ig.mp4"))
        self.assertTrue(urller["x"].endswith("/gunaydin-2026-10-08.mp4"))
        self.assertEqual({d for *_, d in b.olusturulan}, {"2026-10-08T05:30:00.000Z"})
        self.assertIn("Sosyal medya: 08:30'de yayınlanacak (Instagram hikâye, X, TikTok). "
                      "İptal için Buffer'dan sil.", self.bildirim[0])
        self.assertIn("id-tiktok", self.bildirim[0])
        self.assertEqual(s.durum_oku(self.durum)["gonderiler"]["x"], "id-x")

    def test_tiktok_fragman_ig_ile_ayni_dosya_ve_csv(self):
        b = SahteBuffer()
        self._paylas(b)                                       # sahte_ig = fragman kabul edilir
        urller = {p: u for p, u, _, _ in b.olusturulan}
        self.assertTrue(urller["tiktok"].endswith("/gunaydin-2026-10-08-ig.mp4"))
        self.assertTrue(urller["x"].endswith("/gunaydin-2026-10-08.mp4"))
        kayit = s.kayit_oku(os.path.join(os.path.dirname(self.durum), "sabah-postlari.csv"))
        self.assertEqual(len(kayit), 1)
        self.assertEqual((kayit[0]["tarih"], kayit[0]["format"], kayit[0]["tiktok_video"]),
                         ("2026-10-08", "B", "fragman"))
        self.assertEqual(kayit[0]["x_id"], "id-x")
        self.assertIn("format B", self.bildirim[0])

    def test_tiktok_fragman_yoksa_ilk_20_sn(self):
        b, r = SahteBuffer(), SahteRelease()
        kesilen = []

        def eski_ig(rapor, girdi, cikti, calisma, **kw):
            kw["bilgi"]["tur"] = "eski"
            return sahte_ig(girdi, cikti, calisma)

        def kirp(girdi, cikti):
            kesilen.append(cikti)
            return sahte_ig(girdi, cikti, None)
        with mock.patch.object(s, "ig_hikaye_uret", side_effect=eski_ig):
            s.paylas(RAPOR, self.video, ortam=self.ortam, buffer=b, release=r, bildir=self.bildirim.append,
                     simdi=datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc), durum_yolu=self.durum,
                     erisim=lambda u: True, kirp=kirp)
        urller = {p: u for p, u, _, _ in b.olusturulan}
        self.assertEqual(len(kesilen), 1)
        self.assertTrue(urller["tiktok"].endswith("/gunaydin-2026-10-08-tt.mp4"))
        self.assertIn("gunaydin-2026-10-08-tt.mp4", r.yuklenen)

    def test_tiktok_kesilemezse_tam_video(self):
        b = SahteBuffer()

        def bozuk_ig(girdi, cikti, calisma):
            raise RuntimeError("fragman yok")

        def bozuk_kirp(girdi, cikti):
            raise RuntimeError("ffmpeg yok")
        s.paylas(RAPOR, self.video, ortam=self.ortam, buffer=b, release=SahteRelease(),
                 bildir=self.bildirim.append, simdi=datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc),
                 durum_yolu=self.durum, ig_uret=bozuk_ig, erisim=lambda u: True, kirp=bozuk_kirp)
        urller = {p: u for p, u, _, _ in b.olusturulan}
        self.assertEqual(set(urller), {"x", "tiktok"})
        self.assertTrue(urller["tiktok"].endswith("/gunaydin-2026-10-08.mp4"))
        self.assertIn("Instagram hikâye GÖNDERİLEMEDİ", self.bildirim[0])

    def test_sabit_saat_ortamdan(self):
        b = SahteBuffer()
        s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k", "SOSYAL_SAAT_TR": "08:30"}, buffer=b,
                 release=SahteRelease(), bildir=self.bildirim.append,
                 simdi=datetime(2026, 10, 8, 5, 12, tzinfo=timezone.utc), durum_yolu=self.durum,
                 ig_uret=sahte_ig, erisim=lambda u: True)
        self.assertEqual({d for *_, d in b.olusturulan}, {"2026-10-08T05:30:00.000Z"})

    def test_kuru_csv_yazmaz(self):
        self._paylas(SahteBuffer(), ortam={"SOSYAL_KURU": "1"})
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.durum), "sabah-postlari.csv")))

    def test_ikinci_calisma_atlanir(self):
        self._paylas(SahteBuffer())
        b2 = SahteBuffer()
        self.assertEqual(self._paylas(b2), {})
        self.assertEqual(b2.olusturulan, [])

    def test_buffer_kontrolu_cift_gonderiyi_engeller(self):
        b = SahteBuffer(zaten={"x", "tiktok"})
        self.assertEqual(set(self._paylas(b)), {"instagram"})

    def test_buffer_kontrolu_hata_verirse_gondermez(self):
        b = SahteBuffer(hata=RuntimeError("ağ"))
        self.assertEqual(self._paylas(b), {})
        self.assertEqual(b.olusturulan, [])
        self.assertTrue(self.bildirim)

    def test_dunku_durum_bugunu_engellemez(self):
        s.durum_yaz("2026-10-07", "x", "eski", self.durum)
        self.assertIn("x", self._paylas(SahteBuffer()))

    def test_kapali(self):
        b = SahteBuffer()
        self.assertEqual(self._paylas(b, ortam={"BUFFER_API_KEY": "k", "SOSYAL_YAYIN": "kapali"}), {})
        self.assertEqual(b.olusturulan, [])

    def test_anahtarsiz_atlanir(self):
        b = SahteBuffer()
        self.assertEqual(self._paylas(b, ortam={}), {})
        self.assertEqual(b.olusturulan, [])

    def test_supheli_metin_o_platforma_gitmez(self):
        r = json.loads(json.dumps(RAPOR))
        r["sections"]["agenda"][0]["title"] = "Bitcoin kesin yükselecek"
        b = SahteBuffer()
        sonuc = s.paylas(r, self.video, ortam=self.ortam, buffer=b, release=SahteRelease(),
                         bildir=self.bildirim.append, durum_yolu=self.durum, ig_uret=sahte_ig,
                         erisim=lambda u: True)
        self.assertEqual(sonuc, {})                       # IG videosunda da aynı başlık var
        self.assertEqual(b.olusturulan, [])
        for ad in ("Instagram hikâye gönderilmedi", "X gönderilmedi", "TikTok gönderilmedi"):
            self.assertIn(ad, self.bildirim[0])
        self.assertIn("şüpheli ifade: kesin", self.bildirim[0])

    def test_platform_hatasi_digerlerini_durdurmaz(self):
        class Yarim(SahteBuffer):
            def gonderi_olustur(self, platform, url, metin, due):
                if platform == "x":
                    raise RuntimeError("X reddetti")
                return super().gonderi_olustur(platform, url, metin, due)
        sonuc = self._paylas(Yarim())
        self.assertEqual(set(sonuc), {"instagram", "tiktok"})
        self.assertIn("X zamanlanamadı", self.bildirim[0])
        self.assertNotIn("x", s.durum_oku(self.durum)["gonderiler"])

    def test_url_erisilemezse_gondermez(self):
        b = SahteBuffer()
        sonuc = s.paylas(RAPOR, self.video, ortam=self.ortam, buffer=b, release=SahteRelease(),
                         bildir=self.bildirim.append, durum_yolu=self.durum, ig_uret=sahte_ig,
                         erisim=lambda u: False)
        self.assertEqual((sonuc, b.olusturulan), ({}, []))
        self.assertIn("erişilebilir değil", self.bildirim[0])

    def test_kuru_durum_yazmaz(self):
        b = SahteBuffer()
        self._paylas(b, ortam={"SOSYAL_KURU": "1"})
        self.assertFalse(os.path.exists(self.durum))


class SahteBufferApi:
    """Buffer GraphQL'i taklit eder: oluşturulanı saklar, posts sorgusunda status filtresini uygular."""
    def __init__(self):
        self.postlar = []
        self.cagrilar = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.cagrilar.append(json)
        g = json["variables"]
        if "channels(" in json["query"]:
            return SahteYanit({"data": {"channels": KANAL_LISTESI}})
        if "createPost" in json["query"]:
            i = g["input"]
            n = {"id": f"p{len(self.postlar) + 1}", "channelId": i["channelId"], "via": "api",
                 "dueAt": i.get("dueAt"), "status": "draft" if i.get("saveToDraft") else "scheduled"}
            self.postlar.append(n)
            return SahteYanit({"data": {"createPost": {"post": n}}})
        durumlar = g["input"]["filter"].get("status") or [n["status"] for n in self.postlar]
        return SahteYanit({"data": {"posts": {"edges": [
            {"node": n} for n in self.postlar if n["status"] in durumlar]}}})


class TaslakTestleri(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.video = os.path.join(self.d, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"v")
        self.durum = os.path.join(self.d, "state", "sosyal-son.json")
        self.bildirim = []

    def _paylas(self, buffer, ortam, release=None):
        return s.paylas(RAPOR, self.video, ortam=ortam, buffer=buffer, release=release or SahteRelease(),
                        bildir=self.bildirim.append, simdi=datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc),
                        durum_yolu=self.durum, ig_uret=sahte_ig, erisim=lambda u: True)

    def test_taslak_bayragi_govdeye_girer(self):
        g = s.Buffer("k", taslak=True, kanallar=TEST_KANALLARI).gonderi_girdisi("x", "https://u/v.mp4", "m", "D")
        self.assertIs(g["saveToDraft"], True)
        self.assertEqual(g["dueAt"], "D")
        self.assertNotIn("saveToDraft", s.Buffer("k", kanallar=TEST_KANALLARI).gonderi_girdisi("x", "u", "m", "D"))

    def test_taslak_ortamdan_ve_istek(self):
        api = SahteBufferApi()
        b = s.Buffer("k", http=api, taslak=s.taslak_mi({"SOSYAL_TASLAK": "1"}), kanallar=TEST_KANALLARI)
        b.gonderi_olustur("tiktok", "u", "m", "D")
        self.assertIs(api.cagrilar[0]["variables"]["input"]["saveToDraft"], True)
        self.assertFalse(s.taslak_mi({}))

    def test_taslak_kilit_yazmaz_test_asset_adi_ve_mesaj(self):
        r = SahteRelease()
        api = SahteBufferApi()
        b = s.Buffer("k", http=api, taslak=True)
        sonuc = self._paylas(b, {"BUFFER_API_KEY": "k", "SOSYAL_TASLAK": "1"}, r)
        self.assertEqual(set(sonuc), {"instagram", "x", "tiktok"})
        self.assertEqual({n["status"] for n in api.postlar}, {"draft"})
        self.assertFalse(os.path.exists(self.durum))
        self.assertEqual(sorted(r.yuklenen), ["gunaydin-2026-10-08-test-ig.mp4", "gunaydin-2026-10-08-test.mp4"])
        self.assertTrue(self.bildirim[0].startswith(
            "TEST: Buffer'da 3 taslak oluşturuldu (Instagram hikâye, X, TikTok). Kontrol edip silebilirsin."))

    def test_taslak_kilidi_okumaz(self):
        for p in s.PLATFORMLAR:
            s.durum_yaz("2026-10-08", p, "gercek", self.durum)
        b = SahteBuffer(zaten=set(s.PLATFORMLAR))
        self.assertEqual(set(self._paylas(b, {"BUFFER_API_KEY": "k", "SOSYAL_TASLAK": "1"})), set(s.PLATFORMLAR))

    def test_taslaklar_gercek_calismayi_engellemez(self):
        api = SahteBufferApi()
        self._paylas(s.Buffer("k", http=api, taslak=True), {"BUFFER_API_KEY": "k", "SOSYAL_TASLAK": "1"})
        sonuc = self._paylas(s.Buffer("k", http=api), {"BUFFER_API_KEY": "k"})
        self.assertEqual(set(sonuc), {"instagram", "x", "tiktok"})
        self.assertEqual([n["status"] for n in api.postlar], ["draft"] * 3 + ["scheduled"] * 3)
        self.assertEqual(set(s.durum_oku(self.durum)["gonderiler"]), set(s.PLATFORMLAR))
        # gerçek gönderiler bundan sonra yine çift gönderiyi engeller
        self.assertEqual(self._paylas(s.Buffer("k", http=api), {"BUFFER_API_KEY": "k"}), {})

    def test_bugun_kontrolu_draft_saymaz(self):
        http = SahteHttp({"data": {"posts": {"edges": [
            {"node": {"channelId": "6ac5fcb16a5c39ccb63d823e", "via": "api", "status": "draft"}},
            {"node": {"channelId": IG_ID, "via": "buffer", "status": "error"}},
            {"node": {"channelId": "6ac5fc7f6a5c39ccb63d7f09", "via": "api", "status": "scheduled"}}]}}})
        self.assertEqual(s.Buffer("k", http=http, kanallar=TEST_KANALLARI).bugun_zamanlanmis("2026-10-08"), {"tiktok"})
        # Buffer çoklu status filtresinde boş dönüyor: süzgeç istemcide
        self.assertNotIn("status", http.cagrilar[0]["json"]["variables"]["input"]["filter"])

    def test_temizlik_test_assetlerini_kapsar(self):
        adlar = ["gunaydin-2026-09-30-test.mp4", "gunaydin-2026-09-30-test-ig.mp4",
                 "gunaydin-2026-10-07-test.mp4", "gunaydin-2026-09-30-ig-test.mp4"]
        self.assertEqual(s.silinecek_assetler(adlar, "2026-10-08"),
                         ["gunaydin-2026-09-30-test-ig.mp4", "gunaydin-2026-09-30-test.mp4"])
        self.assertEqual(s.asset_adlari("2026-10-08", test=True),
                         ("gunaydin-2026-10-08-test.mp4", "gunaydin-2026-10-08-test-ig.mp4"))


def _kanal(i, servis, ad, kopuk=False, kilitli=False):
    return {"id": i, "service": servis, "name": ad, "isDisconnected": kopuk, "isLocked": kilitli}


class KanalTestleri(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.video = os.path.join(self.d, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"v")
        self.durum = os.path.join(self.d, "state", "sosyal-son.json")
        self.bildirim = []

    def _paylas(self, buffer):
        return s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k"}, buffer=buffer, release=SahteRelease(),
                        bildir=self.bildirim.append, simdi=datetime(2026, 10, 8, 5, 0, tzinfo=timezone.utc),
                        durum_yolu=self.durum, ig_uret=sahte_ig, erisim=lambda u: True)

    def test_servise_gore_eslesir(self):
        http = SahteHttp({"data": {"channels": KANAL_LISTESI}})
        b = s.Buffer("k", http=http)
        self.assertEqual(b.kanallari_bul(), (TEST_KANALLARI, []))
        self.assertEqual(http.cagrilar[0]["json"]["variables"]["input"]["organizationId"], s.ORG_ID)
        self.assertEqual(b.gonderi_girdisi("instagram", "u", "", "D")["channelId"], IG_ID)

    def test_birden_fazla_eslesmede_ada_ve_baglantiya_gore(self):
        liste = [_kanal("eski", "instagram", "dogukanlive", kopuk=True), _kanal("baska", "instagram", "baskahesap"),
                 _kanal("yeni", "instagram", "DogukanLive"), KANAL_LISTESI[1], KANAL_LISTESI[2]]
        kanallar, sorunlar = s.Buffer("k", http=SahteHttp({"data": {"channels": liste}})).kanallari_bul()
        self.assertEqual((kanallar["instagram"], sorunlar), ("yeni", []))

    def test_kopuk_ve_eksik_kanal_atlanir(self):
        liste = [_kanal(IG_ID, "instagram", "dogukanlive", kopuk=True), _kanal(X_ID, "twitter", "DogukanDogan",
                                                                             kilitli=True)]
        kanallar, sorunlar = s.Buffer("k", http=SahteHttp({"data": {"channels": liste}})).kanallari_bul()
        self.assertEqual(kanallar, {})
        self.assertIn("Instagram hikâye (dogukanlive) bağlantısı kopmuş, yeniden bağla", sorunlar[0])
        self.assertIn("X (DogukanDogan) kanalı kilitli", sorunlar[1])
        self.assertIn("TikTok kanalı bulunamadı", sorunlar[2])

    def test_kopuk_kanal_paylasimda_atlanir_ve_uyarilir(self):
        api = SahteBufferApi()
        liste = [_kanal(IG_ID, "instagram", "dogukanlive", kopuk=True)] + KANAL_LISTESI[1:]
        api_post = api.post

        def post(url, json=None, headers=None, timeout=None):
            if "channels(" in json["query"]:
                api.cagrilar.append(json)
                return SahteYanit({"data": {"channels": liste}})
            return api_post(url, json=json, headers=headers, timeout=timeout)
        api.post = post
        sonuc = self._paylas(s.Buffer("k", http=api))
        self.assertEqual(set(sonuc), {"x", "tiktok"})
        self.assertNotIn(IG_ID, {n["channelId"] for n in api.postlar})
        self.assertIn("Instagram hikâye (dogukanlive) bağlantısı kopmuş, yeniden bağla", self.bildirim[0])
        self.assertNotIn("instagram", s.durum_oku(self.durum)["gonderiler"])
        # posts kontrolü yalnız dinamik id'lerle
        postlar = [c for c in api.cagrilar if "posts(" in c["query"]][0]
        self.assertEqual(postlar["variables"]["input"]["filter"]["channelIds"], [X_ID, TT_ID])

    def test_kanal_sorgusu_hatasinda_hic_gondermez(self):
        b = SahteBuffer(kanal_hatasi=RuntimeError("Buffer hatası: ağ"))
        self.assertEqual(self._paylas(b), {})
        self.assertEqual(b.olusturulan, [])
        self.assertIn("Buffer kanal listesi alınamadı, hiçbir platforma gönderilmedi", self.bildirim[0])

    def test_graphql_hatasinda_hic_gondermez(self):
        http = SahteHttp({"errors": [{"message": "Actor can not access", "extensions": {"code": "FORBIDDEN"}}]})
        self.assertEqual(self._paylas(s.Buffer("k", http=http)), {})
        self.assertEqual(len(http.cagrilar), 1)
        self.assertIn("Actor can not access [FORBIDDEN]", self.bildirim[0])

    def test_tum_kanallar_kopuksa_uyarir(self):
        b = SahteBuffer(kopuk=set(s.PLATFORMLAR), kanal_sorunlari=["Buffer'da X bağlantısı kopmuş, yeniden bağla"])
        self.assertEqual(self._paylas(b), {})
        self.assertTrue(self.bildirim[0].startswith("⚠️ Sosyal medya: hiçbir platforma gönderilmedi."))
        self.assertIn("• Buffer'da X bağlantısı kopmuş", self.bildirim[0])

    def test_kuru_yer_tutucu_kanal(self):
        b = s.Buffer("k", http=SahteHttp(), kuru=True)
        with mock.patch("sys.stderr"):
            kanallar, sorunlar = b.kanallari_bul()
        self.assertEqual((set(kanallar), sorunlar), (set(s.PLATFORMLAR), []))

    def test_create_post_mutation_hatasi_acik_yazilir(self):
        http = SahteHttp({"data": {"createPost": {"__typename": "PostChannelNotFoundError",
                                                  "message": "Channel not found"}}})
        with self.assertRaisesRegex(RuntimeError, r"Buffer reddetti \(PostChannelNotFoundError\): Channel not found"):
            s.Buffer("k", http=http, kanallar=TEST_KANALLARI).gonderi_olustur("instagram", "u", "", "D")

    def test_create_post_hata_durumu(self):
        http = SahteHttp({"data": {"createPost": {"post": {"id": "p9", "status": "error",
                                                           "error": {"message": "Token expired"}}}}})
        with self.assertRaisesRegex(RuntimeError, r"hatalı işaretledi \(id p9, durum error\): Token expired"):
            s.Buffer("k", http=http, kanallar=TEST_KANALLARI).gonderi_olustur("instagram", "u", "", "D")

    def test_platform_hatasi_mesajda_net(self):
        class IgRed(SahteBuffer):
            def gonderi_olustur(self, platform, url, metin, due):
                if platform == "instagram":
                    raise RuntimeError("Buffer reddetti (PostChannelNotFoundError): yok")
                return super().gonderi_olustur(platform, url, metin, due)
        self._paylas(IgRed())
        self.assertIn("⚠️ Sorunlar:\n• Instagram hikâye zamanlanamadı: Buffer reddetti (PostChannelNotFoundError)",
                      self.bildirim[0])


class IgSureTestleri(unittest.TestCase):
    """IG hikâyesi Buffer'da ≤1 dk olmalı (9 Eki 2026: 63,8 sn reddedildi)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.video = os.path.join(self.d, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"v")
        self.durum = os.path.join(self.d, "state", "sosyal-son.json")
        self.bildirim = []

    def _paylas(self, buffer, ig_uret=sahte_ig):
        with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out, \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            sonuc = s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k"}, buffer=buffer,
                             release=SahteRelease(), bildir=self.bildirim.append,
                             simdi=datetime(2026, 10, 9, 5, 0, tzinfo=timezone.utc), durum_yolu=self.durum,
                             ig_uret=ig_uret, erisim=lambda u: True)
        return sonuc, out.getvalue()

    def test_katsayi(self):
        self.assertIsNone(s.ig_hiz_katsayisi(45.0))
        self.assertIsNone(s.ig_hiz_katsayisi(59.5))
        k = s.ig_hiz_katsayisi(63.8)
        self.assertAlmostEqual(k, 1.0814, places=3)
        self.assertLessEqual(63.8 / k, 59.5)
        self.assertAlmostEqual(s.ig_hiz_katsayisi(67.8), 67.8 / 59.0)   # sınırın hemen altı
        with self.assertRaises(s.IgCokUzun):
            s.ig_hiz_katsayisi(75.0)

    def test_hizlandir_komutu(self):
        k = s.ig_hizlandir_komutu("in.mp4", "out.mp4", 63.8 / 59.0)
        filtre = k[k.index("-filter_complex") + 1]
        self.assertEqual(filtre, "[0:v]setpts=PTS/1.0814[v];[0:a]atempo=1.0814[a]")
        self.assertEqual(k[-1], "out.mp4")
        sessiz = s.ig_hizlandir_komutu("in.mp4", "out.mp4", 1.08, ses=False)
        self.assertNotIn("atempo", sessiz[sessiz.index("-filter_complex") + 1])
        self.assertNotIn("[a]", sessiz)

    def _uret(self, sure_girdi, sure_cikti):
        """ig_varyant_uret: ffmpeg/ffprobe mock'lu. -> (komutlar, hata)."""
        komutlar = []
        sureler = iter([sure_girdi, sure_cikti])

        def calistir(k, **kw):
            komutlar.append(k)
            return SimpleNamespace(returncode=0, stdout="0\n", stderr="")
        with mock.patch.object(s, "_sure", side_effect=lambda y: next(sureler)), \
                mock.patch.object(s.subprocess, "run", side_effect=calistir), \
                mock.patch.object(s, "kucuk_hap", side_effect=lambda y: y), \
                mock.patch.object(s, "cagri_katmani", side_effect=lambda y: y), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            try:
                s.ig_varyant_uret("in.mp4", os.path.join(self.d, "out.mp4"), self.d)
                return komutlar, None
            except Exception as e:      # noqa: BLE001
                return komutlar, e

    def test_uzun_video_hizlanir(self):
        komutlar, hata = self._uret(63.8, 59.0)
        self.assertIsNone(hata)
        hiz = [k for k in komutlar if "-filter_complex" in k and "setpts" in k[k.index("-filter_complex") + 1]]
        self.assertEqual(len(hiz), 1)
        self.assertIn("atempo=1.0814", hiz[0][hiz[0].index("-filter_complex") + 1])
        self.assertEqual(hiz[0][-1], os.path.join(self.d, "out.mp4"))
        # hızlandırma, varyant (hap + son çağrı) üretildikten SONRA, orijinal süreyle
        varyant = komutlar[0]
        self.assertIn("enable='gte(t,60.80)'", varyant[varyant.index("-filter_complex") + 1])

    def test_kisa_video_hizlanmaz(self):
        komutlar, hata = self._uret(45.0, None)
        self.assertIsNone(hata)
        self.assertEqual(len(komutlar), 1)
        self.assertEqual(komutlar[0][-1], os.path.join(self.d, "out.mp4"))

    def test_hizlanmis_hala_uzunsa_hata(self):
        _, hata = self._uret(63.8, 60.2)
        self.assertIsInstance(hata, RuntimeError)

    def test_cok_uzun_ig_atlanir_uyari(self):
        def uzun(girdi, cikti, calisma, kavram=None):
            raise s.IgCokUzun(75.0)
        b = SahteBuffer()
        sonuc, out = self._paylas(b, ig_uret=uzun)
        self.assertEqual(set(sonuc), {"x", "tiktok"})
        self.assertNotIn("instagram", [p for p, *_ in b.olusturulan])
        self.assertIn("IG hikâyesi için video çok uzun: 75.0 sn", self.bildirim[0])
        self.assertIn("::warning::", out)
        self.assertIn("video çok uzun", out)

    def test_mutation_hatasi_net_uyari(self):
        http = SahteHttp({"data": {"createPost": {
            "__typename": "InvalidInputError",
            "message": "Invalid post: Video must be no longer than 1 minute for Instagram Stories."}}})
        with self.assertRaises(s.BufferReddi) as c:
            s.Buffer("k", http=http, kanallar=TEST_KANALLARI).gonderi_olustur("instagram", "u", "", "D")
        self.assertEqual(c.exception.tur, "InvalidInputError")

        class Reddeden(SahteBuffer):
            def gonderi_olustur(self, platform, url, metin, due):
                if platform == "instagram":
                    raise s.BufferReddi("InvalidInputError", "Invalid post: Video must be no longer than "
                                                             "1 minute for Instagram Stories.")
                return super().gonderi_olustur(platform, url, metin, due)
        sonuc, out = self._paylas(Reddeden())
        self.assertEqual(set(sonuc), {"x", "tiktok"})
        beklenen = ("Instagram hikâye GÖNDERİLEMEDİ: Invalid post: Video must be no longer than "
                    "1 minute for Instagram Stories.")
        self.assertTrue(self.bildirim[0].startswith("⚠️ " + beklenen))
        self.assertIn("::warning::[sosyal] " + beklenen, out)


class IgGercekFfmpegTesti(unittest.TestCase):
    """Gerçek ffmpeg ile sentetik 62 sn video (ffmpeg yoksa atlanır)."""

    @unittest.skipUnless(__import__("shutil").which("ffmpeg") and __import__("shutil").which("ffprobe")
                         and os.environ.get("IG_FFMPEG_TESTI") == "1",
                         "IG_FFMPEG_TESTI=1 ve ffmpeg gerekli")
    def test_62_sn_hizlanir(self):
        import subprocess
        d = tempfile.mkdtemp()
        girdi, cikti = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1080x1920:r=30:d=62",
                        "-f", "lavfi", "-i", "sine=f=440:d=62", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", girdi], check=True)
        s.ig_varyant_uret(girdi, cikti, d)
        sure = s._sure(cikti)
        self.assertLessEqual(sure, s.IG_MAX_SN)
        self.assertGreater(sure, 58.5)
        self.assertTrue(s._ses_var_mi(cikti))


class IgFragmanTestleri(unittest.TestCase):
    """IG hikâyesine ~20 sn fragman; üretilemezse eski tam video varyantı."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.video = os.path.join(self.d, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"v")
        self.cagri = []

    def fragman(self, rapor, cikti, calisma):
        self.cagri.append(("fragman", rapor["id"], cikti))
        with open(cikti, "wb") as f:
            f.write(b"fragman")
        return cikti

    def bozuk_fragman(self, rapor, cikti, calisma):
        self.cagri.append(("fragman", rapor["id"], cikti))
        raise RuntimeError("ElevenLabs HTTP 401")

    def eski(self, girdi, cikti, calisma, kavram=None):
        self.cagri.append(("eski", girdi, cikti))
        self.kavram = kavram
        with open(cikti, "wb") as f:
            f.write(b"eski")
        return cikti

    def _hikaye(self, fragman, ortam=None):
        notlar = []
        cikti = os.path.join(self.d, "ig.mp4")
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            yol = s.ig_hikaye_uret(RAPOR, self.video, cikti, self.d, fragman=fragman, eski=self.eski,
                                   ortam=ortam or {}, notlar=notlar)
        with open(yol, "rb") as f:
            return f.read(), notlar

    def test_fragman_secilir(self):
        icerik, notlar = self._hikaye(self.fragman)
        self.assertEqual(icerik, b"fragman")
        self.assertEqual([c[0] for c in self.cagri], ["fragman"])
        self.assertEqual(notlar, [])

    def test_fragman_hatasinda_eski_varyant(self):
        icerik, notlar = self._hikaye(self.bozuk_fragman)
        self.assertEqual(icerik, b"eski")
        self.assertEqual([c[0] for c in self.cagri], ["fragman", "eski"])
        self.assertEqual(self.cagri[1][1], self.video)                  # eski varyant tam videodan
        self.assertIn("IG fragmanı üretilemedi", notlar[0])
        self.assertIn("ElevenLabs HTTP 401", notlar[0])

    def test_bayrakla_kapatilir(self):
        icerik, _ = self._hikaye(self.fragman, ortam={"IG_FRAGMAN": "kapali"})
        self.assertEqual(icerik, b"eski")
        self.assertEqual([c[0] for c in self.cagri], ["eski"])

    def test_eski_varyant_ig_cok_uzun_korunur(self):
        def uzun(girdi, cikti, calisma, kavram=None):
            raise s.IgCokUzun(75.0)
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            with self.assertRaises(s.IgCokUzun):
                s.ig_hikaye_uret(RAPOR, self.video, os.path.join(self.d, "ig.mp4"), self.d,
                                 fragman=self.bozuk_fragman, eski=uzun, ortam={})

    def _paylas(self, fragman):
        b, r = SahteBuffer(), SahteRelease()
        bildirim = []
        with mock.patch.object(s, "ig_fragman_uret", side_effect=fragman), \
                mock.patch.object(s, "ig_varyant_uret", side_effect=self.eski), \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            sonuc = s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k"}, buffer=b, release=r,
                             bildir=bildirim.append, simdi=datetime(2026, 10, 9, 5, 0, tzinfo=timezone.utc),
                             durum_yolu=os.path.join(self.d, "state", "sosyal-son.json"),
                             erisim=lambda u: True)
        return sonuc, r, bildirim

    def test_paylas_varsayilan_ig_fragman(self):
        sonuc, r, _ = self._paylas(self.fragman)
        self.assertEqual(set(sonuc), {"instagram", "x", "tiktok"})
        self.assertEqual([c[0] for c in self.cagri], ["fragman"])
        self.assertTrue(self.cagri[0][2].endswith("gunaydin-2026-10-08-ig.mp4"))   # asset adı aynı
        self.assertIn("gunaydin-2026-10-08.mp4", r.yuklenen)                       # X/TikTok tam video

    def test_paylas_fragman_hatasinda_eski_ve_uyari(self):
        sonuc, _, bildirim = self._paylas(self.bozuk_fragman)
        self.assertEqual(set(sonuc), {"instagram", "x", "tiktok"})
        self.assertEqual([c[0] for c in self.cagri], ["fragman", "eski"])
        self.assertIn("IG fragmanı üretilemedi", bildirim[0])

    def test_x_tiktok_ig_fragmanindan_once_zamanlanir(self):
        b = SahteBuffer()
        gorulen = []

        def yavas_fragman(rapor, cikti, calisma):
            gorulen.append([p for p, *_ in b.olusturulan])
            raise s.FragmanZamanAsimi("IG fragmanı 240 sn içinde bitmedi, durduruldu")
        bildirim = []
        with mock.patch.object(s, "ig_fragman_uret", side_effect=yavas_fragman), \
                mock.patch.object(s, "ig_varyant_uret", side_effect=self.eski), \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            sonuc = s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k"}, buffer=b, release=SahteRelease(),
                             bildir=bildirim.append, simdi=datetime(2026, 10, 9, 5, 0, tzinfo=timezone.utc),
                             durum_yolu=os.path.join(self.d, "state", "sosyal-son.json"), erisim=lambda u: True)
        self.assertEqual(gorulen, [["x"]])                              # fragman başlarken X hazır
        self.assertEqual([p for p, *_ in b.olusturulan], ["x", "tiktok", "instagram"])
        self.assertEqual(list(sonuc), ["instagram", "x", "tiktok"])
        self.assertIn("240 sn içinde bitmedi", bildirim[0])              # admin uyarısı, eski varyant gitti

    def test_ig_tamamen_coker_x_tiktok_etkilenmez(self):
        def bozuk(girdi, cikti, calisma):
            raise RuntimeError("ffmpeg yok")
        b = SahteBuffer()
        bildirim = []
        with mock.patch("sys.stdout", new_callable=__import__("io").StringIO), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            sonuc = s.paylas(RAPOR, self.video, ortam={"BUFFER_API_KEY": "k"}, buffer=b, release=SahteRelease(),
                             bildir=bildirim.append, simdi=datetime(2026, 10, 9, 5, 0, tzinfo=timezone.utc),
                             durum_yolu=os.path.join(self.d, "state", "sosyal-son.json"),
                             ig_uret=bozuk, erisim=lambda u: True)
        self.assertEqual(set(sonuc), {"x", "tiktok"})
        self.assertIn("Instagram hikâye GÖNDERİLEMEDİ: ffmpeg yok", bildirim[0])

    def test_fragman_alt_sureci_zaman_siniri(self):
        class Takilan:
            pid = 0

            def wait(self, timeout=None):
                raise s.subprocess.TimeoutExpired("python", timeout)
        komutlar = []

        def popen(k, **kw):
            komutlar.append((k, kw))
            return Takilan()
        with mock.patch("video.calistir._oldur") as oldur:
            with self.assertRaises(s.FragmanZamanAsimi):
                s.ig_fragman_uret(RAPOR, os.path.join(self.d, "ig.mp4"), self.d, sure_siniri=5, popen=popen)
        oldur.assert_called_once()
        k, kw = komutlar[0]
        self.assertEqual(k[1:3], ["-m", "video.fragman"])
        self.assertTrue(kw.get("start_new_session") or os.name == "nt")
        with open(os.path.join(self.d, "fragman-rapor.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["id"], RAPOR["id"])

    def test_fragman_alt_sureci_hata_kodu(self):
        class Biten:
            pid = 0

            def wait(self, timeout=None):
                return 1
        with self.assertRaises(RuntimeError):
            s.ig_fragman_uret(RAPOR, os.path.join(self.d, "ig.mp4"), self.d, popen=lambda k, **kw: Biten())
        self.assertEqual(s.IG_FRAGMAN_SURE_SN, 240)


class SahteManyChat:
    """GET getBotFields + POST setBotFieldByName / setBotField kaydı."""

    def __init__(self, alanlar=None, get_hata=None, post_yanitlari=None):
        self.alanlar, self.get_hata = alanlar, get_hata
        self.post_yanitlari = list(post_yanitlari or [])
        self.get_cagrilar, self.post_cagrilar = [], []

    def get(self, url, headers=None, timeout=None):
        self.get_cagrilar.append({"url": url, "headers": headers})
        if self.get_hata:
            raise self.get_hata
        if self.alanlar is None:
            return SahteYanit({"status": "error", "message": "nope"}, 400)
        return SahteYanit({"status": "success", "data": [
            {"id": 100 + i, "name": ad, "type": "number", "value": v} for i, (ad, v) in enumerate(self.alanlar.items())]})

    def post(self, url, json=None, headers=None, timeout=None):
        self.post_cagrilar.append({"url": url, "json": json, "headers": headers})
        return SahteYanit(self.post_yanitlari.pop(0) if self.post_yanitlari else {"status": "success"})


AKADEMI_SOZLUK = os.environ.get("AKADEMI_SOZLUK") or os.path.expanduser("~/akademi/src/sozluk.json")


class KavramTestleri(unittest.TestCase):
    def test_veri_dosyasi(self):
        ks = s.kavramlar()
        self.assertGreaterEqual(len(ks), 20)
        self.assertEqual(len({k["slug"] for k in ks}), len(ks))
        for k in ks:
            self.assertRegex(k["slug"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertTrue(k["ad"].strip())
            self.assertLessEqual(len(k["aciklama"]), 140, k["slug"])
            # kanal çizgisi: al-sat / fiyat tahmini / kâr vaadi yok
            self.assertEqual(s.supheli_kelimeler(k["ad"] + " " + k["aciklama"]), [], k["slug"])

    @unittest.skipUnless(os.path.isfile(AKADEMI_SOZLUK), "akademi sözlüğü yerelde yok")
    def test_sluglar_akademi_ile_eslesir(self):
        with open(AKADEMI_SOZLUK, encoding="utf-8") as f:
            akademi = {t["slug"] for t in json.load(f)["terimler"]}
        bizde = {k["slug"] for k in s.kavramlar()}
        self.assertEqual(bizde - akademi, set(), "akademi'de olmayan slug")
        self.assertEqual(akademi - bizde, set(), "kavramlar.json'a eklenmemiş akademi terimi")

    def test_secim_deterministik(self):
        a = s.gunun_kavrami("2026-10-15")
        self.assertEqual(a, s.gunun_kavrami("2026-10-15"))
        from datetime import date
        self.assertEqual(a, s.gunun_kavrami(date(2026, 10, 15)))
        ks = s.kavramlar()
        # ardışık günler sırayla döner, N gün sonra başa gelir
        self.assertEqual(s.gunun_kavrami("2026-10-16"), ks[(ks.index(a) + 1) % len(ks)])
        gunler = [s.gunun_kavrami(date.fromordinal(date(2026, 10, 15).toordinal() + i)) for i in range(len(ks))]
        self.assertEqual(len({k["slug"] for k in gunler}), len(ks))

    def test_veri_yoksa_none(self):
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            self.assertIsNone(s.gunun_kavrami("bozuk-tarih"))
        self.assertIsNone(s.gunun_kavrami("2026-10-15", liste=()))

    def test_manychat_metni_kavram_blogu(self):
        k = {"slug": "rsi", "ad": "RSI", "aciklama": "Bir gösterge."}
        t = s.manychat_metni(RAPOR, kavram=k)
        self.assertTrue(t.startswith("📅 8 Ekim\n• "))
        self.assertTrue(t.endswith("\n\n🧠 Günün kavramı: RSI\nBir gösterge.\n"
                                   "→ akademi.dogukanlive.com/sozluk/rsi/"))
        self.assertEqual(t.count("\n• "), 3)
        self.assertEqual(s.manychat_metni(RAPOR, kavram=False).count("🧠"), 0)
        self.assertIn("🧠 Günün kavramı: ", s.manychat_metni(RAPOR))      # varsayılan: tarihten seçilir

    def test_manychat_metni_sinir_kavram_korunur(self):
        uzun = {"id": "2026-10-15", "sections": {"agenda": [
            {"title": f"{i}. " + ("çok uzun gündem başlığı " * 10)} for i in range(3)]}}
        en_uzun = max(s.kavramlar(), key=lambda k: len(s.kavram_blogu(k)))
        for sinir in (600, 400, 300):
            with mock.patch.object(s, "MANYCHAT_SINIR", sinir), mock.patch.object(s, "BASLIK_SINIR", 200):
                t = s.manychat_metni(uzun, kavram=en_uzun)
            self.assertLessEqual(len(t), sinir)
            self.assertTrue(t.endswith(s.kavram_blogu(en_uzun)), sinir)
            self.assertTrue(t.startswith("📅 15 Ekim"))
        with mock.patch.object(s, "MANYCHAT_SINIR", 400), mock.patch.object(s, "BASLIK_SINIR", 200):
            t = s.manychat_metni(uzun, kavram=en_uzun)
        self.assertEqual(t.count("\n• "), 3)                     # önce kısaltılır, adet korunur
        self.assertIn("…", t)
        for k in s.kavramlar():
            self.assertLessEqual(len(s.manychat_metni(uzun, kavram=k)), 600)


class GunlukSayacTestleri(unittest.TestCase):
    def _calistir(self, http, ortam=None):
        bildirim = []
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO), \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
            metin = s.manychat(RAPOR, ortam={"MANYCHAT_API_KEY": "MK"} if ortam is None else ortam, http=http, bildir=bildirim.append)
        return metin, bildirim, out.getvalue()

    def test_oku_bildir_sifirla_sonra_ozet(self):
        http = SahteManyChat({"bugun_ozet": "x", "bugun_gun_sayac": 7, "bugun_sayac": 132})
        metin, bildirim, _ = self._calistir(http)
        self.assertEqual(http.get_cagrilar[0]["url"], "https://api.manychat.com/fb/page/getBotFields")
        self.assertEqual(http.get_cagrilar[0]["headers"]["Authorization"], "Bearer MK")
        self.assertEqual(bildirim, ["Dün 7 kişi DM'den BUGÜN yazdı (toplam: 132)"])
        self.assertEqual([c["url"] for c in http.post_cagrilar],
                         ["https://api.manychat.com/fb/page/setBotFieldByName",
                          "https://api.manychat.com/fb/page/setBotField"])          # sıfırlama ÖZETTEN önce
        self.assertEqual(http.post_cagrilar[0]["json"], {"field_name": "bugun_gun_sayac", "field_value": 0})
        self.assertEqual(http.post_cagrilar[1]["json"]["field_id"], 5115106)
        self.assertIsNotNone(metin)

    def test_ondalik_ve_bos_deger(self):
        http = SahteManyChat({"bugun_gun_sayac": 3.0})
        _, bildirim, _ = self._calistir(http)
        self.assertEqual(bildirim, ["Dün 3 kişi DM'den BUGÜN yazdı"])                   # toplam alanı yok
        http = SahteManyChat({"bugun_gun_sayac": None, "bugun_sayac": "40"})
        _, bildirim, _ = self._calistir(http)
        self.assertEqual(bildirim, ["Dün 0 kişi DM'den BUGÜN yazdı (toplam: 40)"])
        self.assertEqual([c["url"] for c in http.post_cagrilar], [s.MANYCHAT_API])     # 0 ise sıfırlama yok

    def test_alan_yoksa_akis_kirilmaz(self):
        http = SahteManyChat({"bugun_ozet": "x", "bugun_sayac": 5})
        metin, bildirim, out = self._calistir(http)
        self.assertIsNotNone(metin)
        self.assertEqual(bildirim, [])                                    # sessiz: admin'e yazılmaz
        self.assertIn("::warning::[manychat] ManyChat 'bugun_gun_sayac' alanı yok", out)
        self.assertEqual([c["url"] for c in http.post_cagrilar], [s.MANYCHAT_API])

    def test_hata_akisi_kirmaz_ve_secret_sizmaz(self):
        for http in (SahteManyChat(get_hata=ConnectionError("Bearer MK zaman aşımı")),
                     SahteManyChat(alanlar=None),
                     SahteManyChat({"bugun_gun_sayac": "abc"})):
            metin, bildirim, out = self._calistir(http)
            self.assertIsNotNone(metin)
            self.assertEqual(bildirim, [])
            self.assertIn("::warning::[manychat] ManyChat günlük sayaç", out)
            self.assertNotIn("MK", out.replace("[manychat]", ""))
            self.assertEqual(http.post_cagrilar[-1]["url"], s.MANYCHAT_API)

    def test_sifirlama_hatasi_akisi_kirmaz(self):
        http = SahteManyChat({"bugun_gun_sayac": 4}, post_yanitlari=[{"status": "error"}, {"status": "success"}])
        metin, bildirim, out = self._calistir(http)
        self.assertIsNotNone(metin)
        self.assertEqual(bildirim, ["Dün 4 kişi DM'den BUGÜN yazdı",
                                    "⚠️ bugun_gun_sayac sıfırlanamadı, yarınki sayı birikimli olacak."])
        self.assertIn("::warning::[manychat] ManyChat günlük sayaç sıfırlanamadı", out)
        self.assertEqual([c["url"] for c in http.post_cagrilar], [s.MANYCHAT_ADLA_API, s.MANYCHAT_API])

    def test_taslak_ve_kuru_sayaca_dokunmaz(self):
        http = SahteManyChat({"bugun_gun_sayac": 9})
        _, bildirim, _ = self._calistir(http, ortam={"MANYCHAT_API_KEY": "MK", "SOSYAL_TASLAK": "1"})
        self.assertEqual((http.get_cagrilar, bildirim), ([], []))
        self.assertEqual([c["url"] for c in http.post_cagrilar], [s.MANYCHAT_API])
        http = SahteManyChat({"bugun_gun_sayac": 9})
        self._calistir(http, ortam={"SOSYAL_KURU": "1"})
        self.assertEqual((http.get_cagrilar, http.post_cagrilar), ([], []))

    def test_anahtarsiz_hic_cagri_yok(self):
        http = SahteManyChat({"bugun_gun_sayac": 9})
        metin, _, _ = self._calistir(http, ortam={})
        self.assertIsNone(metin)
        self.assertEqual((http.get_cagrilar, http.post_cagrilar), ([], []))


class IgKavramHapTestleri(unittest.TestCase):
    def test_hap_metni_sigar(self):
        metin, boyut = s.hap_metni_sec(40, 30, 28)
        self.assertEqual((metin, boyut), (s.IG_HAP_METIN, 40))
        self.assertLessEqual(s.hap_genisligi(metin, boyut, 30, 28) * (1 + s.IG_NABIZ_GENLIK), 1080 - 40)
        # dar sınırda önce kısa varyant/küçük yazı; her durumda sınıra sığar
        for maks in (800, 700, 600, 500):
            metin, boyut = s.hap_metni_sec(40, 30, 28, maks=maks)
            self.assertIn(metin, (s.IG_HAP_METIN, s.IG_HAP_METIN_KISA))
            self.assertLessEqual(s.hap_genisligi(metin, boyut, 30, 28), maks)
            if min(s.hap_genisligi(m, 40, 30, 28) for m in (s.IG_HAP_METIN, s.IG_HAP_METIN_KISA)) > maks:
                self.assertLess(boyut, 40)
        self.assertLess(s.hap_metni_sec(40, 30, 28, maks=500)[1], 40)

    def test_kucuk_hap_png(self):
        d = tempfile.mkdtemp()
        from PIL import Image
        yol = s.kucuk_hap(os.path.join(d, "hap.png"))
        im = Image.open(yol)
        self.assertEqual(im.height, s.IG_HAP_YUKSEKLIK + 8)
        self.assertLessEqual(im.width - 8, s.IG_HAP_MAKS_GEN)

    def test_iki_satir_cagri_sigar_ve_bantta(self):
        from PIL import Image
        self.assertGreater(s.IG_CAGRI2_Y, 1500)
        self.assertLess(s.IG_CAGRI2_Y + s.IG_CAGRI2_YUKSEKLIK + 8, 1920 - 200)
        for k in s.kavramlar() + ({"slug": "x", "ad": "Çok uzun bir kavram adı örneği burada", "aciklama": "."},):
            hap = s.cagri_iki_satir(k)
            self.assertLessEqual(hap.width - 8, s.IG_CAGRI2_MAKS_GEN, k["ad"])
            ikonlu = s.cagri_iki_satir(k, ikon=Image.new("RGBA", (64, 64), (255, 0, 0, 255)))
            self.assertLessEqual(ikonlu.width - 8, s.IG_CAGRI2_MAKS_GEN, k["ad"])
        self.assertEqual(s.kavram_sorusu({"ad": "RSI"}), "Bugün: RSI nedir?")
        d = tempfile.mkdtemp()
        im = Image.open(s.cagri_katmani(os.path.join(d, "c.png"), kavram=s.kavramlar()[0]))
        self.assertEqual(im.size, (1080, 1920))
        kutu = im.getbbox()
        self.assertGreaterEqual(kutu[0], 40)
        self.assertLessEqual(kutu[2], 1040)
        self.assertGreaterEqual(kutu[1], s.IG_CAGRI2_Y)

    def test_eski_varyanta_gunun_kavrami_gider(self):
        cagri = {}

        def eski(girdi, cikti, calisma, kavram=None):
            cagri["kavram"] = kavram
            return cikti
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            s.ig_hikaye_uret(RAPOR, "v.mp4", "ig.mp4", tempfile.mkdtemp(), eski=eski, ortam={"IG_FRAGMAN": "kapali"})
        self.assertEqual(cagri["kavram"], s.gunun_kavrami("2026-10-08"))


if __name__ == "__main__":
    unittest.main()
