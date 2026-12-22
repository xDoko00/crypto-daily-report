# Günaydın Kripto: Claude Code kurulum ve geliştirme rehberi

Her sabah 08:00'de (TSİ) Telegram kanalına kripto raporu gönderen bot. Depoyu açan kişi çoğunlukla teknik olmayan yeni bir kullanıcıdır: Türkçe, sabırlı, adım adım ilerle; yapabildiğin her şeyi sen yap, ona yalnız kendi hesabına giriş gerektiren adımları bırak.

## Nasıl çalışır
Zamanlama GitHub Actions'tadır, bilgisayar kapalıyken de çalışır. `report.py` sırası:
1. Sabit veriler: CoinGecko + Alternative.me ücretsiz API'leri (fiyat, dominans, Fear & Greed).
2. Haber ve analiz: headless `claude -p` web aramasıyla şemalı JSON üretir. Anthropic API anahtarı yok; abonelik `CLAUDE_CODE_OAUTH_TOKEN` ile kullanılır.
3. Kanonik rapor: ikisi `sema.py`'de birleşip doğrulanır, `reports/latest.json` ve `reports/YYYY/MM/` altına yazılır. Web sitesi bunu okur.
4. Gönderim: `render.py` aynı JSON'dan Telegram HTML'i, kart verisini ve sesli özet metnini üretir; mesaj 4096 karakterde bölünür.

Bozma: sayısal piyasa verisi yalnız API'den gelir, model dokunmaz; her gündem maddesinde kaynak URL'i zorunludur (ikisini de `sema.py` zorlar). Yeni alan sırası: şema → prompt → `render.py` → `test_report.py`'ye test.

## Kurulum
Kısa yol: `python setup.py` sihirbazı 1-6. adımların çoğunu (chat_id bulma, test, `.env`, GitHub) yapar; kullanıcı takılırsa bunu öner.

1. **Bot:** kullanıcı Telegram'da @BotFather → `/newbot` → isim → token'ı sana verir. `getMe` ile doğrula.
2. **Kanal ve chat_id:** kullanıcı kanalı/grubu açar, botu mesaj gönderme yetkili admin yapar, kanala bir mesaj atar ve bota `/start` yazar. `https://api.telegram.org/bot<TOKEN>/getUpdates` çıktısından kanal id'sini (channel/supergroup) ve admin id'sini (private) sen çıkar, kullanıcıya JSON okutma. İkisine de `sendMessage` ile test at. Liste boşsa mesaj bot admin olmadan önce atılmıştır: yeni mesaj attır.
3. **Claude token:** kullanıcı kendi terminalinde `claude setup-token` çalıştırır (tarayıcı girişi, sen yapamazsın), `sk-ant-oat...` token'ını sana verir. Bulutta oturum olmadığı için şart.
4. **`.env`:** `.env.example`'dan dört değer: `CLAUDE_CODE_OAUTH_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ADMIN_CHAT_ID`.
5. **Yerel test:** `pip install -r requirements.txt`, sonra `python report.py --test`. Rapor kanala değil admin'e gider.
6. **GitHub:**
   - `gh` yoksa kur (Windows: `winget install --id GitHub.cli`).
   - `gh auth login`; uzak ya da ekransız makinede `gh auth login --hostname github.com --git-protocol https --web`, çıkan tek kullanımlık kodu ve `https://github.com/login/device` adresini kullanıcıya ver.
   - Workflow dosyası push edileceği için `workflow` scope gerekir: `gh auth refresh --hostname github.com --scopes workflow`.
   - `gh auth setup-git` (yoksa push kimlik sorup takılır).
   - Commit → `gh repo create <ad> --private --source=. --push`.
   - Dört secret: `gh secret set <AD> --body "<deger>"`.
7. **Bulut testi:** `gh workflow run daily-report.yml -f mode=test`, `gh run watch <id> --exit-status`. Yeşilse kurulum tamam: "her sabah 08:00'de hazır".

## Kurallar
- Gizli anahtar koda ya da commit'e girmez; yalnız `.env` (gitignore'da) ve GitHub Secrets.
- Depoyu herkese açmak gibi geri dönüşü zor işler kullanıcı onayı ister.
- Token'lar sohbete girdiyse kurulum sonunda yenilemeyi öner (BotFather `/revoke`, `claude setup-token`).
- Windows'ta `subprocess` claude'u `claude.cmd` ile çağırmalı; `report.py` bunu zaten yapar.
