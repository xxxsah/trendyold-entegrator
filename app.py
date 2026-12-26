"""ŞahEntegre - E-Ticaret Yönetim Paneli (düzeltilmiş sürüm)

Çalıştırma:  streamlit run app.py
Gizli bilgiler için öncelik sırası: ortam değişkeni > st.secrets > ayarlar.json
Önerilen: APP_PASSWORD ortam değişkenini mutlaka tanımlayın.
"""
import base64
import gzip
import zlib
import hashlib
import hmac
import html
import ipaddress
import copy
import json
import math
import os
import sys
import re
import socket
import sqlite3
import threading
import time
import urllib.parse
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree.ElementTree import ParseError

try:  # Güvenli XML ayrıştırıcı (billion-laughs vb. saldırılara karşı)
    from defusedxml import ElementTree as ET
except ImportError:  # pragma: no cover
    import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import requests
import streamlit as st


@st.cache_resource
def _kalici_depo():
    """Streamlit her etkileşimde bu dosyayı BAŞTAN çalıştırır; modül düzeyindeki sözlük/kilitler her seferinde sıfırlanır.
    Önbellekler, kilitler ve arka plan sonuçları burada tutulur: tüm oturumlar ve arka plan iş parçacıkları aynı nesneleri görür."""
    return {}


def _P(ad, uret):
    d = _kalici_depo()
    if ad not in d:
        d[ad] = uret()
    return d[ad]


st.set_page_config(
    page_title="ŞahEntegre - E-Ticaret Yönetim Paneli", page_icon="👑", layout="wide"
)

BASE = Path(__file__).parent
VERI_KLASORU = Path(os.environ.get("SAHENTEGRE_VERI", BASE))
DB_DOSYA = VERI_KLASORU / "metentegre.db"
AYAR_DOSYA = VERI_KLASORU / "ayarlar.json"
KILIT = _P("KILIT", threading.Lock)
SENKRON_KILIDI = _P("SENKRON_KILIDI", threading.Lock)
MAKS_XML_BOYUT = 300 * 1024 * 1024
OTURUM_SURESI = 12 * 3600

ayarlar = {}  # main() içinde her çalışmada diskten yüklenir

KIMLIK_ALANLARI = [
    "trendruum_key", "trendruum_secret", "trendruum_brand", "trendruum_category",
    "trendyol_seller_id", "trendyol_key", "trendyol_secret",
    "hb_merchant_id", "hb_user", "hb_pass",
    "idefix_satici_id", "idefix_token", "idefix_secret",
    "n11_key", "n11_secret",
    "cicek_key", "ptt_key", "ptt_token",
    "pazarama_key", "pazarama_secret",
    "telegram_token", "telegram_chat",
]

VARSAYILAN = {
    "tedarikciler": {},
    "kimlik": {},
    "kategori_eslesme": {},
    "kritik_esik": 0,
    "stok_ust_sinir": 0,
    "senkron_saat": 6,
    "senkron_dk": 10,
    "stok_guvenlik_payi": 0,
    "pazar_stok_tavani": 0,
    "acil_durdur": False,
    "oto_senkron": True,
    "tr_oto_guncelle": False,
    "ty_oto_guncelle": False,
    "hb_oto_guncelle": False,
    "n11_oto_guncelle": False,
    "idefix_oto_guncelle": False,
    "ptt_oto_guncelle": False,
    "pazarama_oto_guncelle": False,
    "pazar_ayarlari": {},
    "fiyat_sistemi": {},
    "zarar_korumasi": True,
    "kara_liste": "",
    "stok_sifir": {},
    "fiyat_sabit": {},
    "son_yedek": "",
    "ptt_takip": [],
}

PAZAR = {
    "hb": {"ad": "Hepsiburada", "renk": "#ff6000", "ikon": "🛍️", "pastel": "#fff3ed"},
    "trendyol": {"ad": "Trendyol", "renk": "#f27a1a", "ikon": "🧡", "pastel": "#fff4ec"},
    "n11": {"ad": "N11", "renk": "#5015ff", "ikon": "🔴", "pastel": "#f0ebff"},
    "idefix": {"ad": "İdefix", "renk": "#00a651", "ikon": "📚", "pastel": "#e6f9ed"},
    "ptt": {"ad": "PTT AVM", "renk": "#ffcd00", "ikon": "📦", "pastel": "#fffde6"},
    "trendruum": {"ad": "Trendruum", "renk": "#8b5cf6", "ikon": "🛒", "pastel": "#f5f3ff"},
    "pazarama": {"ad": "Pazarama", "renk": "#0ea5e9", "ikon": "🟦", "pastel": "#e8f6fd"},
}
PAZAR_AD = {k: v["ad"] for k, v in PAZAR.items()}

OTO_ANAHTAR = (
    ("Trendruum", "tr_oto_guncelle", "trendruum"),
    ("Trendyol", "ty_oto_guncelle", "trendyol"),
    ("Hepsiburada", "hb_oto_guncelle", "hb"),
    ("N11", "n11_oto_guncelle", "n11"),
    ("İdefix", "idefix_oto_guncelle", "idefix"),
    ("PTT AVM", "ptt_oto_guncelle", "ptt"),
    ("Pazarama", "pazarama_oto_guncelle", "pazarama"),
)
OTO_BAYRAK = {pid: anahtar for _, anahtar, pid in OTO_ANAHTAR}

PAZAR_KIMLIK = {
    "hb": [("Merchant ID", "hb_merchant_id", False), ("API Kullanıcı Adı", "hb_user", False), ("Servis Anahtarı", "hb_pass", True)],
    "trendyol": [("Satıcı ID", "trendyol_seller_id", False), ("API Key", "trendyol_key", True), ("API Secret", "trendyol_secret", True)],
    "n11": [("App Key", "n11_key", True), ("App Secret", "n11_secret", True)],
    "idefix": [("Satıcı ID", "idefix_satici_id", False), ("API Key", "idefix_token", True), ("API Secret", "idefix_secret", True)],
    "ptt": [("API Key (Shop ID)", "ptt_key", False), ("Access Token", "ptt_token", True)],
    "trendruum": [("Client ID", "trendruum_key", True), ("API Secret", "trendruum_secret", True)],
    "pazarama": [("API Key (Client ID)", "pazarama_key", True), ("API Secret", "pazarama_secret", True)],
}
GEREKLI_KIMLIK = {pid: [a for _, a, _ in alanlar] for pid, alanlar in PAZAR_KIMLIK.items()}


# --------------------------------------------------------------------------
# Ayarlar
# --------------------------------------------------------------------------
class AyarSozluk(dict):
    """ayar_oku() sonucu. Okunduğu andaki hali (_taban) saklanır; ayar_yaz yalnızca BU nesnede gerçekten değişen anahtarları yazar,
    böylece uzun süren/eski bir oturum, kullanıcının o sırada kaydettiği diğer ayarları (acil durdur, fiyat sistemi vb.) ezemez."""
    _taban = None


def ayar_oku():
    veri = _ayar_oku_ham()
    sonuc = AyarSozluk(veri)
    try:
        sonuc._taban = copy.deepcopy(dict(veri))
    except Exception:
        sonuc._taban = None
    return sonuc


def _ayar_oku_ham():
    veri = {}
    if AYAR_DOSYA.exists():
        try:
            veri = json.loads(AYAR_DOSYA.read_text(encoding="utf-8"))
            if not isinstance(veri, dict):
                raise ValueError("ayarlar.json bir nesne olmalı")
        except Exception:
            # Bozuk dosyayı SESSİZCE ezme: önce yedekle.
            try:
                yedek = AYAR_DOSYA.with_name(f"ayarlar.bozuk-{int(time.time())}.json")
                AYAR_DOSYA.replace(yedek)
            except Exception:
                pass
            veri = {}
    if "tedarikciler" not in veri:
        veri["tedarikciler"] = {
            k: v for k, v in veri.items() if isinstance(v, dict) and "link" in v
        }
    for k, v in VARSAYILAN.items():
        veri.setdefault(k, json.loads(json.dumps(v)))
    if not veri.get("senkron_dk_v1"):  # tek seferlik: 6 saatlik aralik yerine 10 dakika
        veri["senkron_dk"] = 10
        veri["senkron_dk_v1"] = True
    if not veri.get("stok_sinirsiz_v1"):  # tek seferlik: eski 50'lik stok sınırı kalktı (0 = sınırsız)
        veri["stok_ust_sinir"] = 0
        veri["stok_sinirsiz_v1"] = True
    if not isinstance(veri.get("kimlik"), dict):
        veri["kimlik"] = {}
    for k in KIMLIK_ALANLARI:  # eski düz yapıdan göç
        if k in veri and isinstance(veri[k], str):
            veri["kimlik"].setdefault(k, veri.pop(k))
    if not veri.get("fiyat_sistemi"):  # ayar dosyası bir şekilde eski haline döndüyse son kaydedilen fiyat sistemini geri getir
        yedek = kv_oku("fiyat_sistemi_yedek")
        if isinstance(yedek, dict) and yedek:
            veri["fiyat_sistemi"] = yedek
    return veri


def _yedek_anahtar(parola, tuz):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    kdf = Scrypt(salt=tuz, length=32, n=2 ** 15, r=8, p=1)
    return base64.urlsafe_b64encode(kdf.derive(parola.encode("utf-8")))


def yedek_sifrele(veri, parola):
    """Ayarları (API anahtarları dahil) parolayla şifreler. Dönüş: JSON baytları."""
    from cryptography.fernet import Fernet
    tuz = os.urandom(16)
    import zlib
    jeton = Fernet(_yedek_anahtar(parola, tuz)).encrypt(zlib.compress(json.dumps(veri, ensure_ascii=False).encode("utf-8"), 9))
    zarf = {"sahentegre_yedek": 1, "tuz": base64.b64encode(tuz).decode(), "veri": jeton.decode(), "z": 1}  # z=1: sıkıştırılmış (60 bin ürünlük eşleşmeler büyük)
    return json.dumps(zarf).encode("utf-8")


def yedek_coz(ham, parola):
    from cryptography.fernet import Fernet, InvalidToken
    zarf = json.loads(ham.decode("utf-8"))
    try:
        tuz = base64.b64decode(zarf["tuz"])
        ham_ = Fernet(_yedek_anahtar(parola, tuz)).decrypt(zarf["veri"].encode())
        if zarf.get("z"):
            import zlib
            ham_ = zlib.decompress(ham_)
        return json.loads(ham_.decode("utf-8"))
    except InvalidToken:
        raise ValueError("Yedek parolası hatalı ya da dosya bozulmuş.")


_BULUT_KILIT = _P("_BULUT_KILIT", threading.Lock)
_BULUT_SON = [0.0]
_BULUT_DURUM = _P("_BULUT_DURUM", lambda: {"zaman": "", "ok": None, "kod": None, "kb": 0, "hata": "", "kv": 0})
_BULUT_DOSYA = "sahentegre_otomatik_yedek.json"


def bulut_yedek_ayari():
    """Otomatik bulut yedeği için gizli bilgiler: YEDEK_GITHUB_TOKEN (gist yetkili), YEDEK_GIST_ID (ÖZEL gist), YEDEK_PAROLA.
    Ortam değişkeni ya da Streamlit Secrets'tan okunur. Üçü de yoksa None."""
    def al(ad):
        v = os.environ.get(ad)
        if v and v.strip():
            return v.strip()
        try:
            if ad in st.secrets and str(st.secrets[ad]).strip():
                return str(st.secrets[ad]).strip()
        except Exception:
            pass
        return ""
    t, g, p = al("YEDEK_GITHUB_TOKEN"), al("YEDEK_GIST_ID"), al("YEDEK_PAROLA")
    return (t, g, p) if (t and g and p) else None


def _yerel_ayar_bos():
    """ayarlar.json yok ya da içinde ne tedarikçi ne API kimliği var (sunucu sıfırlanmış)."""
    try:
        if not AYAR_DOSYA.exists():
            return True
        v = json.loads(AYAR_DOSYA.read_text(encoding="utf-8"))
        return not (v.get("tedarikciler") or any((v.get("kimlik") or {}).values()))
    except Exception:
        return True


def bulut_yedek_gonder(zorla=False):
    """Ayarları ve durum_kv tablosunu parolayla şifreleyip özel gist'e yazar (en sık 30 sn'de bir). Hata olursa sessizce atlar."""
    cfg = bulut_yedek_ayari()
    if not cfg or _yerel_ayar_bos():  # boş/sıfırlanmış ayarla iyi yedeğin üzerine ASLA yazma
        if zorla:
            _BULUT_DURUM.update({"zaman": simdi_tr().strftime("%Y-%m-%d %H:%M"), "ok": False, "kod": None,
                                 "hata": ("Secrets eksik/okunamadı (YEDEK_GITHUB_TOKEN, YEDEK_GIST_ID, YEDEK_PAROLA)." if not cfg else
                                          "Bu sunucuda yerel ayarlar BOŞ (sunucu sıfırlanmış); iyi yedeğin üzerine yazmamak için gönderilmedi. Aşağıdaki geri yükleme düğmesini kullanın.")})
        return False
    with _BULUT_KILIT:
        if not zorla and time.time() - _BULUT_SON[0] < 30:
            return False
        _BULUT_SON[0] = time.time()
        try:
            token, gist, parola = cfg
            ayar_ham = json.loads(AYAR_DOSYA.read_text(encoding="utf-8"))
            with closing(baglan()) as c:
                kv = c.execute("SELECT anahtar, deger FROM durum_kv").fetchall()
            veri = {"ayarlar": ayar_ham, "kv": [[a, d] for a, d in kv], "zaman": simdi_tr().strftime("%Y-%m-%d %H:%M")}
            icerik = yedek_sifrele(veri, parola).decode("utf-8")
            r = requests.patch(f"https://api.github.com/gists/{gist}",
                               headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                               json={"files": {_BULUT_DOSYA: {"content": icerik}}}, timeout=60)
            _BULUT_DURUM.update({"zaman": simdi_tr().strftime("%Y-%m-%d %H:%M"), "ok": r.status_code == 200, "kod": r.status_code,
                                 "kb": len(icerik) // 1024, "kv": len(kv), "hata": "" if r.status_code == 200 else (r.text or "")[:200]})
            return r.status_code == 200
        except Exception as e:
            _BULUT_DURUM.update({"zaman": simdi_tr().strftime("%Y-%m-%d %H:%M"), "ok": False, "kod": None, "hata": str(e)[:200]})
            return False


def bulut_yedek_geri_yukle():
    """Yerel ayarlar boşsa son bulut yedeğini geri yükler. Dönüş: (başarılı_mı, mesaj)."""
    cfg = bulut_yedek_ayari()
    if not cfg:
        return False, "Bulut yedeği tanımlı değil."
    token, gist, parola = cfg
    try:
        r = requests.get(f"https://api.github.com/gists/{gist}", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code != 200:
            return False, f"Gist okunamadı (HTTP {r.status_code})."
        f = (r.json().get("files") or {}).get(_BULUT_DOSYA)
        if not f:
            return False, "Gist'te henüz yedek yok."
        ham = f.get("content") or ""
        if f.get("truncated") and f.get("raw_url"):
            ham = requests.get(f["raw_url"], headers={"Authorization": f"Bearer {token}"}, timeout=60).text
        veri = yedek_coz(ham.encode("utf-8"), parola)
        ayar = veri.get("ayarlar")
        if not isinstance(ayar, dict) or not (ayar.get("tedarikciler") or ayar.get("kimlik")):
            return False, "Yedek boş görünüyor, geri yüklenmedi."
        tmp = AYAR_DOSYA.with_name("ayarlar.geri.tmp")
        tmp.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(AYAR_DOSYA)
        with closing(baglan()) as c:
            for a, d in veri.get("kv") or []:
                c.execute("INSERT OR REPLACE INTO durum_kv (anahtar, deger) VALUES (?, ?)", (a, d))
            c.commit()
        return True, f"Ayarlar bulut yedeğinden geri yüklendi ({veri.get('zaman', '?')})."
    except Exception as e:
        return False, f"Geri yükleme hatası: {e}"


def tr_norm(t):
    """Türkçe-güvenli küçük harf (İ/I/ı sorunu: Python 'İ'.lower() noktalı birleşik karakter üretir)."""
    return str(t).replace("İ", "i").replace("I", "i").replace("ı", "i").lower()


def kara_liste_maskesi(ayar, df):
    """Kara listedeki kelimeleri içeren ürünler için True döner (ad / kategori / barkod)."""
    kelimeler = [tr_norm(k.strip()) for k in str(ayar.get("kara_liste", "") or "").splitlines() if k.strip()]
    if not kelimeler or df.empty:
        return pd.Series(False, index=df.index)
    metin = pd.Series("", index=df.index)
    for kol in ("urun_adi", "kategori", "barkod"):
        if kol in df.columns:
            metin = metin + " " + df[kol].astype(str).map(tr_norm)
    return metin.apply(lambda t: any(k in t for k in kelimeler))


def _ayar_birlestir(ayar):
    """Eski bir nesneyle yazılıyorsa: yalnızca bu nesnede DEĞİŞEN anahtarları diskteki güncel ayara uygular."""
    taban = getattr(ayar, "_taban", None)
    if not isinstance(taban, dict):
        return ayar
    guncel = _ayar_oku_ham()
    degisen = 0
    for k in set(ayar) | set(taban):
        yeni, eski = ayar.get(k, _YOK), taban.get(k, _YOK)
        if json.dumps(yeni, sort_keys=True, default=str) == json.dumps(eski, sort_keys=True, default=str):
            continue
        degisen += 1
        if yeni is _YOK:
            guncel.pop(k, None)
        else:
            guncel[k] = yeni
    if degisen == 0 and guncel is not None:
        pass
    sonuc = AyarSozluk(guncel)
    sonuc._taban = copy.deepcopy(dict(guncel))
    return sonuc


_YOK = object()


_AYAR_SURUM = _P("_AYAR_SURUM", lambda: [0])


def ayar_yaz(ayar):
    _AYAR_SURUM[0] += 1
    with KILIT:
        birlesik = _ayar_birlestir(ayar)
        if birlesik is not ayar:
            try:  # bellekteki nesneyi de güncel hale getir (sonraki yazmalar doğru tabandan başlasın)
                ayar.clear()
                ayar.update(birlesik)
                ayar._taban = birlesik._taban
            except Exception:
                pass
            ayar = birlesik
        tmp = AYAR_DOSYA.with_name(f"ayarlar.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)  # API anahtarları sadece sahibi tarafından okunabilsin
        except OSError:
            pass
        tmp.replace(AYAR_DOSYA)
    try:
        if bulut_yedek_ayari():
            threading.Thread(target=bulut_yedek_gonder, daemon=True).start()
    except Exception:
        pass


def ayar_kismi_yaz(degistir, ayar_bellek=None):
    """Arka plan/uzun işlemlerde ESKİ kalmış 'ayar' nesnesini tümüyle diske yazmak, kullanıcının o sırada kaydettiği ayarları (ör. fiyat sistemi) ezer.
    Bunun yerine diskteki güncel ayarı okur, yalnızca ilgili alanı değiştirir ve yazar."""
    taze = ayar_oku()
    degistir(taze)
    ayar_yaz(taze)
    if ayar_bellek is not None:
        degistir(ayar_bellek)


def kimlik(ayar, ad):
    env = os.environ.get(ad.upper())
    if env and str(env).strip():
        return str(env).strip()
    try:
        if ad.upper() in st.secrets and str(st.secrets[ad.upper()]).strip():
            return str(st.secrets[ad.upper()]).strip()
    except Exception:
        pass
    val = (ayar.get("kimlik") or {}).get(ad, "")
    return str(val).strip() if val else ""


def pa_al(ayar, pid):
    """Pazar yeri ayar sözlüğü (yoksa oluşturur)."""
    return ayar.setdefault("pazar_ayarlari", {}).setdefault(pid, {})


def pazar_bagli(ayar, pid):
    gerek = GEREKLI_KIMLIK.get(pid)
    return bool(gerek) and all(kimlik(ayar, k) for k in gerek)


# --------------------------------------------------------------------------
# Veritabanı
# --------------------------------------------------------------------------
_WAL_HAZIR = _P("_WAL_HAZIR", lambda: {"yol": None})


def baglan():
    """Her çağrıda yeni, bağımsız bir bağlantı (iç içe kullanımda biri diğerinin yarım işlemini geri almasın; uzun ömürlü bağlantı WAL'ı şişirmesin).
    WAL ayarı veritabanı dosyasında kalıcıdır; yalnızca süreç başına bir kez yapılır (her seferinde yapmak yavaş diskte pahalıydı)."""
    yol = str(DB_DOSYA)
    conn = sqlite3.connect(yol, timeout=30)
    if _WAL_HAZIR["yol"] != yol:
        conn.execute("PRAGMA journal_mode=WAL")
        _WAL_HAZIR["yol"] = yol
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


_DB_HAZIR = _P("_DB_HAZIR", lambda: {"ok": False})


def db_olustur():
    if _DB_HAZIR["ok"] and _DB_HAZIR.get("v") == 96 and DB_DOSYA.exists():  # şema sürümü: yeni tablolar çalışan sürece de eklensin
        return
    _DB_HAZIR["ok"] = True
    _DB_HAZIR["v"] = 96
    with closing(baglan()) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS urunler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gorsel TEXT, tedarikci TEXT, barkod TEXT, urun_adi TEXT, stok INTEGER,
            alis_fiyati REAL, satis_fiyati REAL, kategori TEXT)""")
        for _kol in ("grup", "beden", "renk"):  # varyant gruplama için (eski veritabanlarına eklenir)
            try:
                c.execute(f"ALTER TABLE urunler ADD COLUMN {_kol} TEXT")
            except Exception:
                pass
        c.execute("""CREATE TABLE IF NOT EXISTS urun_aciklama (
            tedarikci TEXT, barkod TEXT, metin TEXT, PRIMARY KEY (tedarikci, barkod))""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_acik_barkod ON urun_aciklama(barkod)")
        c.execute("""CREATE TABLE IF NOT EXISTS urun_gorsel (
            tedarikci TEXT, barkod TEXT, urller TEXT, PRIMARY KEY (tedarikci, barkod))""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_gorsel_barkod ON urun_gorsel(barkod)")
        c.execute("""CREATE TABLE IF NOT EXISTS senkron_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, zaman TEXT, tedarikci TEXT, durum TEXT, mesaj TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS ix_urun ON urunler(tedarikci, barkod)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_urun_barkod ON urunler(barkod)")
        c.execute("""CREATE TABLE IF NOT EXISTS pazar_durum (
            pazar TEXT, barkod TEXT, durum TEXT, zaman TEXT, PRIMARY KEY (pazar, barkod))""")
        c.execute("""CREATE TABLE IF NOT EXISTS pazar_son (
            pazar TEXT, barkod TEXT, stok INTEGER, fiyat REAL, zaman TEXT, PRIMARY KEY (pazar, barkod))""")
        c.execute("""CREATE TABLE IF NOT EXISTS stok_yedek (
            tedarikci TEXT, barkod TEXT, stok INTEGER, zaman TEXT, PRIMARY KEY (tedarikci, barkod))""")
        c.execute("""CREATE TABLE IF NOT EXISTS senkron_ozet (
            id INTEGER PRIMARY KEY AUTOINCREMENT, zaman TEXT, tedarikci TEXT, urun INTEGER, stoklu INTEGER,
            toplam_stok INTEGER, ornek TEXT, sonuc TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS durum_kv (anahtar TEXT PRIMARY KEY, deger TEXT)""")
        # ürün tablosunun sürüm sayacı: yalnızca 'urunler' değişince artar (gönderim kayıtları/günlük yazılınca ürünler baştan okunmasın)
        c.execute("CREATE TABLE IF NOT EXISTS urun_surum (id INTEGER PRIMARY KEY, v INTEGER)")
        c.execute("INSERT OR IGNORE INTO urun_surum (id, v) VALUES (1, 0)")
        for _tr, _ev in (("tr_urun_i", "INSERT"), ("tr_urun_u", "UPDATE"), ("tr_urun_d", "DELETE")):
            c.execute(f"CREATE TRIGGER IF NOT EXISTS {_tr} AFTER {_ev} ON urunler BEGIN UPDATE urun_surum SET v = v + 1 WHERE id = 1; END")
        c.execute("""CREATE TABLE IF NOT EXISTS siparis_goruldu (
            pazar TEXT, siparis TEXT, zaman TEXT, PRIMARY KEY (pazar, siparis))""")
        c.commit()


def log_yaz(tedarikci, durum, mesaj=""):
    with closing(baglan()) as c:
        c.execute(
            "INSERT INTO senkron_log (zaman, tedarikci, durum, mesaj) VALUES (?,?,?,?)",
            (simdi_tr().strftime("%Y-%m-%d %H:%M:%S"), tedarikci, durum, str(mesaj)[:500]),
        )
        c.execute("DELETE FROM senkron_log WHERE id <= (SELECT MAX(id) FROM senkron_log) - 3000")
        c.commit()


def stok_sifir_kume(ayar):
    return {str(b) for b in (ayar.get("stok_sifir") or {})}


def stok_sifir_maskesi(ayar, df):
    """Elle 'stoku sifir' yapilmis (kilitli) barkodlar icin True doner."""
    if df.empty or "barkod" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["barkod"].astype(str).isin(stok_sifir_kume(ayar))


def sifir_ayrinti_al(barkodlar):
    """Sıfırlanacak ürünlerin ad / eski stok bilgisi (sonuç kartı için). [(barkod, ad, eski_stok, tedarikci)]"""
    bk = sorted({str(b).strip() for b in barkodlar if str(b).strip()})
    cikti = []
    try:
        with closing(baglan()) as c:
            for i in range(0, len(bk), 500):
                parca = bk[i:i + 500]
                for r in c.execute(f"SELECT barkod, urun_adi, stok, tedarikci FROM urunler WHERE barkod IN ({','.join('?' * len(parca))})", parca):
                    cikti.append((str(r[0]), str(r[1] or ""), _i(r[2]), str(r[3] or "")))
    except Exception:
        pass
    bulunan = {x[0] for x in cikti}
    cikti += [(b, "(sistemde kayıt yok)", 0, "") for b in bk if b not in bulunan]
    return cikti


def sifir_sonuc_kart(ayrinti, pazar_sonuc, baslik="Stok sıfırlama tamamlandı", en_fazla=300):
    """Renkli sonuç kartı: kaç ürün, hangi ürünler, pazar yeri sonuçları."""
    import html as _h
    n = len(ayrinti)
    satirlar = []
    for b, ad, eski, ted in ayrinti[:en_fazla]:
        satirlar.append(
            f'<div style="padding:3px 0;border-bottom:1px solid rgba(128,128,128,.18)">'
            f'<span style="color:#16a34a">✅</span> <b style="color:#2563eb">{_h.escape(b)}</b> '
            f'<span style="color:#7c3aed">{_h.escape(ad[:80])}</span> '
            f'<span style="color:#d97706">(eski stok: {eski})</span> '
            f'<span style="color:#16a34a;font-weight:600">→ stok 0</span></div>')
    ek = f'<div style="color:#888;padding-top:4px">… ve {n - en_fazla:,} ürün daha</div>' if n > en_fazla else ""
    pz = ""
    for ad_p, ok_p, h_p in pazar_sonuc or []:
        renk = "#dc2626" if h_p else "#16a34a"
        pz += (f'<div style="color:{renk};font-weight:600">{"❌" if h_p else "📤"} {_h.escape(str(ad_p))}: '
               f'{ok_p} gönderildi' + (f", hata: {_h.escape(str(h_p))[:200]}" if h_p else "") + "</div>")
    st.markdown(
        f'<div style="border:1px solid rgba(128,128,128,.35);border-radius:10px;padding:12px 16px;max-height:420px;overflow:auto">'
        f'<div style="font-size:1.1rem;font-weight:700;color:#0ea5e9">🎯 {_h.escape(baslik)} — '
        f'<span style="color:#16a34a">{n:,} ürün</span> stok 0 yapıldı ve kilitlendi</div>'
        f'<div style="margin:6px 0 8px 0">{pz}</div>{"".join(satirlar)}{ek}</div>', unsafe_allow_html=True)


def stok_sifirla(ayar, barkodlar, pazarlara_gonder=True, pazarlar=None):
    """Barkodlari kilitler, veritabaninda stogu 0 yapar ve istenirse bagli pazar yerlerine hemen gonderir.
    Donus: [(pazar_adi, ok, hata_ya_da_mesaj), ...]"""
    barkodlar = sorted({str(b).strip() for b in barkodlar if str(b).strip()})
    if not barkodlar:
        return []
    z = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
    kilit = ayar.setdefault("stok_sifir", {})
    for b in barkodlar:
        kilit[b] = z
    ayar_yaz(ayar)
    with closing(baglan()) as c:
        for i in range(0, len(barkodlar), 500):
            parca = barkodlar[i:i + 500]
            c.execute(f"UPDATE urunler SET stok = 0 WHERE barkod IN ({','.join('?' * len(parca))})", parca)
        c.commit()
    sonuc = []
    if pazarlara_gonder:
        df = urunleri_oku()
        df = df[df["barkod"].isin(barkodlar)].drop_duplicates("barkod").reset_index(drop=True)
        for pid in (pazarlar or GUNCELLEYICI):
            if not pazar_bagli(ayar, pid):
                continue
            try:
                ok, hata, _ = pazara_gonder(ayar, pid, df)
                sonuc.append((PAZAR_AD.get(pid, pid), ok, hata))
            except Exception as e:
                sonuc.append((PAZAR_AD.get(pid, pid), 0, str(e)))
    log_yaz("Sistem", "OK", f"{len(barkodlar)} ürünün stoğu elle sıfırlandı (kilitlendi).")
    return sonuc


def stok_kilidi_kaldir(ayar, barkodlar):
    kilit = ayar.setdefault("stok_sifir", {})
    n = 0
    for b in barkodlar:
        if kilit.pop(str(b), None) is not None:
            n += 1
    ayar_yaz(ayar)
    return n


def pazar_isaretle(pazar, ok_list, hata_list):
    z = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
    rows = [(pazar, str(b), "ok", z) for b in ok_list] + [
        (pazar, str(b), "hata", z) for b in hata_list
    ]
    if not rows:
        return
    with closing(baglan()) as c:
        c.executemany(
            "INSERT OR REPLACE INTO pazar_durum (pazar, barkod, durum, zaman) VALUES (?,?,?,?)",
            rows,
        )
        c.commit()


_URUN_ONB = _P("_URUN_ONB", lambda: {"imza": None, "df": None})
_URUN_KILIT = _P("_URUN_KILIT", threading.Lock)


def _urun_imzasi():
    """Veritabanı dosyasının (ve WAL'ının) değişim imzası: ürün tablosu değişmediyse yeniden okunmaz."""
    try:
        a = os.stat(DB_DOSYA)
        try:
            w = os.stat(str(DB_DOSYA) + "-wal")
            wi = (w.st_mtime_ns, w.st_size)
        except OSError:
            wi = (0, 0)
        return (a.st_mtime_ns, a.st_size, wi)
    except OSError:
        return None


def _urun_tablo_imzasi():
    """Yalnızca ürün tablosundaki değişimi izleyen imza (tetikleyiciyle artan sayaç). Pazara gönderim kayıtları, günlük ve ayar
    yazımları veritabanı dosyasını sürekli değiştirdiği için dosya imzası ürünleri her sayfada baştan okutuyordu."""
    try:
        with closing(baglan()) as c:
            r = c.execute("SELECT v FROM urun_surum WHERE id = 1").fetchone()
        if r is not None:
            return ("v", int(r[0]), os.stat(DB_DOSYA).st_ino)
    except Exception:
        pass
    return _urun_imzasi()


def urunleri_oku():
    """Ürün tablosunu okur. Her sayfa geçişinde 65 bin satırı baştan okumamak için dosya imzasına göre önbellekler;
    çağıran her seferinde KOPYA alır (kendi üzerinde değişiklik yapabilir)."""
    imza = _urun_tablo_imzasi()
    with _URUN_KILIT:
        if imza is not None and _URUN_ONB["imza"] == imza and _URUN_ONB["df"] is not None:
            return _URUN_ONB["df"].copy()
    with closing(baglan()) as c:
        df = pd.read_sql("SELECT * FROM urunler", c)
    if not df.empty:
        df["barkod"] = df["barkod"].astype(str)
        df["stok"] = pd.to_numeric(df["stok"], errors="coerce").fillna(0).astype(int)
        for _k in ("grup", "beden", "renk"):
            df[_k] = df[_k].fillna("").astype(str) if _k in df.columns else ""
    with _URUN_KILIT:
        _URUN_ONB["imza"], _URUN_ONB["df"] = imza, df
    return df.copy()


# --------------------------------------------------------------------------
# HTTP / XML
# --------------------------------------------------------------------------
ARKA_AD = "sahentegre-arka"
ARKA_FREN = _P("_ARKA_FREN", lambda: {"dur_zaman": 0.0})


def arka_fren_acik():
    """Kullanıcı 'arka plan işlerini durdur'a bastıysa (60 dk boyunca) arka plandaki gönderim/senkron isteklerini engeller."""
    return time.time() - ARKA_FREN.get("dur_zaman", 0.0) < 3600


def http(method, url, tries=4, **kw):
    if threading.current_thread().name == ARKA_AD and arka_fren_acik():
        raise RuntimeError("Arka plan işleri kullanıcı tarafından durduruldu (60 dk).")
    kw.setdefault("timeout", 60)
    son = None
    for i in range(tries):
        try:
            r = requests.request(method, url, **kw)
        except requests.RequestException as e:
            son = e
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            son = r
            if i < tries - 1:
                time.sleep(2 * (i + 1))
            continue
        return r
    if isinstance(son, requests.Response):
        return son
    raise RuntimeError(f"Bağlantı kurulamadı: {son}")


def _hata_metinleri(x, cikti, derinlik=0):
    if derinlik > 4 or len(cikti) >= 8:
        return
    if isinstance(x, str):
        if x.strip():
            cikti.append(x.strip())
    elif isinstance(x, list):
        for y in x:
            _hata_metinleri(y, cikti, derinlik + 1)
    elif isinstance(x, dict):
        for y in x.values():
            _hata_metinleri(y, cikti, derinlik + 1)


def yanit_ozet(r):
    """Yaniti okunur ozet yapar: JSON ise mesaj + hata metinleri (Turkce karakterler cozulur)."""
    ham = (r.text or "").strip().replace("\n", " ")
    try:
        j = r.json()
    except Exception:
        j = None
    if isinstance(j, dict):
        parcalar = []
        meta = j.get("meta") if isinstance(j.get("meta"), dict) else {}
        for m in (meta.get("message"), j.get("message")):
            if isinstance(m, str) and m.strip() and m.strip() not in parcalar:
                parcalar.append(m.strip())
        _hata_metinleri(j.get("errors") or j.get("error"), parcalar)
        if parcalar:
            return f"HTTP {r.status_code} " + " | ".join(parcalar)[:700]
    return f"HTTP {r.status_code} {ham[:300]}".strip()


def kod_goster(yer, metin):
    """Uzun log satirlarini kaydirmadan okunsun diye satir kaydirmali gosterir."""
    try:
        yer.code(metin, wrap_lines=True)
    except TypeError:
        yer.code(metin)


def etiket(tag):
    return tag.split("}", 1)[-1]


def url_guvenli(url):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Yalnızca http/https bağlantıları desteklenir.")
    if os.environ.get("XML_OZEL_AG_IZNI") == "1":
        return
    port = p.port or (443 if p.scheme == "https" else 80)
    try:
        bilgiler = socket.getaddrinfo(p.hostname, port)
    except socket.gaierror as e:
        raise ValueError(f"Adres çözümlenemedi: {p.hostname}") from e
    for b in bilgiler:
        ip = ipaddress.ip_address(b[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("Yerel/özel ağ adreslerine erişime izin verilmiyor.")


def indir(url, okuma_sn=300, deneme=2):
    url = (url or "").strip()
    url_guvenli(url)
    basliklar = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Accept": "application/xml,text/xml,*/*",
    }
    son_hata = None
    for i in range(max(1, deneme)):
        parcalar, boyut = [], 0
        try:
            with requests.get(url, headers=basliklar, timeout=(20, max(30, float(okuma_sn))), stream=True) as r:
                r.raise_for_status()
                url_guvenli(r.url)  # yönlendirme sonrası adresi de doğrula
                for p in r.iter_content(1024 * 1024):
                    boyut += len(p)
                    if boyut > MAKS_XML_BOYUT:
                        raise ValueError("XML dosyası çok büyük (300 MB üstü).")
                    parcalar.append(p)
            veri = b"".join(parcalar)
            if veri[:2] == b"\x1f\x8b":
                d_ = zlib.decompressobj(16 + zlib.MAX_WBITS)  # sınırlı açma: sıkıştırılmış dev dosya belleği şişirmesin
                veri = d_.decompress(veri, MAKS_XML_BOYUT)
                if d_.unconsumed_tail:
                    raise ValueError("Sıkıştırılmış XML açıldığında çok büyük (300 MB üstü).")
            return veri
        except (requests.Timeout, requests.ConnectionError) as e:
            son_hata = e
            if i < deneme - 1:
                time.sleep(5)
    raise RuntimeError(
        f"Sunucu {int(okuma_sn)} sn içinde yanıt vermedi ({deneme} deneme). "
        "Tedarikçi sitesi yavaş olabilir ya da bu sunucunun IP'sini engelliyor olabilir."
    ) from son_hata


def ekle(sozluk, anahtar, deger):
    if anahtar in sozluk and deger:
        sozluk[anahtar] = (sozluk[anahtar] + "|" + deger) if sozluk[anahtar] else deger
    elif anahtar not in sozluk:
        sozluk[anahtar] = deger


def duzlestir(el, onek="", cikti=None):
    if cikti is None:
        cikti = {}
    for ad, deger in el.attrib.items():
        ekle(cikti, f"{onek}@{ad}", deger)
    for cocuk in el:
        yol = f"{onek}{etiket(cocuk.tag)}"
        if len(cocuk) == 0:
            ekle(cikti, yol, (cocuk.text or "").strip())
            for ad, deger in cocuk.attrib.items():
                ekle(cikti, f"{yol}@{ad}", deger)
        else:
            duzlestir(cocuk, yol + ".", cikti)
    return cikti


def urun_dugumu_bul(kok):
    ebeveyn = {c: p for p in kok.iter() for c in p}
    sayac = Counter(etiket(e.tag) for e in kok.iter() if len(e) > 0)
    adaylar = {t for t, n in sayac.items() if n >= 2 and t != etiket(kok.tag)}

    def ic_icede(el):
        p = ebeveyn.get(el)
        while p is not None:
            if etiket(p.tag) in adaylar:
                return True
            p = ebeveyn.get(p)
        return False

    dis = {etiket(e.tag) for e in kok.iter() if etiket(e.tag) in adaylar and not ic_icede(e)}
    if not dis:
        return None

    def puan(tag):
        ornek = next(e for e in kok.iter() if etiket(e.tag) == tag)
        return sayac[tag] * len(list(ornek.iter()))

    return max(dis, key=puan)


def xml_oku(veri):
    try:
        kok = ET.fromstring(veri)
    except ParseError:
        ilk = veri[:200].decode("utf-8", "replace")
        raise ValueError(f"Geçerli XML değil. Gelen içerik: {ilk}")
    tag = urun_dugumu_bul(kok)
    if not tag:
        raise ValueError("XML içinde tekrar eden ürün kaydı bulunamadı.")
    satirlar = [duzlestir(e) for e in kok.iter() if etiket(e.tag) == tag]
    return pd.DataFrame(satirlar).fillna("")


@st.cache_data(ttl=600, show_spinner=False)
def xml_onizleme(url, okuma_sn=300):
    return xml_oku(indir(url, okuma_sn))


def sayi(x):
    s = str(x).strip().replace("TL", "").replace("₺", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _f(x, varsayilan=0.0):
    try:
        v = float(x)
        return varsayilan if v != v else v  # NaN kontrolü
    except (TypeError, ValueError):
        return varsayilan


def _i(x, varsayilan=0):
    return int(_f(x, varsayilan))


def stok_ust_degeri(ayar):
    """Stok ust siniri; 0 ya da bos = sinirsiz."""
    try:
        v = int(float(ayar.get("stok_ust_sinir") or 0))
    except (TypeError, ValueError):
        v = 0
    return max(v, 0)


def tahmin(kolonlar, anahtarlar):
    kolonlar = list(kolonlar)
    for a in anahtarlar:
        for k in kolonlar:
            if k.lower() == a:
                return k
    for a in anahtarlar:
        for k in kolonlar:
            kl = k.lower()
            if a in kl and "variant" not in kl and "count" not in kl and "code" not in kl:
                return k
    for a in anahtarlar:
        for k in kolonlar:
            if a in k.lower():
                return k
    return "(yok)"


def ilk_gorsel(df, secili):
    adaylar = [secili] if secili != "(yok)" else []
    adaylar += [c for c in df.columns if c != secili and "image" in c.lower() and "count" not in c.lower()]
    sonuc = pd.Series([""] * len(df), index=df.index)
    for c in adaylar:
        if c not in df.columns:
            continue
        deger = df[c].astype(str).str.split("|").str[0].str.strip()
        sonuc = sonuc.where(sonuc != "", deger)
    return sonuc.str.replace("http://", "https://", regex=False)


def ek_gorseller(df, secili):
    """Ana görsel dışındaki tüm görseller (image2, image3… ya da 'a|b|c' biçimli hücreler) '|' ile birleşik metin olarak döner."""
    adaylar = [secili] if secili != "(yok)" else []
    adaylar += [c for c in df.columns if c != secili and "image" in c.lower() and "count" not in c.lower()]
    adaylar = [c for c in adaylar if c in df.columns]
    if not adaylar:
        return pd.Series([""] * len(df), index=df.index)
    vals = {c: df[c].astype(str).tolist() for c in adaylar}
    out = []
    for i in range(len(df)):
        goruldu, liste = set(), []
        for c in adaylar:
            for u in vals[c][i].split("|"):
                u = u.strip().replace("http://", "https://")
                if u.startswith("https") and " " not in u and "hata" not in u.lower() and u not in goruldu:
                    goruldu.add(u)
                    liste.append(u)
        out.append("|".join(liste[1:9]))  # ilki ana görsel (gorsel sütununda), en çok 8 ek
    return pd.Series(out, index=df.index)


VARSAYILAN_KADEME = [[500, 60.0], [5000, 30.0], [20000, 15.0], [None, 8.0]]


def kademe_temizle(k):
    """[[ust_sinir, marj], ...] -> gecerli, sirali liste. Son satir sinirsiz (None) olur."""
    sonuc = []
    for r in (k or []):
        try:
            ust = None if r[0] in (None, "") else float(r[0])
            mj = float(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        if mj < 0 or (ust is not None and ust <= 0):
            continue
        sonuc.append([ust, mj])
    sinirli = sorted([r for r in sonuc if r[0] is not None], key=lambda r: r[0])
    sinirsiz = [r for r in sonuc if r[0] is None]
    son = sinirsiz[-1] if sinirsiz else None
    if not sinirli and not son:
        return []
    if son is None:
        son = [None, sinirli[-1][1]]
    return sinirli + [son]


def kademeli_marj(alis, kademe, varsayilan):
    """Alis fiyatina gore marj (%) serisi dondurur. Kademe yoksa varsayilan marj."""
    kademe = kademe_temizle(kademe)
    if not kademe:
        return pd.Series([float(varsayilan)] * len(alis), index=alis.index)
    sonuc = pd.Series([kademe[-1][1]] * len(alis), index=alis.index, dtype=float)
    for ust, mj in reversed([r for r in kademe if r[0] is not None]):
        sonuc = sonuc.where(alis > ust, mj)
    return sonuc


VARSAYILAN_HEDEF = [[100, 40.0], [500, 80.0], [2000, 150.0], [None, 300.0]]


def hedef_parametreleri(bilgi):
    c = _f(bilgi.get("h_komisyon"), 20.0) / 100
    t = _f(bilgi.get("h_vergi"), 0.0) / 100
    kdv = _f(bilgi.get("h_kdv"), 20.0) / 100
    gider = _f(bilgi.get("h_kargo"), 150.0) + _f(bilgi.get("h_bayi_kargo"), 15.0) + _f(bilgi.get("h_ek_gider"), 0.0)
    if c >= 0.95 or t >= 0.95:
        raise ValueError("Komisyon ya da vergi oranı çok yüksek.")
    return c, t, kdv, gider


def hedef_fiyat(alis, bilgi):
    """Hedef NET kar icin satis fiyati: P = (alis + giderler + hedef*(1+kdv)/(1-vergi)) / (1-komisyon).
    Alis fiyati KDV dahil kabul edilir; komisyon KDV dahil orandir."""
    c, t, kdv, gider = hedef_parametreleri(bilgi)
    hedef = kademeli_marj(alis, bilgi.get("hedef_kademe") or VARSAYILAN_HEDEF, _f(bilgi.get("hedef_net"), 100.0))
    return ((alis + gider + hedef * (1 + kdv) / (1 - t)) / (1 - c)).round(2)


def net_kar_hesapla(satis, alis, bilgi):
    """Verilen satis fiyatinda komisyon, kargo, KDV ve vergi dusuldukten sonra kalan net kar (TL)."""
    c, t, kdv, gider = hedef_parametreleri(bilgi)
    m = satis * (1 - c) - alis - gider
    vergi_sonrasi = m / (1 + kdv)
    return vergi_sonrasi.where(m <= 0, vergi_sonrasi * (1 - t)).round(2)


def ad_temizle(x):
    t = html.unescape(html.unescape(str(x)))
    return re.sub(r"\s+", " ", t).strip()


DOVIZ_TL = {"TL", "TRY", "TRL", "₺"}
DOVIZ_USD = {"USD", "$"}
DOVIZ_SON = _P("DOVIZ_SON", lambda: {})  # tedarikci adi -> son senkronizasyondaki para birimi dagilimi


def kesin_sayi(x):
    """Nokta her zaman ondalik ayracidir (ornek: 1282.275). Sadece kontrollu tedarikcilerde kullanilir."""
    s = str(x).strip().replace("TL", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def kdv_orani(x, varsayilan=0.20):
    try:
        v = float(str(x).strip().replace(",", "."))
    except ValueError:
        return varsayilan
    if v > 1:
        v = v / 100
    return v if 0 <= v <= 0.5 else varsayilan


PERAKENDE_IPUCU = ("perakende", "retail", "piyasa", "liste", "pesin", "etiket")
BAYI_IPUCU = ("bayi", "toptan", "dealer", "wholesale", "maliyet", "alis", "alış")


def bayi_fiyat_alani(kolonlar, secili):
    """Seçili fiyat alanı perakende/liste fiyatıysa ve XML'de bayi/toptan fiyat alanı da varsa onu döndürür; yoksa None.
    (Alış fiyatı olarak perakende fiyatı okunursa tüm satış fiyatları şişer.)"""
    sl = str(secili or "").lower()
    if not any(i in sl for i in PERAKENDE_IPUCU):
        return None
    adaylar = [k for k in kolonlar if any(i in str(k).lower() for i in BAYI_IPUCU)
               and "fiyat" in str(k).lower() and "." not in str(k) and "variant" not in str(k).lower()]
    return adaylar[0] if adaylar else None


def genel_beden_alani(df, kodk):
    """'variants' yapısı olmayan tedarikçi XML'leri (örn. çorap): adında beden/numara/size/ölçü geçen düz alandan _beden (ve renk alanından _renk) doldurur.
    Alan yoksa başlıktaki '36-40', 'Standart', 'Tek Ebat' gibi ifadelerden bulur. Satır/barkod sayısı DEĞİŞMEZ."""
    bk = rk = None
    for c in df.columns:
        cl = str(c).lower()
        if any(x in cl for x in ("beden", "numara", "size", "olcu", "ölçü", "ebat")) and "." not in cl.replace("product.", ""):
            bk = bk or c
        if any(x in cl for x in ("renk", "color", "colour")):
            rk = rk or c
    if bk is None:  # iç içe ama varyant olmayan (özellik) alanları da dene
        for c in df.columns:
            cl = str(c).lower()
            if any(x in cl for x in ("beden", "numara", "size", "olcu", "ölçü", "ebat")):
                bk = c
                break
    d = df.copy()
    ad_k = next((c for c in df.columns if str(c).lower() in ("name", "urun_adi", "title", "urunadi", "productname", "baslik")), None)

    def _b(i):
        v = str(d.iloc[i][bk]).strip() if bk else ""
        if v and v.lower() not in ("nan", "none", "0"):
            return v.replace("|", ",")
        if ad_k:
            m = re.search(r"\b(\d{2}\s*[-/]\s*\d{2})\b|\b(standart|tek ebat|std)\b", str(d.iloc[i][ad_k]), flags=re.I)
            if m:
                return (m.group(1) or m.group(2)).replace(" ", "")
        return ""
    d["_beden"] = [_b(i) for i in range(len(d))]
    d["_renk"] = [(str(d.iloc[i][rk]).strip() if rk and str(d.iloc[i][rk]).strip().lower() not in ("renkli", "renksiz", "nan", "none") else "") for i in range(len(d))]
    d["_grup"] = d[kodk].astype(str) if kodk in d.columns else ""
    return d


def varyantlari_ayir(df, harita):
    """Tedarikçi XML'inde bir ürün satırındaki varyantlar '|' ile birleşik gelir (barkod 'A|B', stok '65|436', Beden 'S|M').
    Çok varyantlı satırı varyant başına ayrı satıra böler (barkod/stok/ad varyanta göre) ve her satıra
    _grup (ana ürün kodu: aynı ürünün bedenleri aynı grupta), _beden, _renk yazar. Pazar yerleri bununla tek sayfada seçilebilir beden kurar.
    Tek varyantlı ürünlerin barkodu DEĞİŞMEZ."""
    kodk, adk, sk = (harita or {}).get("kod"), (harita or {}).get("ad"), (harita or {}).get("stok")
    if kodk not in df.columns:
        return df
    vb = st_ = None
    adlar, degerler = {}, {}
    for c in df.columns:
        cl = str(c).lower()
        if not cl.startswith("variants.variant") and not cl.startswith("variants."):
            continue
        kuyruk = cl.split(".")[-1]
        m = re.match(r"^(?:variant)?(name|value)(\d*)$", kuyruk)
        if m:
            (adlar if m.group(1) == "name" else degerler)[m.group(2)] = c
        elif kuyruk.endswith("barcode"):
            vb = c
        elif kuyruk in ("stock", "variantstock", "quantity", "variantquantity"):
            st_ = c
    if not degerler and not vb:
        return genel_beden_alani(df, kodk)
    BEDEN = ("beden", "numara", "size", "olcu", "ölçü", "boyut")
    RENK = ("renk", "color", "colour")

    def bol(r, c):
        return [x.strip() for x in str(r[c]).split("|")] if c and c in df.columns else None
    satirlar = []
    for _, r in df.iterrows():
        d0 = r.to_dict()
        ana = str(r[kodk]).strip()
        bl, sl = bol(r, vb), bol(r, st_)
        vl = {k: bol(r, c) for k, c in degerler.items()}
        nl = {k: bol(r, c) for k, c in adlar.items()}
        n = max([len(x) for x in [bl, sl] + list(vl.values()) if x] or [1])
        for i in range(n):
            d = dict(d0)
            beden = renk = ""
            ekler = []
            for k, vals in vl.items():
                if not vals or len(vals) != n or not vals[i]:
                    continue
                nm = (nl.get(k) or [""] * n)[i] if nl.get(k) and len(nl[k]) == n else ""
                v = vals[i]
                if nm.lower() in BEDEN:
                    beden = v
                elif nm.lower() in RENK:
                    renk = v if v.lower() not in ("renkli", "renksiz") else ""
                    if not renk:
                        continue
                ekler.append((nm, v))
            if n > 1:
                bk = bl[i] if bl and len(bl) == n and bl[i] else f"{ana}-{beden or i + 1}"
                d[kodk] = bk
                if sl and len(sl) == n and sk in df.columns:
                    d[sk] = sl[i]
                if adk in df.columns and ekler:
                    d[adk] = str(d[adk]).rstrip() + "".join(" - " + ((nm + ": ") if nm else "") + v for nm, v in ekler)
            d["_grup"], d["_beden"], d["_renk"] = ana, beden, renk
            satirlar.append(d)
    return pd.DataFrame(satirlar).fillna("")


def normalle(tedarikci, df, harita, marj, sabit_ek, kritik_esik=0, stok_ust=0, bilgi=None):
    bilgi = dict(bilgi or {})
    try:
        df = varyantlari_ayir(df, harita)
    except Exception as e:
        try:
            log_yaz(tedarikci, "UYARI", f"Varyantlar ayrılamadı, satırlar olduğu gibi kullanıldı: {e}")
        except Exception:
            pass
    _fk0 = (harita or {}).get("fiyat", "(yok)")
    _bayi = bayi_fiyat_alani(df.columns, _fk0)
    if _bayi:  # yanlış (perakende) fiyat alanı seçilmiş: bayi/toptan alanını kullan
        harita = dict(harita)
        harita["fiyat"] = _bayi
        if "kdv_ekle" not in bilgi and any(str(k).lower() in ("kdvorani", "kdv", "vat") for k in df.columns):
            bilgi["kdv_ekle"] = True  # bayi fiyatı KDV hariç gelir; KDV alanı varsa eklenir (ayarda kdv_ekle'yi kapatırsanız uygulanmaz)
        try:
            log_yaz(tedarikci, "BILGI", f"Fiyat alanı '{_fk0}' (perakende) yerine '{_bayi}' (bayi/toptan) kullanıldı.")
        except Exception:
            pass

    def kol(ad):
        k = harita.get(ad, "(yok)")
        if k == "(yok)" or k not in df.columns:
            return pd.Series([""] * len(df), index=df.index)
        return df[k]

    kontrol = bool(bilgi.get("doviz_kontrol"))
    kdv_ekle = bool(bilgi.get("kdv_ekle"))
    ozet = None
    bilinmeyen = pd.Series([False] * len(df), index=df.index)
    if kontrol or kdv_ekle:
        fk = harita.get("fiyat", "(yok)")
        if kontrol and str(fk).lower().endswith("_tl"):
            raise ValueError(f"Fiyat alani '{fk}' zaten TL karsiligi. Para birimi kontrolu icin ham fiyat alanini (ornek: urun_fiyat) secin.")
        alis = kol("fiyat").map(kesin_sayi)
    else:
        alis = kol("fiyat").map(sayi)
    if kontrol:
        dk = tahmin(df.columns, ["doviz", "currency", "para_birimi"])
        if dk not in df.columns:
            raise ValueError("XML'de para birimi alani (urun_doviz) bulunamadi. Alan gelmeden senkronizasyon yapilmaz.")
        cur = df[dk].astype(str).str.strip().str.upper()
        usd = cur.isin(DOVIZ_USD)
        tl = cur.isin(DOVIZ_TL)
        bilinmeyen = ~(usd | tl)
        kur = _f(bilgi.get("usd_kuru"))
        if usd.any() and kur <= 1:
            raise ValueError(f"{int(usd.sum())} urun USD ama dolar kuru girilmemis. Tedarikci ayarindan kuru yazin.")
        alis = alis.where(~usd, alis * kur)
        ozet = {
            "tl": int(tl.sum()), "usd": int(usd.sum()), "bilinmeyen": int(bilinmeyen.sum()),
            "bilinmeyen_degerler": cur[bilinmeyen].replace("", "(bos)").value_counts().head(5).to_dict(),
            "ornek_usd": [],
        }
    if kdv_ekle:
        kdk = tahmin(df.columns, ["kdv", "vat"])
        oran = df[kdk].map(kdv_orani) if kdk in df.columns else pd.Series([0.20] * len(df), index=df.index)
        alis = alis * (1 + oran)
    if ozet is not None:
        ozet["ornek_usd"] = [f"{str(r)[:60]} | {f:.2f} TL" for r, f in zip(kol("ad")[usd].head(3), alis[usd].head(3))]
    alis = alis.where(~bilinmeyen, 0.0)
    marj_s = kademeli_marj(alis, bilgi.get("kademe") if bilgi.get("kademe_aktif") else None, marj)
    if bilgi.get("hedef_aktif"):
        satis = hedef_fiyat(alis, bilgi).where((~bilinmeyen) & (alis > 0), 0.0)
    else:
        satis = (alis * (1 + marj_s / 100) + sabit_ek).where(~bilinmeyen, 0.0)
    ust_s = int(stok_ust) if stok_ust and int(stok_ust) > 0 else None  # None = sinirsiz
    stok = kol("stok").map(sayi).clip(lower=0, upper=ust_s).astype(int)
    if kritik_esik and kritik_esik > 0:
        stok = stok.where(stok > kritik_esik, 0)
    kk = harita.get("kategori", "(yok)")
    if kk == "(yok)" or kk not in df.columns:
        kk = tahmin(df.columns, ["kategori", "category", "cat", "tur", "grup", "maincategory"])
    kategori = df[kk].astype(str) if kk in df.columns else pd.Series(["Genel"] * len(df), index=df.index)
    urun_adi_ = kol("ad").map(ad_temizle)
    bk_ = harita.get("beden")
    if bk_ is None:  # eşleştirme yapılmamışsa sadece açık adlı alanları dene (beden / numara / size)
        bk_ = next((k for k in df.columns if str(k).lower() in ("beden", "size", "numara", "olcu", "ölçü", "beden_bilgisi", "bedenler")), "(yok)")
    if bk_ in df.columns:
        _bd = df[bk_].astype(str).str.strip()
        _ekle = (_bd != "") & (~_bd.str.lower().isin(["nan", "none", "0", "-", "yok", "tek ebat", "std"]))
        _zaten = pd.Series([bool(b_) and tr_norm(b_) in tr_norm(a_) for a_, b_ in zip(urun_adi_, _bd)], index=df.index)
        _m = _ekle & ~_zaten
        urun_adi_ = urun_adi_.where(~_m, urun_adi_ + " - Beden: " + _bd.str.slice(0, 40))
    out = pd.DataFrame({
        "gorsel": ilk_gorsel(df, harita.get("gorsel", "(yok)")),
        "tedarikci": tedarikci,
        "barkod": kol("kod").astype(str).str.strip(),
        "urun_adi": urun_adi_,
        "stok": stok,
        "alis_fiyati": alis.round(2),
        "satis_fiyati": satis.round(2),
        "kategori": kategori,
        "grup": df["_grup"].astype(str) if "_grup" in df.columns else "",
        "beden": df["_beden"].astype(str) if "_beden" in df.columns else "",
        "renk": df["_renk"].astype(str) if "_renk" in df.columns else "",
        "aciklama": kol("aciklama").map(aciklama_temizle),
        "gorsel_ek": ek_gorseller(df, harita.get("gorsel", "(yok)")),
    })
    out = out[(out["barkod"] != "") & (out["urun_adi"] != "")]
    out = out.drop_duplicates(subset=["barkod"], keep="first")
    # Ürün süzgeci (tedarikçi ayarından): koşulu sağlamayan ürünler hiç alınmaz; daha önce gönderilmişse "XML'de artık yok" mantığıyla stoğu 0'lanır.
    _fa, _fs = _f(bilgi.get("f_min_alis")), _f(bilgi.get("f_min_stok"))
    _hk = [tr_norm(x) for x in str(bilgi.get("f_haric_kat") or "").split(",") if x.strip()]
    _dk = [tr_norm(x) for x in str(bilgi.get("f_dahil_kat") or "").split(",") if x.strip()]
    if _fa > 0 or _fs > 0 or _hk or _dk:
        _ham_stok = kol("stok").map(sayi).reindex(out.index) if len(out) else pd.Series(dtype=float)
        _kn = out["kategori"].map(tr_norm)
        _ok = pd.Series(True, index=out.index)
        if _fa > 0:
            _ok &= out["alis_fiyati"] >= _fa
        if _fs > 0:
            _ok &= _ham_stok.fillna(0) >= _fs
        if _hk:
            _ok &= ~_kn.map(lambda k: any(h in k for h in _hk))
        if _dk:
            _ok &= _kn.map(lambda k: any(h in k for h in _dk))
        _once = len(out)
        out = out[_ok]
        try:
            log_yaz(tedarikci, "BILGI", f"Ürün süzgeci: {_once:,} üründen {len(out):,} tanesi alındı.")
        except Exception:
            pass
    if bilinmeyen.any():
        out.loc[out["barkod"].isin(kol("kod").astype(str).str.strip()[bilinmeyen]), "stok"] = 0
    out.attrs["doviz_ozet"] = ozet
    return out


BEKLEYEN_SIFIR = _P("BEKLEYEN_SIFIR", lambda: {})  # tedarikci -> (barkod kümesi, ilk görülme zamanı): ani toplu sıfırlama teyidi bekliyor


def kv_oku(anahtar, varsayilan=None):
    """Küçük kalıcı durum deposu (bildirim bekleme süresi vb.)."""
    try:
        with closing(baglan()) as c:
            r = c.execute("SELECT deger FROM durum_kv WHERE anahtar = ?", (anahtar,)).fetchone()
        return json.loads(r[0]) if r else varsayilan
    except Exception:
        return varsayilan


def kv_yaz(anahtar, deger):
    try:
        with closing(baglan()) as c:
            c.execute("INSERT OR REPLACE INTO durum_kv (anahtar, deger) VALUES (?, ?)", (anahtar, json.dumps(deger)))
            c.commit()
    except Exception:
        pass


def bildir(mesaj, tekil=None, bekleme_dk=60):
    """Telegram bildirimi (TELEGRAM_TOKEN + TELEGRAM_CHAT ortam değişkeni, secrets ya da Genel Ayarlar).
    Aynı 'tekil' anahtarlı bildirim bekleme süresi dolmadan tekrar gönderilmez. Dönüş: gönderildi mi."""
    try:
        ayar = ayar_oku()
        token, chat = kimlik(ayar, "telegram_token"), kimlik(ayar, "telegram_chat")
        if not token or not chat:
            return False
        if tekil:
            son = kv_oku(f"bildirim:{tekil}")
            if son:
                try:
                    if (simdi_tr() - datetime.strptime(son, "%Y-%m-%d %H:%M:%S")).total_seconds() < bekleme_dk * 60:
                        return False
                except ValueError:
                    pass
            kv_yaz(f"bildirim:{tekil}", simdi_tr().strftime("%Y-%m-%d %H:%M:%S"))
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": f"ŞahEntegre: {mesaj}"[:3500]}, timeout=15)
        return r.status_code == 200
    except Exception:
        return False


def sifir_teyit(ad, eski, yeni, simdi=None):
    """Orta büyüklükte ANİ toplu sıfırlamayı (tedarikçi XML'i geçici bozuk/boş stok verdiğinde olur) hemen uygulamaz:
    aynı ürünler en az 4 dakika sonraki bir sonraki turda da sıfır gelirse gerçek kabul edilir.
    Küçük sıfırlamalar (birkaç ürün) bekletilmeden uygulanır. Dönüş: bekletme nedeni metni ya da None."""
    if eski is None or eski.empty or yeni.empty:
        BEKLEYEN_SIFIR.pop(ad, None)
        return None
    pozitif = eski[eski["stok"].map(_i) > 0]
    if len(pozitif) < 20:
        BEKLEYEN_SIFIR.pop(ad, None)
        return None
    yeni_stok = yeni.assign(_b=yeni["barkod"].astype(str)).groupby("_b")["stok"].max()
    eb = pozitif["barkod"].astype(str)
    simdi_stok = eb.map(yeni_stok)
    sifirlanan = set(eb[(simdi_stok == 0)])
    esik = max(10, int(0.03 * len(pozitif)))
    if len(sifirlanan) < esik:
        BEKLEYEN_SIFIR.pop(ad, None)
        return None
    t = simdi if simdi is not None else time.time()
    onceki = BEKLEYEN_SIFIR.get(ad)
    if onceki and len(sifirlanan & onceki[0]) >= 0.8 * len(sifirlanan):
        if t - onceki[1] >= 240:
            BEKLEYEN_SIFIR.pop(ad, None)
            return None  # teyit edildi: gerçek
        BEKLEYEN_SIFIR[ad] = (sifirlanan, onceki[1])
    else:
        BEKLEYEN_SIFIR[ad] = (sifirlanan, t)
    return f"{len(sifirlanan)} ürünün stoğu aniden 0 geldi; bir sonraki turda da aynı gelirse uygulanacak (geçici XML hatalarına karşı koruma)"


def son_fiyatlar(pid):
    """Bu pazara en son başarıyla gönderilen fiyatlar {barkod: fiyat}; fiyatı olmayan üründe stok yine de gidebilsin."""
    with closing(baglan()) as c:
        return {str(r[0]): float(r[1]) for r in c.execute(
            "SELECT barkod, fiyat FROM pazar_son WHERE pazar = ? AND barkod != '__tam__' AND fiyat > 0", (pid,))}


def fiyat_belirle(r, son):
    f = round(_f(r.get("satis_fiyati")), 2)
    if f > 0:
        return f
    return round(son.get(str(r["barkod"]), 0.0), 2)


def son_log_uyari(parca, saat=24):
    """Son 'saat' içinde UYARI durumunda, mesajı 'parca' içeren en yeni günlük kaydı (zaman, tedarikci, mesaj) ya da None."""
    try:
        with closing(baglan()) as c:
            r = c.execute("SELECT zaman, tedarikci, mesaj FROM senkron_log WHERE durum = 'UYARI' AND mesaj LIKE ? ORDER BY id DESC LIMIT 1",
                          (f"%{parca}%",)).fetchone()
        if r and (simdi_tr() - datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S")).total_seconds() < saat * 3600:
            return r
    except Exception:
        pass
    return None


def senkron_supheli_mi(eski, yeni):
    """Yeni XML eskisine gore mantiksiz degismis mi? (kismi/bozuk XML, tedarikci stoklari sifirladi vb.) -> neden metni ya da None."""
    if eski is None or eski.empty or len(eski) < 30 or yeni.empty:
        return None
    eb = eski["barkod"].astype(str)
    yeni_stok = yeni.assign(_b=yeni["barkod"].astype(str)).groupby("_b")["stok"].max()
    var_ = set(yeni_stok.index)
    if "grup" in yeni.columns:  # ana ürün barkodu varyantlara bölündüyse 'yok' sayılmasın (bölünmüş ürün, kaybolmuş değil)
        var_ |= set(yeni["grup"].astype(str))
    eksik = int((~eb.isin(var_)).sum())
    if eksik > 0.25 * len(eski):
        return f"XML'deki ürün sayısı aniden düştü (eski {len(eski)}, yeni {len(yeni)}; {eksik} ürün yok)"
    pozitif = eski[eski["stok"].map(_i) > 0]
    if len(pozitif) >= 20:
        simdi = pozitif["barkod"].astype(str).map(yeni_stok)
        sifirlanan = int((simdi == 0).sum())
        if sifirlanan > 0.40 * len(pozitif):
            return f"stoğu olan {len(pozitif)} üründen {sifirlanan} tanesi aynı anda 0'a düştü"
    return None


def senkron_ozeti_yaz(ad, df, ornek, sonuc):
    """Her senkronun ozetini kaydeder (stoklar neden sifirlandi sorusunun KANITI)."""
    try:
        with closing(baglan()) as c:
            c.execute("INSERT INTO senkron_ozet (zaman, tedarikci, urun, stoklu, toplam_stok, ornek, sonuc) VALUES (?,?,?,?,?,?,?)",
                      (simdi_tr().strftime("%Y-%m-%d %H:%M:%S"), ad, int(len(df)), int((df["stok"] > 0).sum()),
                       int(df["stok"].sum()), str(ornek)[:200], str(sonuc)[:300]))
            c.execute("DELETE FROM senkron_ozet WHERE id NOT IN (SELECT id FROM senkron_ozet ORDER BY id DESC LIMIT 300)")
            c.commit()
    except Exception:
        pass


def stok_yedegi_al(ad, df):
    """Saglikli (urunlerin en az %20'si stoklu) senkron sonrasi stoklarin yedegini alir."""
    if len(df) < 50 or int((df["stok"] > 0).sum()) < 0.2 * len(df):
        return False
    z = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
    with closing(baglan()) as c:
        c.execute("DELETE FROM stok_yedek WHERE tedarikci = ?", (ad,))
        c.executemany("INSERT OR REPLACE INTO stok_yedek (tedarikci, barkod, stok, zaman) VALUES (?,?,?,?)",
                      [(ad, str(b), int(sk), z) for b, sk in zip(df["barkod"], df["stok"])])
        c.commit()
    return True


_SAGLIK_ONB = _P("_SAGLIK_ONB", lambda: {"imza": None, "v": None})


def stok_saglik():
    """(toplam urun, stoklu urun, yedekte stoklu urun) — ürün tablosu değişmedikçe önbellekten."""
    imza = _urun_tablo_imzasi()
    if imza is not None and _SAGLIK_ONB["imza"] == imza:
        return _SAGLIK_ONB["v"]
    v = _stok_saglik_oku()
    _SAGLIK_ONB["imza"], _SAGLIK_ONB["v"] = imza, v
    return v


def _stok_saglik_oku():
    with closing(baglan()) as c:
        toplam = c.execute("SELECT COUNT(*) FROM urunler").fetchone()[0]
        stoklu = c.execute("SELECT COUNT(*) FROM urunler WHERE CAST(stok AS INTEGER) > 0").fetchone()[0]
        yedek = c.execute("SELECT COUNT(*) FROM stok_yedek WHERE stok > 0").fetchone()[0]
    return int(toplam), int(stoklu), int(yedek)


def stok_sorunlu_mu(toplam, stoklu, yedek):
    """Urunlerin %85'inden fazlasi 0 gorunuyor ama yedekte ciddi stok var -> bozulma."""
    return toplam >= 100 and stoklu < 0.15 * toplam and yedek >= 0.30 * toplam


def stok_yedekten_geri_yukle(ayar, pazarlara_gonder=True):
    """Son SAGLIKLI senkrondaki stoklari geri yukler; elle kilitli urunler 0 kalir. Donus: (guncellenen, [(pazar, ok, hata)])"""
    with closing(baglan()) as c:
        n = c.execute("""UPDATE urunler SET stok = (SELECT y.stok FROM stok_yedek y WHERE y.tedarikci = urunler.tedarikci AND y.barkod = urunler.barkod)
                         WHERE EXISTS (SELECT 1 FROM stok_yedek y WHERE y.tedarikci = urunler.tedarikci AND y.barkod = urunler.barkod)""").rowcount
        kilit = sorted(stok_sifir_kume(ayar))
        for i in range(0, len(kilit), 500):
            parca = kilit[i:i + 500]
            c.execute(f"UPDATE urunler SET stok = 0 WHERE barkod IN ({','.join('?' * len(parca))})", parca)
        c.commit()
    sonuc = []
    if pazarlara_gonder:
        df = urunleri_oku()
        for pid in GUNCELLEYICI:
            if pazar_bagli(ayar, pid):
                try:
                    ok, hata, _ = pazara_gonder(ayar, pid, df)
                    sonuc.append((PAZAR_AD.get(pid, pid), ok, hata))
                except Exception as e:
                    sonuc.append((PAZAR_AD.get(pid, pid), 0, str(e)))
    return int(n), sonuc


def tedarikci_senkron(ad, bilgi, kritik_esik=0, stok_ust=0, zorla=False):
    df_ham = xml_oku(indir(bilgi["link"], _f(bilgi.get("zaman_asimi"), 300.0)))
    _sk = (bilgi.get("harita") or {}).get("stok")
    ham_ornek = ", ".join(str(x) for x in df_ham[_sk].head(8).tolist()) if (_sk and _sk in df_ham.columns) else "(stok alanı XML'de yok)"
    df = normalle(
        ad, df_ham, bilgi.get("harita", {}),
        float(bilgi.get("marj", 30.0)), float(bilgi.get("sabit_ek", 0.0)),
        kritik_esik, stok_ust, bilgi,
    )
    ozet = df.attrs.get("doviz_ozet")
    if ozet:
        DOVIZ_SON[ad] = ozet
        log_yaz(ad, "BILGI", f"Para birimi: TL={ozet['tl']}, USD={ozet['usd']}, belirsiz={ozet['bilinmeyen']}")
        if bilgi.get("usd_bekle") and ozet["usd"] == 0:
            raise ValueError("USD urun beklenirken hic USD urun gelmedi. Tedarikci para birimi alanini henuz duzeltmemis olabilir; senkronizasyon durduruldu, eski veri korundu.")
    if df.empty:
        raise ValueError("XML'den geçerli ürün çıkmadı. Alan eşleştirmesini kontrol edin.")
    if not zorla:  # otomatik turda bozuk/kismi XML pazar yerlerini topluca kapatmasin
        eski_urunler = urunleri_oku()
        eski_urunler = eski_urunler[eski_urunler["tedarikci"] == ad]
        neden = senkron_supheli_mi(eski_urunler, df)
        if neden:
            try:
                _bos_b = int((df_ham.astype(str).apply(lambda col: col.str.strip() == "").sum()).get((bilgi.get("harita") or {}).get("kod"), 0))
            except Exception:
                _bos_b = -1
            neden += (f" [{ad}: XML ham satır {len(df_ham):,}, işlenen {len(df):,}, eski kayıt {len(eski_urunler):,}, barkodu boş satır {_bos_b}]")
            senkron_ozeti_yaz(ad, df, ham_ornek, "REDDEDİLDİ: " + neden)
            log_yaz(ad, "UYARI", f"Toplu stok değişimi algılandı: {neden}. Şüpheli XML uygulanmadı, eski veri korundu. Doğruysa Ayarlar > Tedarikçiler'deki '⚠️ Düşüşü kabul et ve senkronla' düğmesiyle uygulayın.")
            bildir(f"{ad}: toplu stok değişimi algılandı ({neden}). Şüpheli XML uygulanmadı, pazar yerleri korundu.", tekil=f"supheli:{ad}", bekleme_dk=120)
            raise ValueError(f"Toplu stok değişimi algılandı: {neden}. Eski veri korundu. Doğruysa Ayarlar > Tedarikçiler'den 'Düşüşü kabul et ve senkronla'ya basın.")
        teyit = sifir_teyit(ad, eski_urunler, df)
        if teyit:
            senkron_ozeti_yaz(ad, df, ham_ornek, "BEKLETİLDİ: " + teyit)
            log_yaz(ad, "UYARI", f"Ani toplu sıfırlama bekletildi: {teyit}. Eski stoklar korundu.")
            raise ValueError(f"{teyit}. Eski veri korundu.")
    kilit = stok_sifir_kume(ayar_oku())
    if kilit:  # elle sifirlanan urunler tedarikci stogu gelse bile 0 kalir
        df.loc[df["barkod"].astype(str).isin(kilit), "stok"] = 0
    df = fiyat_override_uygula(ayar_oku(), df)  # elle belirlenen satis fiyatlari senkronda ezilmez
    sutunlar = ["gorsel", "tedarikci", "barkod", "urun_adi", "stok", "alis_fiyati", "satis_fiyati", "kategori", "grup", "beden", "renk"]
    acik_satir = []
    if "aciklama" in df.columns:  # açıklamalar ayrı tabloya; ürün tablosu/bellek şişmesin
        acik_satir = [(ad, str(b_), m_) for b_, m_ in zip(df["barkod"], df["aciklama"]) if m_]
        df = df.drop(columns=["aciklama"])
    gorsel_satir = []
    if "gorsel_ek" in df.columns:
        gorsel_satir = [(ad, str(b_), m_) for b_, m_ in zip(df["barkod"], df["gorsel_ek"]) if m_]
        df = df.drop(columns=["gorsel_ek"])
    for _k in ("grup", "beden", "renk"):
        if _k not in df.columns:
            df[_k] = ""
    kayip = 0
    with closing(baglan()) as c:
        try:
            c.execute("BEGIN IMMEDIATE")
            # Tedarikci XML'inden cikan ama pazar yerine gonderilmis urunleri SILME: stok 0 olarak tut ki pazarlar da 0'lansin.
            eski_df = pd.read_sql("SELECT gorsel, tedarikci, barkod, urun_adi, stok, alis_fiyati, satis_fiyati, kategori, grup, beden, renk FROM urunler WHERE tedarikci = ?", c, params=(ad,))
            gonderilmis = {str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM pazar_durum WHERE durum = 'ok'")}
            yeni_b = set(df["barkod"].astype(str))
            if not eski_df.empty:
                eb = eski_df["barkod"].astype(str)
                kayip_df = eski_df[(~eb.isin(yeni_b)) & eb.isin(gonderilmis)].copy()
            else:
                kayip_df = eski_df
            kayip = len(kayip_df)
            if kayip:
                kayip_df["stok"] = 0
            c.execute("DELETE FROM urunler WHERE tedarikci = ?", (ad,))
            c.executemany(
                "INSERT INTO urunler (gorsel, tedarikci, barkod, urun_adi, stok, alis_fiyati, satis_fiyati, kategori, grup, beden, renk) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                df[sutunlar].itertuples(index=False, name=None),
            )
            if acik_satir:  # bu tedarikçinin açıklamaları baştan yazılır (eşleştirme kapalıysa eskiler korunur)
                c.execute("CREATE TABLE IF NOT EXISTS urun_aciklama (tedarikci TEXT, barkod TEXT, metin TEXT, PRIMARY KEY (tedarikci, barkod))")
                c.execute("CREATE INDEX IF NOT EXISTS ix_acik_barkod ON urun_aciklama(barkod)")
                c.execute("DELETE FROM urun_aciklama WHERE tedarikci = ?", (ad,))
                c.executemany("INSERT OR REPLACE INTO urun_aciklama (tedarikci, barkod, metin) VALUES (?,?,?)", acik_satir)
            if gorsel_satir:  # ana görsel dışındaki görseller ayrı tabloda (ürün tablosu/bellek şişmesin)
                c.execute("CREATE TABLE IF NOT EXISTS urun_gorsel (tedarikci TEXT, barkod TEXT, urller TEXT, PRIMARY KEY (tedarikci, barkod))")
                c.execute("CREATE INDEX IF NOT EXISTS ix_gorsel_barkod ON urun_gorsel(barkod)")
                c.execute("DELETE FROM urun_gorsel WHERE tedarikci = ?", (ad,))
                c.executemany("INSERT OR REPLACE INTO urun_gorsel (tedarikci, barkod, urller) VALUES (?,?,?)", gorsel_satir)
            if kayip:
                c.executemany(
                    "INSERT INTO urunler (gorsel, tedarikci, barkod, urun_adi, stok, alis_fiyati, satis_fiyati, kategori, grup, beden, renk) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    kayip_df[sutunlar].itertuples(index=False, name=None),
                )
            c.commit()
        except Exception:
            c.rollback()
            raise
    if kayip:
        log_yaz(ad, "BILGI", f"{kayip} ürün tedarikçi XML'inde artık yok; pazar yerlerinde satışta kalmasın diye stokları 0 yapıldı.")
    yedeklendi = False
    if zorla:  # 'Düşüşü kabul et': eski sağlıklı yedek artık geçersiz, geri yüklenmesin
        try:
            with closing(baglan()) as c_y:
                c_y.execute("DELETE FROM stok_yedek WHERE tedarikci = ?", (ad,))
                c_y.commit()
        except Exception:
            pass
    try:
        yedeklendi = stok_yedegi_al(ad, df)
    except Exception:
        pass
    senkron_ozeti_yaz(ad, df, ham_ornek, "uygulandı" + (" (yedek alındı)" if yedeklendi else " (stoklu ürün az: YEDEK ALINMADI)"))
    return len(df)


# --------------------------------------------------------------------------
# Fiyat kuralları ve ortak yardımcılar
# --------------------------------------------------------------------------
UST_KADEME_VARSAYILAN = [[2000, 400], [3000, 500], [4000, 600], [5000, 700], [6000, 800], [7000, 900], [10000, 1000]]
FIYAT_VARSAYILAN = {"aktif": False, "gider": 140.0, "net_kar_yuzde": 30.0, "yuzde_siniri": 1000.0,
                    "ust_kademe": UST_KADEME_VARSAYILAN, "tedarikci_yuzde": {}, "pazar": {}}


def fiyat_sistemi(ayar):
    """Genel fiyat sistemi: aktifse ve kaydedilmişse sözlüğü döndürür."""
    fs = ayar.get("fiyat_sistemi") or {}
    if not fs:  # hiç kaydedilmemiş / ayar dosyası sıfırlanmış: tedarikçi fiyatı ASLA pazara gitmesin, varsayılan sistem devrede olsun
        fs = json.loads(json.dumps(FIYAT_VARSAYILAN))
        fs["aktif"] = True
    return fs if fs.get("aktif") else None


def ust_kademe_temizle(kademe):
    out = []
    for r in (kademe or []):
        try:
            a_, n_ = float(r[0]), float(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        if a_ == a_ and n_ == n_ and a_ > 0 and n_ >= 0:
            out.append([a_, n_])
    out.sort()
    return out


def net_kar_hesapla_alis(alis, yuzde, fs):
    """Alış ≤ yüzde sınırı: alış × yüzde. Üstü: kademe tablosundaki noktalar arasında doğrusal ara değer
    (sınırdaki nokta = sınır × yüzde; son noktanın ötesinde son net kâr sabit kalır)."""
    alis = pd.Series(alis, dtype=float)
    yuzde = pd.Series(yuzde, index=alis.index, dtype=float)
    esik = _f(fs.get("yuzde_siniri"), 1000.0)
    net = alis * yuzde / 100
    tablo = [r for r in ust_kademe_temizle(fs.get("ust_kademe")) if r[0] > esik]
    ust = alis > esik
    if ust.any() and tablo:
        xs0 = [esik] + [r[0] for r in tablo]
        for y_ in yuzde[ust].unique():
            m = ust & (yuzde == y_)
            ys = [esik * y_ / 100] + [r[1] for r in tablo]
            net[m] = np.interp(alis[m].values, xs0, ys)
    return net


def fiyat_sistemi_hesapla(alis, tedarikci, pid, fs):
    """Satış = (alış + sabit gider + net kâr) / (1 - komisyon). Komisyon satış fiyatından kesildiği için fiyatın içine baştan katılır;
    net kâr tüm kesintiler sonrası cebe kalan paradır."""
    alis = pd.Series(alis, dtype=float)
    pz = (fs.get("pazar") or {}).get(pid) or {}
    kom = min(max(_f(pz.get("komisyon"), 20.0), 0.0), 80.0) / 100
    carpan = max(_f(pz.get("carpan"), 100.0), 0.0) / 100
    yz_t = fs.get("tedarikci_yuzde") or {}
    genel = _f(fs.get("net_kar_yuzde"), 30.0)
    if tedarikci is None:
        yuzde = pd.Series(genel, index=alis.index)
    else:
        tadi = pd.Series(tedarikci, index=alis.index)
        yuzde = tadi.map(lambda t: _f(yz_t.get(t), genel) if (t in yz_t and str(yz_t.get(t)).strip() != "") else genel).astype(float)
    net = net_kar_hesapla_alis(alis, yuzde, fs) * carpan
    fiyat = (alis + _f(fs.get("gider"), 140.0) + net) / (1 - kom)
    return fiyat.map(lambda x: float(math.ceil(x)) if x == x else x), net


def _fiyat_sistemi_uygula(ayar, pid, fs, df):
    df = df.copy()
    anahtar = df["barkod"].astype(str)
    if "alis_fiyati" in df.columns and "tedarikci" in df.columns:
        alis = df["alis_fiyati"].map(_f)
        tadi = df["tedarikci"]
    else:
        with closing(baglan()) as c:
            ref = pd.read_sql("SELECT barkod, tedarikci, alis_fiyati FROM urunler", c)
        ref["barkod"] = ref["barkod"].astype(str)
        ref = ref.drop_duplicates("barkod").set_index("barkod")
        alis = anahtar.map(ref["alis_fiyati"]).map(_f)
        tadi = anahtar.map(ref["tedarikci"])
    yeni, _net = fiyat_sistemi_hesapla(alis.values, tadi.values, pid, fs)
    yeni.index = df.index
    df["satis_fiyati"] = yeni.where(alis > 0, df["satis_fiyati"]).round(2)
    return df


def _fiyat_artis_ham(ayar, pid, df):
    _fs = fiyat_sistemi(ayar)
    if _fs and not df.empty and "satis_fiyati" in df.columns and "barkod" in df.columns:
        return _fiyat_sistemi_uygula(ayar, pid, _fs, df)
    pa = (ayar.get("pazar_ayarlari") or {}).get(pid) or {}
    marj = _f(pa.get("kar_marji"))
    kargo = _f(pa.get("sabit_kargo"))
    artis = _f(pa.get("fiyat_artis"))
    if not (marj > 0 or kargo > 0 or artis > 0) or df.empty or "satis_fiyati" not in df.columns:
        return df
    df = df.copy()
    if marj > 0 or kargo > 0:
        with closing(baglan()) as c:
            ref = pd.read_sql("SELECT barkod, tedarikci, alis_fiyati FROM urunler", c)
        ref["barkod"] = ref["barkod"].astype(str)
        ref = ref.drop_duplicates("barkod").set_index("barkod")
        ted = ayar.get("tedarikciler", {})
        anahtar = df["barkod"].astype(str)
        alis = anahtar.map(ref["alis_fiyati"])
        tadi = anahtar.map(ref["tedarikci"])
        m_t = tadi.map(lambda t: float((ted.get(t) or {}).get("marj", 30.0)))
        m_s = pd.Series(m_t.values, index=alis.index, dtype=float)
        for t in tadi.dropna().unique():
            bt = ted.get(t) or {}
            if bt.get("kademe_aktif"):
                mk = (tadi == t)
                m_s[mk] = kademeli_marj(alis[mk], bt.get("kademe"), _f(bt.get("marj"), 30.0)).values
        k_s = tadi.map(lambda t: float((ted.get(t) or {}).get("sabit_ek", 0.0)))
        yeni = alis * (1 + (marj if marj > 0 else m_s) / 100) + (kargo if kargo > 0 else k_s)
        df["satis_fiyati"] = yeni.where(alis.notna() & (alis > 0), df["satis_fiyati"])
    if artis > 0:
        df["satis_fiyati"] = df["satis_fiyati"] * (1 + artis / 100)
    df["satis_fiyati"] = df["satis_fiyati"].round(2)
    return df


def fiyat_yeniden_hesapla(ad, bilgi):
    """Tedarikcinin guncel marj/kargo/kademe ayariyla satis fiyatlarini, XML indirmeden, kayitli alis fiyatindan yeniden hesaplar."""
    df = urunleri_oku()
    d = df[df["tedarikci"] == ad].copy()
    if d.empty:
        return 0
    alis = d["alis_fiyati"].map(_f)
    marj_s = kademeli_marj(alis, bilgi.get("kademe") if bilgi.get("kademe_aktif") else None, _f(bilgi.get("marj"), 30.0))
    if bilgi.get("hedef_aktif"):
        yeni = hedef_fiyat(alis, bilgi)
    else:
        yeni = (alis * (1 + marj_s / 100) + _f(bilgi.get("sabit_ek"))).round(2)
    d["satis_fiyati"] = yeni.where(alis > 0, d["satis_fiyati"])
    d = fiyat_override_uygula(ayar_oku(), d)  # elle belirlenen fiyatlar korunur
    eski = df.loc[d.index, "satis_fiyati"].map(_f)
    degisen = d[(d["satis_fiyati"].map(_f) - eski).abs() > 0.004]
    with closing(baglan()) as c:
        c.executemany("UPDATE urunler SET satis_fiyati = ? WHERE tedarikci = ? AND barkod = ?",
                      [(float(r["satis_fiyati"]), ad, str(r["barkod"])) for _, r in degisen.iterrows()])
        c.commit()
    return len(degisen)


def urun_ara(f, ara):
    """Ad, tedarikci barkodu ya da PAZAR YERINE GIDEN barkod (uretilen/duzeltilen) ile arar."""
    n = tr_norm(ara)
    if not n:
        return f
    pb = f["barkod"].astype(str).map(lambda k: sabit_barkod(k, True) or "")
    esles = (f["urun_adi"].astype(str).map(tr_norm).str.contains(n, regex=False)
             | f["barkod"].astype(str).map(tr_norm).str.contains(n, regex=False)
             | pb.map(tr_norm).str.contains(n, regex=False))
    return f[esles]


def fiyat_sabit_sozluk(ayar):
    out = {}
    for b, f in (ayar.get("fiyat_sabit") or {}).items():
        try:
            v = float(f)
        except (TypeError, ValueError):
            continue
        if v > 0:
            out[str(b)] = v
    return out


def fiyat_override_uygula(ayar, df):
    """Elle belirlenen (sabit) satis fiyatlari, marj/kargo/artis hesabindan sonra kesin fiyat olur."""
    soz = fiyat_sabit_sozluk(ayar)
    if not soz or df.empty or "satis_fiyati" not in df.columns or "barkod" not in df.columns:
        return df
    anahtar = df["barkod"].astype(str)
    maske = anahtar.isin(soz)
    if not maske.any():
        return df
    df = df.copy()
    df.loc[maske, "satis_fiyati"] = anahtar[maske].map(soz).astype(float).round(2)
    return df


def fiyat_artis_uygula(ayar, pid, df):
    return fiyat_override_uygula(ayar, _fiyat_artis_ham(ayar, pid, df))


def fiyat_sabitle(ayar, barkodlar, fiyat, pazarlara_gonder=True):
    """Secilen urunlerin satis fiyatini elle sabitler; istenirse bagli pazar yerlerine hemen gonderir."""
    fiyat = round(float(fiyat), 2)
    if fiyat <= 0:
        raise ValueError("Satış fiyatı 0'dan büyük olmalı.")
    barkodlar = sorted({str(b).strip() for b in barkodlar if str(b).strip()})
    if not barkodlar:
        return []
    sabit = ayar.setdefault("fiyat_sabit", {})
    for b in barkodlar:
        sabit[b] = fiyat
    ayar_yaz(ayar)
    with closing(baglan()) as c:
        for i in range(0, len(barkodlar), 500):
            parca = barkodlar[i:i + 500]
            c.execute(f"UPDATE urunler SET satis_fiyati = ? WHERE barkod IN ({','.join('?' * len(parca))})", [fiyat] + parca)
        c.commit()
    sonuc = []
    if pazarlara_gonder:
        df = urunleri_oku()
        df = df[df["barkod"].isin(barkodlar)].drop_duplicates("barkod").reset_index(drop=True)
        for pid in GUNCELLEYICI:
            if not pazar_bagli(ayar, pid):
                continue
            try:
                ok, hata, _ = pazara_gonder(ayar, pid, df)
                sonuc.append((PAZAR_AD.get(pid, pid), ok, hata))
            except Exception as e:
                sonuc.append((PAZAR_AD.get(pid, pid), 0, str(e)))
    log_yaz("Sistem", "OK", f"{len(barkodlar)} ürünün satış fiyatı elle {fiyat:.2f} TL yapıldı.")
    return sonuc


def fiyat_sabit_kaldir(ayar, barkodlar):
    sabit = ayar.setdefault("fiyat_sabit", {})
    n = 0
    for b in barkodlar:
        if sabit.pop(str(b), None) is not None:
            n += 1
    ayar_yaz(ayar)
    return n


def objectid_mi(v):
    return bool(re.fullmatch(r"[0-9a-fA-F]{24}", str(v or "").strip()))


def gecerli_barkod(kod):
    k = str(kod).strip()
    return k if k.isdigit() and 8 <= len(k) <= 14 else None


_CAKISMA_ONBELLEK = _P("_CAKISMA_ONBELLEK", lambda: {"zaman": 0.0, "kume": set()})


def _barkod_cakisanlar():
    """Rakamları ayıklanınca AYNI barkoda dönüşen farklı stok kodlarını bulur (ör. CLZ174-83034 ve CLZ17-483034 -> 17483034).
    Pazar yerleri barkodun benzersiz olmasını ister; çakışanlara benzersiz (hash) barkod verilir."""
    simdi = time.time()
    if simdi - _CAKISMA_ONBELLEK["zaman"] < 600:
        return _CAKISMA_ONBELLEK["kume"]
    kume = set()
    try:
        with closing(baglan()) as c:
            kodlar = [str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM urunler")]
        harita = {}
        for k in kodlar:
            if gecerli_barkod(k):
                continue
            t = "".join(ch for ch in k if ch.isdigit())
            if 8 <= len(t) <= 14:
                harita.setdefault(t, []).append(k)
        for lst in harita.values():
            if len(lst) > 1:
                kume.update(lst)
    except Exception:
        pass
    _CAKISMA_ONBELLEK.update({"zaman": simdi, "kume": kume})
    return kume


def sabit_barkod(kod, uret=False):
    """Aynı koddan her zaman aynı barkodu üretir (Python hash() KULLANILMAZ)."""
    g = gecerli_barkod(kod)
    if g:
        return g
    if not uret:
        return None
    temiz = "".join(ch for ch in str(kod) if ch.isdigit())
    if 8 <= len(temiz) <= 14 and str(kod) not in _barkod_cakisanlar():
        return temiz
    h = int(hashlib.md5(str(kod).encode()).hexdigest(), 16) % 10**9
    return f"869{h:09d}"


SON_PAKET = {"ok": [], "hata": []}  # son paketle() çağrısının başarılı/hatalı anahtarları


def paketle(kayitlar, paket, fn, ilerleme=None, ad="", durdur=0, bekle=0.0):
    """kayitlar: [(anahtar, veri)]. fn(veri_listesi) -> (basarili_mi, mesaj).
    Her paketin sonucu GERÇEK HTTP durumuna göre sayılır."""
    ok_k, hata_k, loglar = [], [], []
    ust_uste = 0
    toplam = max(1, -(-len(kayitlar) // paket))
    for no, i in enumerate(range(0, len(kayitlar), paket), 1):
        grup = kayitlar[i:i + paket]
        anahtarlar = [k for k, _ in grup]
        try:
            basari, mesaj = fn([v for _, v in grup])
        except Exception as e:
            basari, mesaj = False, f"İstek hatası: {e}"
        if not basari and str(mesaj).startswith("HIZ_LIMITI"):
            kalan = len(kayitlar) - i
            loglar.append(f"⏸️ {ad}: pazar yeri hız limiti (429). {kalan} kayıt sonraki turda gönderilecek. {mesaj[11:]}".strip())
            if ilerleme:
                ilerleme(1.0, loglar)
            break
        if basari:
            ok_k += anahtarlar
            ust_uste = 0
            loglar.append(f"✅ {ad} paket {no}/{toplam}: {len(grup)} kayıt. {mesaj}".strip())
        else:
            hata_k += anahtarlar
            ust_uste += 1
            loglar.append(f"❌ {ad} paket {no}/{toplam}: {len(grup)} kayıt BAŞARISIZ. {mesaj}".strip())
        if durdur and ust_uste >= durdur:
            kalan = len(kayitlar) - (i + len(grup))
            if kalan > 0:
                loglar.append(f"⛔ {ad}: üst üste {durdur} paket hata aldı, gönderim DURDURULDU. "
                              f"Gönderilmeyen kalan kayıt: {kalan}. Hata mesajını düzeltip tekrar deneyin.")
                if ilerleme:
                    ilerleme(1.0, loglar)
                break
        if ilerleme:
            ilerleme(no / toplam, loglar)
        if bekle and i + paket < len(kayitlar):
            time.sleep(bekle)
    SON_PAKET["ok"], SON_PAKET["hata"] = list(ok_k), list(hata_k)
    return ok_k, hata_k, loglar


def _sonuc(pid, ok_k, hata_k, loglar, atlanan=0, tukenen_atlanan=0):
    try:
        pazar_isaretle(pid, ok_k, hata_k)
    except Exception:
        pass
    if atlanan:
        loglar.append(f"ℹ️ {atlanan} ürün eksik bilgi (fiyat/barkod) nedeniyle atlandı.")
    if tukenen_atlanan:  # en tehlikeli durum: stoğu 0 olan ürün gönderilemedi, pazarda eski stokla satışta kalabilir
        mesaj_ = (f"{PAZAR_AD.get(pid, pid)}: {tukenen_atlanan} TÜKENEN ürünün stoğu fiyat/barkod bilgisi olmadığı için "
                  "pazar yerine GÖNDERİLEMEDİ; bu ürünler pazarda eski stokla satışta kalmış olabilir.")
        loglar.append("⚠️ " + mesaj_)
        log_yaz(PAZAR_AD.get(pid, pid), "UYARI", mesaj_)
        bildir(mesaj_, tekil=f"tukenen_atlandi:{pid}", bekleme_dk=120)
    return len(ok_k), len(hata_k), loglar


def https_yap(url):
    """http:// adreslerini https:// yapar (N11/HB/İdefix yalnızca https görsel kabul eder; çoğu CDN iki biçimi de sunar)."""
    u = str(url or "").strip()
    return "https://" + u[7:] if u.lower().startswith("http://") else u


def aciklama_temizle(ham, uzunluk=3000):
    """Tedarikçi açıklamasını düz metne çevirir (HTML etiketleri atılır, satır sonları korunur)."""
    s_ = html.unescape(str(ham if ham is not None else ""))
    if s_.strip().lower() in ("", "nan", "none", "null"):
        return ""
    s_ = re.sub(r"(?i)<\s*br\s*/?>|</\s*(p|li|div|h\d)\s*>", "\n", s_)
    s_ = re.sub(r"<[^>]+>", " ", s_)
    s_ = re.sub(r"[ \t\r\f\v\u00a0]+", " ", s_)
    s_ = "\n".join(x.strip() for x in s_.split("\n"))
    s_ = re.sub(r"\n{3,}", "\n\n", s_).strip()
    return s_[:uzunluk]


def aciklamalari_getir(barkodlar):
    """{barkod: açıklama} — yalnızca istenen barkodlar için okunur (ürün tablosuna açıklama konmaz: bellek)."""
    kodlar = [str(b) for b in barkodlar if str(b).strip()]
    out = {}
    if not kodlar:
        return out
    try:
        with closing(baglan()) as c:
            for i in range(0, len(kodlar), 500):
                parca = kodlar[i:i + 500]
                for b_, m_ in c.execute(f"SELECT barkod, metin FROM urun_aciklama WHERE barkod IN ({','.join('?' * len(parca))})", parca):
                    if m_:
                        out[str(b_)] = m_
    except Exception:
        pass
    return out


def ek_gorselleri_getir(barkodlar):
    kodlar = [str(b) for b in barkodlar if str(b).strip()]
    out = {}
    if not kodlar:
        return out
    try:
        with closing(baglan()) as c:
            for i in range(0, len(kodlar), 500):
                parca = kodlar[i:i + 500]
                for b_, m_ in c.execute(f"SELECT barkod, urller FROM urun_gorsel WHERE barkod IN ({','.join('?' * len(parca))})", parca):
                    if m_:
                        out[str(b_)] = m_
    except Exception:
        pass
    return out


def gorsel_dizisi(r, ilk, en_fazla=8):
    """[ana görsel] + tedarikçinin ek görselleri (https, tekrarsız)."""
    out = [ilk] if ilk else []
    for u in str(r.get("gorsel_ek") or "").split("|"):
        u = https_yap(u.strip())
        if u.startswith("https") and " " not in u and "hata" not in u.lower() and u not in out:
            out.append(u)
    return out[:en_fazla]


def kayit_listesi(df, aciklama=False):
    """aciklama=True: ürün oluşturma yüklerinde tedarikçi açıklaması r['aciklama'] olarak eklenir."""
    if df.empty:
        return []
    k_ = df.to_dict("records")
    if aciklama:
        ac_ = aciklamalari_getir([r.get("barkod") for r in k_])
        gz_ = ek_gorselleri_getir([r.get("barkod") for r in k_])
        for r in k_:
            m_ = ac_.get(str(r.get("barkod")))
            if m_:
                r["aciklama"] = m_
            g_ = gz_.get(str(r.get("barkod")))
            if g_:
                r["gorsel_ek"] = g_
    return k_


def aciklama_sec(r, ad, uzun=3000):
    """Pazar yerine gidecek açıklama: tedarikçi açıklaması varsa o, yoksa ürün adı."""
    t_ = aciklama_temizle(r.get("aciklama"), uzun)
    return t_ if len(t_) >= 10 else ad


def gorsel_calisiyor_mu(url, zaman=8):
    """Görsel adresi gerçekten bir resim döndürüyor mu (HEAD, olmazsa küçük GET)?"""
    try:
        r = requests.head(url, timeout=zaman, allow_redirects=True)
        if r.status_code in (403, 405, 501):
            r = requests.get(url, timeout=zaman, stream=True)
            r.close()
        ct = str(r.headers.get("Content-Type", "")).lower()
        # HB yalnızca jpg/jpeg/png kabul eder; webp/gif/svg 'geçerli bir görsel yer almalıdır' diye reddedilir
        return r.status_code == 200 and (ct.split(";")[0].strip() in ("image/jpeg", "image/jpg", "image/png") or not ct)
    except Exception:
        return False


def gorselleri_dogrula(url_listesi, isci=16):
    """{url: True/False} — aynı adres bir kez denenir."""
    from concurrent.futures import ThreadPoolExecutor
    tek = list(dict.fromkeys(u for u in url_listesi if u))
    with ThreadPoolExecutor(max_workers=isci) as ex:
        return dict(zip(tek, ex.map(gorsel_calisiyor_mu, tek)))


def hb_kaldir_xlsx(sku_listesi):
    """HB 'Ürünleri envanterden kaldır' şablonu: 'Listelerim' sayfası, A1 'SKU', altında HB SKU'ları (HBV…/HBCV…)."""
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ac = wb.active
    ac.title = "Açıklamalar"
    ac.append([None, 'Uyarı: Örnek toplu ürün silme şablonunuz, "Listelerim" sheet\'i içerisinde bulunmaktadır.', None])
    ac.append(["Excel Adı", "Karşılığı", "Örnek"])
    ac.append(["SKU", "Hepsiburada tarafından her ürün için birbirinden farklı olarak verilen ürün numaralarını ifade eder. \nSilmek istediğiniz skuları alt alta ekleme yapınız.", "HBV00007987"])
    ws = wb.create_sheet("Listelerim")
    ws.append(["SKU"])
    for x_ in sku_listesi:
        ws.append([x_])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


HB_ICERIK_BASLIK = ["HB Ürün Kodu (SKU)", "Ürün Adı", "Ürün Açıklaması"] + [f"Görsel {i}" for i in range(1, 11)] + ["Video", "Marka", "Marka Tescil Belgesi Linki"]


def hb_icerik_dosyasi(esle_df, hb_kol, mer_kol, ayar, onek="", dogrula=True):
    """HB 'Ürün bilgisi güncelle' şablonu: HB SKU + panelin açıklaması + görselleri. Ürün adı BOŞ bırakılır (ad değişikliği tüm satıcıları etkiler).
    esle_df: HB'nin ürün/ilan dışa aktarımı (HB SKU ve satıcı stok kodu sütunlarıyla). Dönüş: (satır listesi, bulunamayan sayısı)."""
    esle = {}
    for h_, m_ in zip(esle_df[hb_kol].astype(str), esle_df[mer_kol].astype(str)):
        h_, m_ = h_.strip(), m_.strip()
        if h_ and m_ and h_.lower() != "nan" and m_.lower() != "nan":
            esle[m_] = h_
    if not esle:
        return [], 0
    barkod_map = {}
    for m_ in esle:
        b_ = m_[len(onek):] if onek and m_.startswith(onek) else m_
        barkod_map[b_] = m_
    kodlar = list(barkod_map)
    df_ = []
    with closing(baglan()) as c:
        for i in range(0, len(kodlar), 500):
            p_ = kodlar[i:i + 500]
            df_.append(pd.read_sql(f"SELECT * FROM urunler WHERE barkod IN ({','.join('?' * len(p_))})", c, params=p_))
    df = pd.concat(df_, ignore_index=True) if df_ else pd.DataFrame()
    if df.empty:
        return [], len(esle)
    df = df.drop_duplicates("barkod")
    satirlar = []
    kayitlar = kayit_listesi(df, True)
    gecerli = {}
    if dogrula:  # HB 'geçerli bir görsel yer almalıdır' diyerek TÜM görsel setini reddediyor: bozuk adresleri baştan ele
        gecerli = gorselleri_dogrula([u for r in kayitlar for u in gorsel_dizisi(r, https_yap(str(r.get("gorsel", "")).strip()), 10)
                                      if not re.search(r"\.(webp|gif|svg|avif)(\?|$)", u.lower())])
    for r in kayitlar:
        mer = barkod_map.get(str(r.get("barkod")))
        hb_sku = esle.get(mer, "")
        if not hb_sku:
            continue
        ac_ = aciklama_temizle(r.get("aciklama"), 2500)
        gorseller = gorsel_dizisi(r, https_yap(str(r.get("gorsel", "")).strip()), 10)
        gorseller = [u for u in gorseller if not re.search(r"\.(webp|gif|svg|avif)(\?|$)", u.lower())]  # HB: yalnızca jpg/png
        if dogrula:
            gorseller = [u for u in gorseller if gecerli.get(u)]
        if len(ac_) < 10 and len(gorseller) < 2:
            continue  # tedarikçide de içerik yoksa güncellenecek bir şey yok
        satir = [hb_sku, "", ac_ if len(ac_) >= 10 else ""] + gorseller + [""] * (10 - len(gorseller)) + ["", "", ""]
        satirlar.append(satir)
    return satirlar, len(esle) - len(satirlar)


def hb_icerik_xlsx(satirlar):
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ürün Bilgileri Güncelleme"
    ws.append(HB_ICERIK_BASLIK)
    for s_ in satirlar:
        ws.append([(None if (isinstance(v_, str) and v_ == "") else v_) for v_ in s_])  # boş metin hücresi yerine gerçekten boş hücre (HB şablonundaki gibi)
    ep = wb.create_sheet("Export Properties")
    ep.append(["Export Type", "TICKET_PRODUCT_INFOS_EXPORT"])
    ep.append(["Product Type ID", ""])
    ep.append(["Template Version", "20261130"])
    ep.sheet_state = "hidden"  # HB'nin kendi şablonunda bu sayfa gizli
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


# --------------------------------------------------------------------------
# Trendyol
# --------------------------------------------------------------------------
TY_BASE = "https://apigw.trendyol.com/integration"


def trendyol_header(seller, key, secret):
    tok = base64.b64encode(f"{key}:{secret}".encode()).decode()
    return {
        "Authorization": f"Basic {tok}",
        "User-Agent": f"{seller} - SelfIntegration",
        "Content-Type": "application/json",
    }


def trendyol_siparisler(seller, key, secret, durum="Created", boyut=50, sayfa_siniri=4):
    sonuc = []
    for sayfa in range(sayfa_siniri):
        r = http(
            "GET", f"{TY_BASE}/order/sellers/{seller}/orders",
            params={"status": durum, "size": boyut, "page": sayfa, "orderByField": "PackageLastModifiedDate", "orderByDirection": "DESC"},
            headers=trendyol_header(seller, key, secret), timeout=30,
        )
        r.raise_for_status()
        icerik = r.json().get("content", []) or []
        sonuc += icerik
        if len(icerik) < boyut:
            break
    return sonuc


def trendyol_guncelle(ayar, df, ilerleme=None):
    s, k, x = (kimlik(ayar, a) for a in ("trendyol_seller_id", "trendyol_key", "trendyol_secret"))
    kayit, atlanan, tukenen_atlanan = [], 0, 0
    son = son_fiyatlar("trendyol")
    for r in kayit_listesi(df):
        fiyat = fiyat_belirle(r, son)
        stok = int(min(max(_i(r.get("stok")), 0), 20000))
        b = str(r["barkod"])
        govde = {"barcode": b, "quantity": stok}
        if fiyat > 0:
            govde["salePrice"] = fiyat
            govde["listPrice"] = fiyat
        elif stok > 0:
            atlanan += 1  # fiyatsız ve stoklu ürün satışa açılmaz
            continue
        # fiyatsız + stok 0: yalnız stok (0) gider; ürün satıştan kalkar
        kayit.append((b, govde))

    def gonder(grup):
        r = http("POST", f"{TY_BASE}/inventory/sellers/{s}/products/price-and-inventory",
                 json={"items": grup}, headers=trendyol_header(s, k, x), timeout=60)
        return r.status_code == 200, yanit_ozet(r)

    ok_k, hata_k, loglar = paketle(kayit, 1000, gonder, ilerleme, "Trendyol")
    return _sonuc("trendyol", ok_k, hata_k, loglar, atlanan)


# --------------------------------------------------------------------------
# N11
# --------------------------------------------------------------------------
N11_BASE = "https://api.n11.com"


def n11_header(key, secret):
    return {"appKey": key, "appSecret": secret, "Content-Type": "application/json"}


def n11_siparisler(key, secret, durum, sayfa_siniri=3):
    sonuc = []
    for sayfa_ in range(sayfa_siniri):
        r = http(
            "GET", f"{N11_BASE}/rest/delivery/v1/shipmentPackages",
            params={"status": durum, "page": sayfa_, "size": 100, "orderByDirection": "DESC"},
            headers=n11_header(key, secret), timeout=60,
        )
        r.raise_for_status()
        icerik = r.json().get("content") or []
        sonuc += icerik
        if len(icerik) < 100:
            break
    return sonuc


def n11_guncelle(ayar, df, ilerleme=None):
    key, secret = kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret")
    kayit, atlanan, tukenen_atlanan = [], 0, 0
    son = son_fiyatlar("n11")
    for r in kayit_listesi(df):
        fiyat = fiyat_belirle(r, son)
        stok = max(_i(r.get("stok")), 0)
        if fiyat <= 0 and stok == 0:
            fiyat = 999.0  # son fiyat bilinmiyor (yeniden başlatma sonrası): stok 0 yine de gitsin; satılamaz, sonraki normal gönderimde fiyat düzelir
        if fiyat <= 0:
            atlanan += 1
            if stok == 0:
                tukenen_atlanan += 1
            continue
        kod = str(r["barkod"])
        kayit.append((kod, {
            "stockCode": kod, "listPrice": fiyat, "salePrice": fiyat,
            "quantity": stok, "currencyType": "TL",
        }))

    def gonder(grup):
        r = http("POST", f"{N11_BASE}/ms/product/tasks/price-stock-update",
                 json={"payload": {"integrator": "SahEntegre", "skus": grup}},
                 headers=n11_header(key, secret), timeout=120)
        return r.status_code == 200, yanit_ozet(r)

    ok_k, hata_k, loglar = paketle(kayit, 1000, gonder, ilerleme, "N11")
    return _sonuc("n11", ok_k, hata_k, loglar, atlanan, tukenen_atlanan)


_N11_SEMA = _P("_N11_SEMA", lambda: {})  # categoryId -> (zaman, zorunlu özellik listesi)
N11_NOTR = {"diger", "belirtilmemis", "standart", "tek ebat", "tek beden", "cok renkli", "karisik", "std", "ayarlanabilir", "universal", "genel"}


def n11_zorunlu_ozellikler(ayar, cid):
    """Kategorinin ZORUNLU özellikleri (önbellekli). Hata olursa None (çağıran eski genel listeye döner)."""
    cid = str(cid)
    o = _N11_SEMA.get(cid)
    if o and time.time() - o[0] < 6 * 3600:
        return o[1]
    try:
        kod, j, _ = n11_kategori_sema(ayar, cid)
    except Exception:
        return None
    if kod != 200 or not isinstance(j, dict):
        return None
    zor = [x for x in (j.get("categoryAttributes") or []) if isinstance(x, dict) and x.get("isMandatory")]
    _N11_SEMA[cid] = (time.time(), zor)
    return zor


def n11_degerler(oz):
    out = []
    for v in (oz.get("attributeValues") or []):
        if isinstance(v, dict):
            ad = v.get("value") or v.get("name") or v.get("valueName") or ""
            vid = v.get("id") if v.get("id") is not None else v.get("valueId")
            if ad and vid is not None:
                out.append((str(ad), vid))
    return out


def _n11_n(x):
    return tr_norm(x).translate(str.maketrans("ğçşöüı", "gcsoui"))


_N11_NV = _P("_N11_NV", dict)  # id(özellik) -> (özellik, hazır eşleştirme tabloları)


def _n11_oz_hazirla(oz):
    """Bir özelliğin değer listesini (yüzlerce/binlerce) BİR kez normalleştirir; ürün başına yeniden hesaplanmaz (55 bin ürün x binlerce değer saatler sürüyordu)."""
    o = _N11_NV.get(id(oz))
    if o is not None and o[0] is oz:
        return o[1]
    tek, cok, notr_vid = {}, [], None
    for vad, vid in n11_degerler(oz):
        nv = _n11_n(vad).strip()
        if notr_vid is None and nv in N11_NOTR:
            notr_vid = vid
        if len(nv) < 3:
            continue
        if any(ch.isspace() for ch in nv):
            cok.append((nv, f" {nv} ", len(nv), vid))
        else:
            tek.setdefault(nv, []).append((len(nv), vid))
    veri = (bool(tek or cok or notr_vid is not None), tek, cok, notr_vid)
    _N11_NV[id(oz)] = (oz, veri)
    return veri


def n11_ozellik_sec(zorunlu, baslik, notr_kullan=True):
    """Ürün başlığından kategorinin zorunlu özelliklerini doldurur. Dönüş: (özellik_listesi, eksik_özellik_adları)."""
    b = " " + _n11_n(baslik) + " "
    kelimeler = set(b.split())
    atr, eksik = [], []
    for oz in zorunlu:
        aid = oz.get("attributeId")
        ad = str(oz.get("attributeName") or aid)
        secim = None
        _v, tek, cok, notr_vid = _n11_oz_hazirla(oz)  # değer listesi her ürün için değil, özellik başına bir kez işlenir
        if _v:
            bulunan = []
            for w in kelimeler:
                if w in tek:
                    bulunan.extend(tek[w])
            for nv, nvb, uzn, vid in cok:
                if nvb in b:
                    bulunan.append((uzn, vid))
            en = None
            if bulunan:
                uz = max(x[0] for x in bulunan)
                en_list = {x[1] for x in bulunan if x[0] == uz}
                if len(en_list) == 1:  # aynı uzunlukta birden çok farklı eşleşme (örn. hem Kadın hem Erkek) belirsizdir: tahmin etme
                    en = (uz, next(iter(en_list)))
            if en:
                secim = {"id": aid, "valueId": en[1]}
            elif notr_kullan and notr_vid is not None:
                secim = {"id": aid, "valueId": notr_vid}
        if secim:
            atr.append(secim)
        else:
            eksik.append(ad)
    return atr, eksik


def varyant_eki_at(ad, r):
    """Ürüne ait beden/renk grubu varsa (aynı grupta başka varyantlar tek sayfada toplanacağı için) başlıktaki ' - Beden: S' ekini kaldırır."""
    if not str(r.get("grup") or "").strip():
        return ad
    t = re.sub(r"(\s+-\s+[^-:]{1,20}:\s*[^-]{1,40})+$", "", ad).strip()
    return t or ad


def olusturma_stok_ayarla(ayar, pid, df):
    """Yeni ürün oluşturma yolunda (pazara_gonder dışında) stok: kara liste/tedarikçi kapatma, zarar koruması, güvenlik payı, pazar stok tavanı, acil durdur."""
    if df is None or df.empty or "stok" not in df.columns:
        return df
    df = df.copy()
    kara = kara_liste_maskesi(ayar, df) | stok_sifir_maskesi(ayar, df)
    _pts = [str(x) for x in ((ayar.get("pazar_ted_sifir") or {}).get(pid) or [])]
    if _pts and "tedarikci" in df.columns:
        kara = kara | df["tedarikci"].astype(str).isin(_pts)
    _ks = {str(x) for x in ((ayar.get("pazar_kat_sifir") or {}).get(pid) or [])}
    if _ks and "barkod" in df.columns:
        kara = kara | df["barkod"].astype(str).isin(_ks)
    if kara.any():
        df.loc[kara, "stok"] = 0
    if ayar.get("zarar_korumasi", True) and "alis_fiyati" in df.columns and "satis_fiyati" in df.columns:
        zarar = (df["alis_fiyati"].map(_f) > 0) & (df["satis_fiyati"].map(_f) <= df["alis_fiyati"].map(_f) * 1.03) & (df["stok"].map(_i) > 0)
        if zarar.any():
            df.loc[zarar, "stok"] = 0
    pay, tavan, acil = _i(ayar.get("stok_guvenlik_payi")), _i(ayar.get("pazar_stok_tavani")), bool(ayar.get("acil_durdur"))
    sk = df["stok"].map(_i).clip(lower=0)
    if pay > 0:
        sk = (sk - pay).clip(lower=0)
    if tavan > 0:
        sk = sk.clip(upper=tavan)
    if acil:
        sk = sk * 0
    df["stok"] = sk.astype(int)
    return df


def n11_uretilmis_barkod(kod, tuz=""):
    """Gerçek barkodu olmayan ürün için benzersiz, GEÇERLİ (EAN-13 sağlama haneli) barkod üretir. Gerçek barkod aynen kalır.
    N11'in başka satıcıların kataloğundaki ürünle başlık/görselden eşleştirip kategoriyi değiştirmesini önlemek için TEST amaçlı (ayar: n11 'barkod_uret')."""
    g = gecerli_barkod(kod)
    if g:
        return g
    h = int(hashlib.md5((f"n11|{kod}|{tuz}").encode()).hexdigest(), 16) % 10**9
    on2 = f"869{h:09d}"
    top = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(on2))
    return on2 + str((10 - top % 10) % 10)


def n11_urun_listesi(df, ayar):
    pa = pa_al(ayar, "n11")
    cat_varsayilan = _i(pa.get("category_id"))
    atr = pa.get("attributes") or []
    sablon = str(pa.get("shipment_template", "") or "").strip()
    if not sablon:
        raise ValueError("N11 için 'Kargo şablonu' ayarı boş. Genel Ayarlar'dan girin.")
    liste, atlanan = [], 0
    _yk_n11 = str(pa.get("yasakli_kelimeler", "") or "").replace("\n", ",").split(",")  # N11 'Bu kelimeler yasaklıdır' hatası için ek liste
    oto_oz = bool(pa.get("ozellik_oto", True))   # zorunlu özellikleri kategoriye göre otomatik doldur
    notr = bool(pa.get("ozellik_notr", True))
    kayitlar_ = kayit_listesi(df, True)
    sema = {}
    if oto_oz:
        from concurrent.futures import ThreadPoolExecutor
        kats = sorted({_i(kat_sec(pa, ayar, r.get("kategori"), "n11", r.get("barkod"))) for r in kayitlar_} - {0})
        with ThreadPoolExecutor(max_workers=8) as ex:
            for c_, z_ in zip(kats, ex.map(lambda c: n11_zorunlu_ozellikler(ayar, c), kats)):
                sema[c_] = z_
    eksik_say, eksik_ornek = Counter(), {}
    for r in kayitlar_:
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        fiyat = round(_f(r.get("satis_fiyati")), 2)
        cat = _i(kat_sec(pa, ayar, r.get("kategori"), "n11", r.get("barkod")))
        if not gorsel.startswith("https") or fiyat <= 0 or not kod or cat <= 0:
            atlanan += 1
            continue
        ad = str(r["urun_adi"]).strip()
        atr_u = atr
        if oto_oz and sema.get(cat) is not None:
            atr_u, eksik_ = n11_ozellik_sec(sema[cat], ad + " " + str(r.get("kategori") or "").replace(">>>", " "), notr)
            if eksik_:  # zorunlu özellik doldurulamadı: N11 zaten reddedecek, hiç göndermeyip nedenini göster
                atlanan += 1
                for e_ in eksik_:
                    eksik_say[e_] += 1
                    eksik_ornek.setdefault(e_, kod)
                continue
        u_ = {
            "title": yasakli_temizle(((str(pa.get("n11_baslik_on", "") or "").strip() + " ") if str(pa.get("n11_baslik_on", "") or "").strip() else "") + varyant_eki_at(ad, r) + ((" " + str(pa.get("n11_baslik_son", "") or "").strip()) if str(pa.get("n11_baslik_son", "") or "").strip() else ""), _yk_n11)[:100], "description": yasakli_temizle(aciklama_sec(r, varyant_eki_at(ad, r)), _yk_n11), "categoryId": cat, "currencyType": "TL",
            "productMainId": (str(r.get("grup") or "").strip() or kod), "preparingDay": _i(pa.get("preparing_day"), 3) or 3,
            "shipmentTemplate": sablon, "stockCode": kod,
            "barcode": (n11_uretilmis_barkod(kod, str(pa.get("barkod_tuz", "") or "")) if pa.get("barkod_uret") else gecerli_barkod(kod)), "quantity": max(_i(r.get("stok")), 0),
            "images": [{"url": u_, "order": i_ + 1} for i_, u_ in enumerate(gorsel_dizisi(r, gorsel, 8))], "attributes": atr_u,
            "salePrice": fiyat, "listPrice": fiyat, "vatRate": _i(pa.get("kdv"), 20),
        }
        liste.append({k_: v_ for k_, v_ in u_.items() if v_ is not None})  # null alanlar N11'de doğrulama hatası verebilir
    try:
        st.session_state["n11_oz_eksik"] = (dict(eksik_say), eksik_ornek)
    except Exception:
        pass
    return liste, atlanan


def n11_urun_gonder(ayar, liste, ilerleme=None):
    h = n11_header(kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret"))
    kayit = [(u["stockCode"], u) for u in liste]

    def gonder(grup):
        r = http("POST", f"{N11_BASE}/ms/product/tasks/product-create", headers=h, timeout=120, tries=2,
                 json={"payload": {"integrator": "SahEntegre", "skus": grup}})
        ozet = yanit_ozet(r)
        ok = r.status_code == 200
        try:
            j = r.json()
        except Exception:
            j = None
        if isinstance(j, dict):
            if j.get("errors"):
                ok = False  # HTTP 200 olsa bile gövdede hata varsa başarılı sayma
            tid = j.get("id") or j.get("taskId")
            if not tid and isinstance(j.get("data"), dict):
                tid = j["data"].get("id") or j["data"].get("taskId")
            if tid and ok:
                n11_takip_ekle(tid)
                ozet += f" | görev no: {tid} (kabul = ürün onayı değildir; sonucu 'N11 görev sonucu'ndan sorgulayın)"
        return ok, ozet

    ok_k, hata_k, loglar = paketle(kayit, 100, gonder, ilerleme, "N11", durdur=6)
    return len(ok_k), len(hata_k), loglar


def n11_gorev_ozet(j):
    """N11 görev yanıtından (biçimi bilinmediği için genel tarama) durum sayıları ve en sık hata mesajları."""
    durum, mesaj = Counter(), Counter()
    ornek = {}

    def gez(x, bag=None):
        if isinstance(x, dict):
            d = str(x.get("importStatus") or x.get("status") or x.get("state") or "").strip()
            ms = []
            for k in ("reasons", "reason", "errors", "error", "message", "errorMessage", "failReasons", "failReason", "importMessages", "validationResults", "rejectReasonsMessages"):
                v = x.get(k)
                if isinstance(v, str) and v.strip():
                    ms.append(v.strip())
                elif isinstance(v, list):
                    for e in v:
                        ms.append(str(e.get("message") or e.get("reason") or e) if isinstance(e, dict) else str(e))
            kod = str(x.get("itemCode") or x.get("stockCode") or x.get("merchantSku") or x.get("sku") or "")
            if d and (ms or kod):
                durum[d] += 1
            for m in ms:
                if m.strip().lower().startswith("başarıyla"):  # başarı mesajı ret nedeni değildir
                    continue
                mesaj[m[:220]] += 1
                ornek.setdefault(m[:220], kod)
            _mesaj_anahtar = ("reasons", "reason", "errors", "error", "message", "errorMessage", "failReasons", "failReason", "importMessages", "validationResults", "rejectReasonsMessages")
            for k_, v in x.items():
                if k_ not in _mesaj_anahtar and isinstance(v, (dict, list)):
                    gez(v)
        elif isinstance(x, list):
            for e in x:
                gez(e)

    gez(j)
    return durum, mesaj, ornek


def n11_onerilen_kategoriler(j):
    """Görev sonucundaki 'ürününüzü <ID> idli <ad> kategorisinde önerebilirsiniz' mesajlarından {stok_kodu: (ID, ad)} çıkarır."""
    out = {}
    kal = re.compile(r"(\d{3,})\s*idli\s*(.+?)\s*kategorisinde", re.I | re.S)

    def gez(x):
        if isinstance(x, dict):
            kod = str(x.get("itemCode") or x.get("stockCode") or x.get("merchantSku") or x.get("sku") or "").strip()
            for v in x.values():
                if isinstance(v, str):
                    m = kal.search(v)
                    if m and kod:
                        out[kod] = (m.group(1), m.group(2).strip())
            for v in x.values():
                if isinstance(v, (dict, list)):
                    gez(v)
        elif isinstance(x, list):
            for e in x:
                gez(e)
    gez(j)
    return out


def n11_oneri_paneli(ayar, j, tid):
    oneri = n11_onerilen_kategoriler(j)
    if not oneri:
        return
    d = urunleri_oku()
    d["barkod"] = d["barkod"].astype(str)
    ana_harita = dict(zip(d["barkod"], d["kategori"].fillna("").astype(str).map(lambda k: k.split(">>>")[0].strip())))
    oylar = {}
    for kod, (cid, ad) in oneri.items():
        ana = ana_harita.get(kod)
        if ana:
            oylar.setdefault(ana, Counter())[(cid, ad)] += 1
    if not oylar:
        return
    st.markdown("**🎯 N11'in kendisi doğru kategoriyi önerdi** (reddedilen ürünler için):")
    satir = []
    for ana, c_ in oylar.items():
        (cid, ad), n = c_.most_common(1)[0]
        satir.append({"Tedarikçi kategorisi": ana, "N11'in önerdiği ID": cid, "N11'in önerdiği kategori": ad, "Ürün": sum(c_.values())})
    st.dataframe(pd.DataFrame(satir), hide_index=True)
    if gen(st.button, f"💾 Bu {len(satir)} kategori eşleştirmesini N11 için kaydet", key=f"n11_oneri_kaydet_{tid}"):
        pa = pa_al(ayar, "n11")
        esl = dict(pa.get("kategori_eslesme") or {})
        for r_ in satir:
            esl[r_["Tedarikçi kategorisi"]] = r_["N11'in önerdiği ID"]
        pa["kategori_eslesme"] = esl
        ayar_yaz(ayar)
        st.success(f"{len(satir)} kategori kaydedildi. Reddedilen ürünleri N11'den silip yeniden gönderin; eski eşleştirme eskisi gibi kalmasın diye gönderim öncesi 'Kategori kontrolü'ne bakın.")


def n11_kod_durumlari(j):
    """Görev yanıtındaki {stok_kodu: durum} (importStatus/status)."""
    out = {}

    def gez(x):
        if isinstance(x, dict):
            kod = str(x.get("itemCode") or x.get("stockCode") or x.get("merchantSku") or x.get("sku") or "").strip()
            d = str(x.get("importStatus") or x.get("status") or x.get("state") or "").strip()
            if kod and d:
                out[kod] = d
            for v in x.values():
                if isinstance(v, (dict, list)):
                    gez(v)
        elif isinstance(x, list):
            for e in x:
                gez(e)
    gez(j)
    return out


def n11_tum_gorevler_ozeti(ayar, en_fazla=300):
    """Takip edilen tüm N11 görevlerini paralel sorgular; durumları ve ret nedenlerini toplar."""
    from concurrent.futures import ThreadPoolExecutor
    tidler = list(reversed(kv_oku("takip:n11", []) or []))[:en_fazla]
    if not tidler:
        return None
    toplam_durum, toplam_mesaj, ornek = Counter(), Counter(), {}
    kayit, hatali, gorunen = 0, 0, set()
    son_durum = {}  # stok kodu -> EN YENİ görevdeki durum (tidler yeniden eskiye sıralı)

    def al(t):
        try:
            kod, j, _ = n11_gorev_sorgula(ayar, t)
            return t, kod, j
        except Exception:
            return t, 0, None
    with ThreadPoolExecutor(max_workers=6) as ex:
        for t, kod, j in ex.map(al, tidler):
            if kod != 200 or j is None:
                hatali += 1
                continue
            for k_, v_ in n11_kod_durumlari(j).items():
                son_durum.setdefault(k_, v_)
            d, m, o = n11_gorev_ozet(j)
            toplam_durum.update(d)
            toplam_mesaj.update(m)
            for k_, v_ in o.items():
                ornek.setdefault(k_, v_)
            try:
                kayit += len(j.get("content") or [])
            except Exception:
                pass
    return {"gorev": len(tidler), "hatali": hatali, "kayit": kayit, "durum": toplam_durum, "mesaj": toplam_mesaj, "ornek": ornek,
            "fail_kodlar": sorted(k for k, v in son_durum.items() if v.upper() == "FAIL"), "kod_say": len(son_durum)}


def n11_gorev_ozet_goster(ayar, tid):
    try:
        kod_, j_, ham_ = n11_gorev_sorgula(ayar, tid)
    except Exception as e:
        st.error(f"Görev sorgulanamadı: {e}")
        return
    (st.success if kod_ == 200 else st.error)(f"N11 görev {tid}: HTTP {kod_}")
    if j_ is None:
        st.code(ham_)
        return
    durum, mesaj, ornek = n11_gorev_ozet(j_)
    try:
        if isinstance(j_, dict) and isinstance(j_.get("content"), list):
            st.write(f"Bu görevde N11'in sonuç verdiği kayıt sayısı: **{len(j_['content'])}** "
                     f"(toplam {j_.get('totalElements', '?')}). Gönderdiğinizden azsa, N11 bazı ürünleri aynı barkod/ürün koduyla BİRLEŞTİRMİŞ olabilir.")
    except Exception:
        pass
    if durum:
        st.write("Durumlar: " + ", ".join(f"**{k}**: {n}" for k, n in durum.most_common()))
    if mesaj:
        st.error("N11'in ürünleri REDDETME nedenleri (en sık):")
        st.dataframe(pd.DataFrame([{"Neden": m, "Adet": n, "Örnek stok kodu": ornek.get(m, "")} for m, n in mesaj.most_common(15)]), hide_index=True)
        with st.expander("Mesajların tamamı (tabloda kesiliyorsa buradan okuyun)"):
            for m, n in mesaj.most_common(15):
                st.write(f"**{n} ürün** · örnek: `{ornek.get(m, '')}`")
                st.text(m)
        try:
            n11_oneri_paneli(ayar, j_, str(tid))
        except Exception as e:
            st.caption(f"Kategori önerisi okunamadı: {e}")
    elif durum:
        st.info("Hata mesajı görünmüyor; görev hâlâ işleniyor olabilir. Birkaç dakika sonra tekrar sorgulayın.")
    with st.expander("Ham yanıt"):
        st.json(j_)


def n11_takip_ekle(tid, en_fazla=300):
    liste = [str(x) for x in (kv_oku("takip:n11", []) or []) if str(x) != str(tid)]
    kv_yaz("takip:n11", (liste + [str(tid)])[-en_fazla:])


def n11_gorev_sorgula(ayar, tid):
    """N11 ürün görevi sonucu: POST /ms/product/task-details/page-query. Dönüş: (http_kod, json_ya_da_None, ham_metin)."""
    tid = str(tid or "").strip()
    if not tid.isdigit():
        raise ValueError("Görev no sayı olmalı.")
    h = n11_header(kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret"))
    r = http("POST", f"{N11_BASE}/ms/product/task-details/page-query", headers=h, timeout=60, tries=1,
             json={"taskId": int(tid), "pageable": {"page": 0, "size": 250}})
    try:
        j = r.json()
    except Exception:
        j = None
    ham = (r.text or "")[:4000]
    # 250'den fazla kayıt varsa diğer sayfaları da getir (eskiden yalnızca ilk 250 kayıt inceleniyordu)
    try:
        if r.status_code == 200 and isinstance(j, dict) and isinstance(j.get("content"), list):
            sayfa_say = int(j.get("totalPages") or 1)
            for pg in range(1, min(sayfa_say, 40)):
                r2 = http("POST", f"{N11_BASE}/ms/product/task-details/page-query", headers=h, timeout=60, tries=1,
                          json={"taskId": int(tid), "pageable": {"page": pg, "size": 250}})
                j2 = r2.json()
                if r2.status_code != 200 or not isinstance(j2, dict) or not isinstance(j2.get("content"), list):
                    break
                j["content"].extend(j2["content"])
    except Exception:
        pass
    return r.status_code, j, ham


# --------------------------------------------------------------------------
# İdefix
# --------------------------------------------------------------------------
ID_BASE = "https://merchantapi.idefix.com"


def idefix_header(ayar):
    key, secret = kimlik(ayar, "idefix_token"), kimlik(ayar, "idefix_secret")
    tok = base64.b64encode(f"{key}:{secret}".encode()).decode()
    return {"X-API-KEY": tok, "Content-Type": "application/json"}


def idefix_barkod(kod, ayar):
    k = str(kod).strip()
    g = gecerli_barkod(k)
    if g:
        return g
    return k if pa_al(ayar, "idefix").get("stok_kodu_barkod") else None


def idefix_guncelle(ayar, df, ilerleme=None):
    h, v = idefix_header(ayar), kimlik(ayar, "idefix_satici_id")
    kayit, atlanan, tukenen_atlanan = [], 0, 0
    son = son_fiyatlar("idefix")
    for r in kayit_listesi(df):
        bk = idefix_barkod(r["barkod"], ayar)
        fiyat = fiyat_belirle(r, son)
        stok = max(_i(r.get("stok")), 0)
        if bk and fiyat <= 0 and stok == 0:
            fiyat = 999.0  # son fiyat bilinmiyor: stok 0 yine de gitsin (satılamaz, sonraki normal gönderimde fiyat düzelir)
        if not bk or fiyat <= 0:
            atlanan += 1
            if bk and stok == 0:
                tukenen_atlanan += 1
            continue
        kayit.append((str(r["barkod"]), {
            "barcode": bk, "price": fiyat, "comparePrice": fiyat,
            "inventoryQuantity": stok,
        }))

    def gonder(grup):
        r = http("POST", f"{ID_BASE}/pim/catalog/{v}/inventory-upload", json={"items": grup}, headers=h, timeout=120)
        return r.status_code in (200, 201, 202), yanit_ozet(r)

    ok_k, hata_k, loglar = paketle(kayit, 500, gonder, ilerleme, "İdefix")
    return _sonuc("idefix", ok_k, hata_k, loglar, atlanan, tukenen_atlanan)


MARKA_ALANLARI = (("hb", "marka", "Hepsiburada marka adı"), ("ptt", "marka", "PTT AVM marka adı"),
                  ("idefix", "brand_id", "İdefix marka ID"), ("trendruum", "brand_id", "Trendruum marka ID"),
                  ("pazarama", "brand_id", "Pazarama marka ID"))


def tedarikci_marka(ayar, tedarikci, pid, alan, varsayilan=""):
    """Tedarikçiye özel marka tanımlıysa onu, yoksa pazar yerinin genel markasını döndürür."""
    bilgi = (ayar.get("tedarikciler") or {}).get(str(tedarikci)) or {}
    v = ((bilgi.get("markalar") or {}).get(pid) or {}).get(alan)
    v = str(v).strip() if v is not None else ""
    return v or str(varsayilan or "").strip()


def tedarikci_marka_var_mi(ayar, pid, alan):
    return any(str((((b or {}).get("markalar") or {}).get(pid) or {}).get(alan) or "").strip()
               for b in (ayar.get("tedarikciler") or {}).values())


def idefix_urun_listesi(df, ayar):
    pa = pa_al(ayar, "idefix")
    brand_gen = _i(pa.get("brand_id"))
    if brand_gen <= 0 and not tedarikci_marka_var_mi(ayar, "idefix", "brand_id"):
        raise ValueError("İdefix için 'Marka ID' ayarı boş. Genel Ayarlar'dan ya da tedarikçi ayarından girin.")
    cat_varsayilan = _i(pa.get("category_id"))
    atr = pa.get("attributes") or []
    kdv = _i(pa.get("kdv"), 20)
    sure = _i(pa.get("teslim_suresi"), 3) or 1
    liste, atlanan = [], 0
    for r in kayit_listesi(df, True):
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        bk = idefix_barkod(kod, ayar)
        fiyat = round(_f(r.get("satis_fiyati")), 2)
        cat = _i(kat_sec(pa, ayar, r.get("kategori"), "idefix", r.get("barkod")))
        brand = _i(tedarikci_marka(ayar, r.get("tedarikci"), "idefix", "brand_id", pa.get("brand_id")))
        if not gorsel.startswith("https") or fiyat <= 0 or not bk or cat <= 0 or brand <= 0:
            atlanan += 1
            continue
        ad = str(r["urun_adi"]).strip()
        liste.append({
            "barcode": bk, "title": ad[:250], "productMainId": kod, "brandId": brand,
            "categoryId": cat, "inventoryQuantity": max(_i(r.get("stok")), 0),
            "vendorStockCode": kod, "description": aciklama_sec(r, ad), "price": fiyat, "comparePrice": fiyat,
            "vatRate": kdv, "deliveryDuration": sure, "deliveryType": "regular",
            "images": [{"url": u_} for u_ in gorsel_dizisi(r, gorsel, 8)], "attributes": atr,
        })
    return liste, atlanan


def idefix_gonder(ayar, liste, ilerleme=None):
    h, v = idefix_header(ayar), kimlik(ayar, "idefix_satici_id")
    kayit = [(u["vendorStockCode"], u) for u in liste]

    def gonder(grup):
        r = http("POST", f"{ID_BASE}/pim/pool/{v}/create", json={"products": grup}, headers=h, timeout=120, tries=2)
        ok = r.status_code in (200, 201, 202)
        ozet = yanit_ozet(r)
        if ok:
            b = idefix_batch_id(r.text)
            if b:
                def _d(a, b=b):
                    takip = a.setdefault("idefix_takip", [])
                    takip.append(b)
                    del takip[:-50]
                ayar_kismi_yaz(_d, ayar)
                log_yaz("İdefix", "OK", f"Ürün yükleme batchRequestId: {b} (kabul = ürün onayı değildir; sonucu sorgulayın)")
                ozet += f" | batchRequestId: {b}"
            else:
                ozet += " | UYARI: batchRequestId dönmedi, sonuç sorgulanamaz"
        return ok, ozet

    ok_k, hata_k, loglar = paketle(kayit, 100, gonder, ilerleme, "İdefix", durdur=3)
    return len(ok_k), len(hata_k), loglar


IDEFIX_HATA = {
    "VENDOR_RETURN_ADDRESS_NOT_CORRECT": "İade adresi sistemdekiyle uyuşmuyor",
    "PRODUCT_IMAGE_MANDATORY_ONCREATE": "Ürün görseli zorunlu",
    "DATA_PARSE_ERROR": "Gönderilen veri okunamadı (biçim hatası)",
    "NO_BATCH_ID_EXIST": "Hatalı batch kimliği",
    "PRODUCT_POOL_ALREADY_EXIST": "Ürün zaten havuzunuzda var",
    "CATEGORY_FAILED_TO_MATCH": "Kategori eşleşmedi",
    "CATALOG_CATEGORY": "Ürün katalogda var; kategori katalogdakine göre belirlenir",
    "PRODUCT_BARCODE_NOT_EXIST": "Barkod İdefix kataloğunda yok",
    "VENDOR_CATEGORY_ACCESS_DENIED": "Bu kategoriye ürün ekleme yetkiniz yok",
    "BRAND_EXCLUSIVE_NOT_AUTHORIZED": "Bu markaya ürün ekleme yetkiniz yok",
    "PRODUCT_NOT_FOUND": "Barkod ürün havuzunuzda yok",
    "NO_PRICE": "Fiyat yok",
    "VENDOR_BRAND_ACCESS_DENIED": "Bu markaya ürün ekleme yetkiniz yok (Marka ID yanlış ya da marka yetkisi gerekli)",
    "CATALOG_PRICE_LOCKED": "Fiyat kilitli (İdefix destek ile görüşün)",
}
IDEFIX_DURUM = {
    "waiting_vendor_approve": "Onayınızı bekliyor (katalogda var)",
    "not_matched": "Katalogda eşleşmedi, İdefix inceliyor",
    "ready_for_sale": "Satışa hazır",
    "platform_declined": "İdefix reddetti",
    "auto_matched": "Otomatik eşleşti",
    "manuel_matched": "Elle eşleşti",
    "decline": "Hata (yüklenemedi)",
}


def idefix_sebep_kodlari(v, derinlik=0):
    """failureReasons metin, liste ya da {message, description} sozlugu olabilir; hata kodlarini duz listeler."""
    if derinlik > 4 or v in (None, "", [], {}):
        return []
    if isinstance(v, str):
        return [k.strip() for k in re.split(r"[,;\s]+", v) if k.strip()]
    if isinstance(v, dict):
        cikti = []
        for a in ("message", "code", "reason", "description"):
            cikti += idefix_sebep_kodlari(v.get(a), derinlik + 1)
        return cikti
    if isinstance(v, (list, tuple)):
        cikti = []
        for e in v:
            cikti += idefix_sebep_kodlari(e, derinlik + 1)
        return cikti
    return [str(v)]


def idefix_batch_id(metin):
    m = re.search(r'"batchRequestId"\s*:\s*"([^"]+)"', metin or "")
    return m.group(1) if m else ""


def idefix_batch_sorgula(ayar, batch_id):
    v = kimlik(ayar, "idefix_satici_id")
    if not v:
        raise ValueError("İdefix Satıcı ID (vendorId) kayıtlı değil.")
    r = http("GET", f"{ID_BASE}/pim/pool/{urllib.parse.quote(str(v), safe='')}/batch-result/{urllib.parse.quote(str(batch_id).strip(), safe='')}",
             headers=idefix_header(ayar), timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:4000]


def idefix_sonuc_ozet(j):
    """batch-result yanitini okunur satirlara cevirir (alan adlari esnek okunur)."""
    ogeler = []
    if isinstance(j, dict):
        for a in ("items", "products", "data", "results"):
            if isinstance(j.get(a), list):
                ogeler = j[a]
                break
    elif isinstance(j, list):
        ogeler = j
    satirlar, sayim = [], {}
    for x in ogeler:
        if not isinstance(x, dict):
            continue
        durum = str(x.get("poolState") or x.get("status") or x.get("state") or "").strip()
        kodlar = idefix_sebep_kodlari(x.get("failureReasons") or x.get("failureReason") or x.get("errors") or "")
        sebep_tr = "; ".join(IDEFIX_HATA.get(k.split(":")[0], k) for k in kodlar)
        mp = x.get("matchedProduct") if isinstance(x.get("matchedProduct"), dict) else {}
        anahtar = durum.lower().replace(" ", "_")
        satirlar.append({
            "Barkod": str(x.get("barcode") or x.get("vendorStockCode") or ""),
            "Ürün": str(x.get("title") or x.get("name") or "")[:60],
            "Durum": IDEFIX_DURUM.get(anahtar, durum),
            "Hata sebebi": sebep_tr,
            "Eşleşen İdefix ürünü": str(mp.get("name") or ""),
            "_durum": anahtar,
        })
        sayim[IDEFIX_DURUM.get(anahtar, durum) or "Bilinmiyor"] = sayim.get(IDEFIX_DURUM.get(anahtar, durum) or "Bilinmiyor", 0) + 1
    ust = str(j.get("status") or "") if isinstance(j, dict) else ""
    return {"ust": ust, "satirlar": satirlar, "sayim": sayim}


def idefix_onayla(ayar, barkodlar):
    """Katalogda eslesen (waiting_vendor_approve) urunleri onaylar: POST /pim/pool/{vendorId}/approve-item."""
    h, v = idefix_header(ayar), kimlik(ayar, "idefix_satici_id")
    kayit = [(str(b), {"barcode": str(b)}) for b in barkodlar]

    def gonder(grup):
        r = http("POST", f"{ID_BASE}/pim/pool/{urllib.parse.quote(str(v), safe='')}/approve-item", json={"items": grup},
                 headers=h, timeout=60, tries=2)
        return r.status_code in (200, 201, 202), yanit_ozet(r)

    return paketle(kayit, 100, gonder, None, "İdefix onay")


# --------------------------------------------------------------------------
# Hepsiburada
# --------------------------------------------------------------------------
HB_BASE = "https://listing-external.hepsiburada.com"


def hb_kombiler(ayar):
    m, u, p = (kimlik(ayar, k) for k in ("hb_merchant_id", "hb_user", "hb_pass"))
    ua = f"{m} - SelfIntegration"
    return [
        {
            "Authorization": "Basic " + base64.b64encode(f"{a}:{p}".encode()).decode(),
            "User-Agent": c, "Accept": "application/json", "Content-Type": "application/json",
        }
        for a, c in ((u, u), (m, u), (u, ua), (m, ua))
    ]


def hb_header(ayar):
    k = hb_kombiler(ayar)
    i = _i(pa_al(ayar, "hb").get("kombi"), 0)
    return k[i if 0 <= i < len(k) else 0]


def hb_dene(ayar):
    m = kimlik(ayar, "hb_merchant_id")
    for i, h in enumerate(hb_kombiler(ayar)):
        try:
            r = requests.get(f"{HB_BASE}/listings/merchantid/{m}", params={"offset": 0, "limit": 1}, headers=h, timeout=30)
        except Exception:
            continue
        if r.status_code == 200:
            ayar_kismi_yaz(lambda a, i=i: pa_al(a, "hb").__setitem__("kombi", i), ayar)
            return True, "✅ Hepsiburada girişi başarılı."
    return False, "❌ Hepsiburada girişi reddedildi (kullanıcı adı / servis anahtarı / merchant ID kontrol edin)."


def hb_ilan_listesi(ayar, bas=0, adet=500):
    """HB listing API'sinden (hepsiburadaSku, merchantSku) çiftleri: GET /listings/merchantid/{m}?offset&limit. Dönüş: (DataFrame, toplam, ham_ornek)."""
    m = kimlik(ayar, "hb_merchant_id")
    sat, toplam, ornek = [], None, None
    for off in range(int(bas), int(bas) + int(adet), 100):
        r = http("GET", f"{HB_BASE}/listings/merchantid/{m}", params={"offset": off, "limit": min(100, int(bas) + int(adet) - off)}, headers=hb_header(ayar), timeout=60, tries=1)
        if r.status_code != 200:
            raise ValueError(f"HB ilan listesi alınamadı: HTTP {r.status_code} {(r.text or '')[:200]}")
        j = r.json()
        toplam = j.get("totalCount", toplam) if isinstance(j, dict) else toplam
        liste = (j.get("listings") if isinstance(j, dict) else j) or []
        if liste and ornek is None:
            ornek = liste[0]
        for u in liste:
            if isinstance(u, dict):
                h_ = u.get("hepsiburadaSku") or u.get("hbSku") or u.get("hepsiburada_sku") or ""
                m_ = u.get("merchantSku") or u.get("merchant_sku") or ""
                if h_ and m_:
                    sat.append({"HB SKU": str(h_), "Satıcı stok kodu": str(m_)})
        if len(liste) < 100:
            break
    return pd.DataFrame(sat, columns=["HB SKU", "Satıcı stok kodu"]), toplam, ornek


HB_YUKLEME_PAKETI = 1000  # tek yuklemedeki SKU sayisi (dokuman: 5 bekleyen islem limiti icin daha buyuk paket onerilir)


def hb_guncelle(ayar, df, ilerleme=None):
    m = kimlik(ayar, "hb_merchant_id")
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "")
    kayit, atlanan = [], 0
    for r in kayit_listesi(df):
        fiyat = round(_f(r.get("satis_fiyati")), 2)  # fiyat 0 ise sadece STOK gider (tukenen urun satista kalmasin)
        sku = onek + str(r["barkod"]).strip()
        f_deg = bool(r.get("_fiyat_degisti", True))
        s_deg = bool(r.get("_stok_degisti", True))
        kayit.append((str(r["barkod"]), (sku, fiyat, max(_i(r.get("stok")), 0), f_deg, s_deg)))

    def gonder(grup):
        h = hb_header(ayar)
        url = f"{HB_BASE}/listings/merchantid/{m}"
        fiyatli = [{"merchantSku": s_, "price": f_} for s_, f_, _, fd, _ in grup if f_ > 0 and fd]
        stoklu = [{"merchantSku": s_, "availableStock": a_} for s_, _, a_, _, sd in grup if sd]
        yanitlar = []

        def istek(adres, liste):
            # Dokuman: ayni anda bekleyen/devam eden listing guncelleme islemi 5'i gecemez. Bekleyenler bitince acilir:
            # 429'da bekleyip yeniden denenir; hala 429 ise tur durdurulur, kalanlar sonraki turda gider.
            r_ = None
            for deneme in range(4):
                r_ = http("POST", adres, json=liste, headers=h, timeout=60, tries=1)
                if r_.status_code != 429:
                    return r_
                if deneme < 3:
                    time.sleep(45)
            return r_

        for ad_, liste in (("fiyat", fiyatli), ("stok", stoklu)):
            if not liste:
                continue
            r_ = istek(f"{url}/{'price' if ad_ == 'fiyat' else 'stock'}-uploads", liste)
            SON_YANIT[f"hb_{ad_}"] = {"istek_ornek": liste[:3], "kod": r_.status_code, "yanit": (r_.text or "")[:3000]}
            if r_.status_code == 429:
                return False, "HIZ_LIMITI " + yanit_ozet(r_)
            yanitlar.append((ad_, r_))
        ok = all(r_.status_code in (200, 201, 202) for _, r_ in yanitlar)
        ozet = " | ".join(f"{ad_}: {yanit_ozet(r_)}" for ad_, r_ in yanitlar) or "değişiklik yok"
        return ok, ozet

    ok_k, hata_k, loglar = paketle(kayit, HB_YUKLEME_PAKETI, gonder, ilerleme, "Hepsiburada", bekle=1.0)
    return _sonuc("hb", ok_k, hata_k, loglar, atlanan)


def hb_urun_adresi(ayar):
    """Ürün oluşturma adresi: yalnızca https + hepsiburada.com alan adı (kimlik bilgisi başka siteye sızmasın)."""
    u = str(pa_al(ayar, "hb").get("urun_endpoint", "") or "").strip()
    if not u:
        raise ValueError("Hepsiburada 'Ürün oluşturma adresi' boş. Hepsiburada API dokümanındaki tam adresi Genel Ayarlar'dan girin.")
    pr = urllib.parse.urlparse(u)
    host = (pr.hostname or "").lower()
    if pr.scheme != "https" or not (host == "hepsiburada.com" or host.endswith(".hepsiburada.com")):
        raise ValueError("Hepsiburada ürün oluşturma adresi https:// ile başlamalı ve hepsiburada.com alan adında olmalı.")
    if not pr.path.rstrip("/").endswith("/products/import"):
        raise ValueError("Hepsiburada ürün oluşturma adresi şu şekilde bitmeli: https://mpop.hepsiburada.com/product/api/products/import")
    return u


def hb_ek_ozellikler(pa):
    """Ayarlardaki ek ozellikleri sozluge cevirir ({"renk_variant_property": "Siyah"} ya da [{"name":..,"value":..}])."""
    ek = pa.get("ek_ozellik")
    if isinstance(ek, dict):
        return {str(k): v for k, v in ek.items()}
    if isinstance(ek, list):
        return {str(x.get("name") or x.get("slug")): x.get("value") for x in ek
                if isinstance(x, dict) and (x.get("name") or x.get("slug"))}
    return {}


def hb_fiyat_metni(fiyat):
    """Dokumandaki ornege gore ondalik ayraci virgul: 130,50"""
    return f"{round(float(fiyat), 2):.2f}".replace(".", ",")


N11_YASAKLI_VARSAYILAN = ["hızlandırır", "uykusuzluk", "stres", "kas ağrısı", "ağrısını hafifletmek", "çözüm sunar", "mantar"]


def _tr_kalip(kelime):
    """Kelimeyi Türkçe büyük/küçük harf ve ı/i farkına dayanıklı bir regex'e çevirir."""
    cift = {"ı": "ıI", "i": "iİ", "I": "ıI", "İ": "iİ", "ş": "şŞ", "ğ": "ğĞ", "ü": "üÜ", "ö": "öÖ", "ç": "çÇ"}
    out = []
    for ch in kelime:
        if ch in cift:
            out.append("[" + cift[ch] + "]")
        elif ch.isalpha():
            out.append("[" + ch.lower() + ch.upper() + "]")
        elif ch == " ":
            out.append(r"\s+")
        else:
            out.append(re.escape(ch))
    return "".join(out)


def yasakli_temizle(metin, ek_liste=None):
    """N11'in 'Bu kelimeler yasaklıdır' (sağlık/vaat iddiaları) hatasını önlemek için bu kelimeleri metinden çıkarır."""
    s_ = str(metin or "")
    kel = list(N11_YASAKLI_VARSAYILAN) + [x.strip() for x in (ek_liste or []) if x.strip()]
    for k_ in sorted(set(kel), key=len, reverse=True):
        s_ = re.sub(_tr_kalip(k_), "", s_)
    return re.sub(r"[ \t]{2,}", " ", s_)


HB_YASAKLI_VARSAYILAN = ["fiyat", "fiyatı", "fiyatına", "fiyatlı", "indirim", "indirimli", "kampanya", "kampanyalı", "ücretsiz", "bedava"]


def hb_baslik_temizle(ad, ayar):
    """Hepsiburada ürün adında yasaklı kelimeleri (ör. 'fiyat') çıkarır; 'Ürün adında yasaklı kelime(ler) bulunmaktadır' hatasını önler."""
    ek = [x.strip() for x in str(pa_al(ayar, "hb").get("yasakli_kelimeler", "") or "").replace("\n", ",").split(",") if x.strip()]
    kelimeler = {tr_norm(x) for x in HB_YASAKLI_VARSAYILAN + ek}
    parca = [w for w in str(ad).split() if tr_norm(w.strip(".,;:!?()[]-/\"'")) not in kelimeler]
    son = " ".join(parca) or str(ad)
    _pa = pa_al(ayar, "hb")
    if _pa.get("baslik_kod_sil"):  # tedarikçinin sondaki '-(5775)' eki: eski karta başlıkla eşleşmeyi kırar, başlığı da temizler
        son = re.sub(r"\s*-?\s*\(\d{2,6}\)\s*$", "", son).strip() or son
    _ek = str(_pa.get("baslik_sonek", "") or "").strip()
    if _ek:
        son = (son + " " + _ek).strip()
    return son


_HB_OZ = _P("_HB_OZ", lambda: {})


def hb_ozellik_semasi(ayar, cid):
    """Kategorinin özellik listesi (Hepsiburada): {ad_norm: {"id", "ad", "zorunlu", "grup"}} ya da None (alınamadı). Başarılılar 6 sa, hatalar 10 dk önbellekte."""
    o = _HB_OZ.get(str(cid))
    if o and time.time() - o[0] < (6 * 3600 if o[1] is not None else 600):
        return o[1]
    sonuc = None
    try:
        kod, j, _ = hb_kategori_sema(ayar, cid)
        veri = j.get("data", j) if isinstance(j, dict) else None
        if kod == 200 and isinstance(veri, dict):
            sonuc = {}
            for grup in ("baseAttributes", "attributes", "variantAttributes"):
                for it in (veri.get(grup) or []):
                    if isinstance(it, dict) and it.get("id"):
                        ad = str(it.get("name") or it["id"])
                        sonuc[_kat_ad_norm(ad)] = {"id": str(it["id"]), "ad": ad, "zorunlu": bool(it.get("mandatory")), "grup": grup}
    except Exception:
        sonuc = None
    _HB_OZ[str(cid)] = (time.time(), sonuc)
    return sonuc


def hb_barkod(kod, pa, merchant, uret=True):
    """Geçerli (gerçek) barkodu olmayan ürünlere SATICIYA ÖZEL barkod üretir. Kod aynı olsa bile her satıcıda farklı çıkar;
    böylece Hepsiburada başka satıcıların aynı barkodla açtığı (belki yanlış kategorili) ürün kartına yapıştırmaz. Gerçek barkodlar aynen kalır."""
    g = gecerli_barkod(kod)
    if g:
        return g
    _tuz = str(pa.get("barkod_tuz", "") or "").strip()  # tuz değişince üretilen barkodlar değişir → Hepsiburada YENİ ürün kartı açar
    if (pa.get("barkod_benzersiz", True) and merchant) or _tuz:  # tuz girildiyse kutu/merchant boş olsa bile uygulanır
        h = int(hashlib.md5((f"{merchant or ''}|{kod}" + (f"|{_tuz}" if _tuz else "")).encode()).hexdigest(), 16) % 10**9
        return f"869{h:09d}"
    return sabit_barkod(kod, uret)


_HB_DEG = _P("_HB_DEG", lambda: {})


def hb_ozellik_degerleri(ayar, cid, aid):
    """HB'nin bu kategori+özellik için kabul ettiği değer listesi (liste boş ise [] — alınamadı). 6 sa / hata 10 dk önbellek. En iyi çaba: birkaç adres biçimi denenir."""
    k = (str(cid), str(aid))
    o = _HB_DEG.get(k)
    if o and time.time() - o[0] < (6 * 3600 if o[1] else 600):
        return o[1]
    deg = []
    tb = hb_katalog_taban(ayar)
    for url in (f"{tb}/categories/{urllib.parse.quote(str(cid), safe='')}/attribute/{urllib.parse.quote(str(aid), safe='')}/values?version=1&page=0&size=1000",
                f"{tb}/categories/{urllib.parse.quote(str(cid), safe='')}/attributes/{urllib.parse.quote(str(aid), safe='')}/values?page=0&size=1000"):
        try:
            r = http("GET", url, headers=hb_header(ayar), timeout=20, tries=1)
            if r.status_code != 200:
                continue
            j = r.json()
            veri = j.get("data", j) if isinstance(j, dict) else j
            if isinstance(veri, dict):
                veri = veri.get("values") or veri.get("content") or veri.get("data") or []
            for it in (veri or []):
                v = it.get("value") or it.get("name") if isinstance(it, dict) else it
                if v:
                    deg.append(str(v))
            if deg:
                break
        except Exception:
            continue
    _HB_DEG[k] = (time.time(), deg)
    return deg


def hb_deger_sec(istenen, degerler, yedekler=()):
    """İstenen değere en uygun HB listesi değeri: tam eşleşme, sonra yedekler (Standart, Tek Ebat…), yoksa ilk içeren; liste yoksa istenen/ilk yedek."""
    if not degerler:
        return istenen or (yedekler[0] if yedekler else "")
    n = {_kat_ad_norm(v): v for v in degerler}
    for aday in ([istenen] if istenen else []) + list(yedekler):
        if _kat_ad_norm(aday) in n:
            return n[_kat_ad_norm(aday)]
    if istenen:
        for k_, v in n.items():
            if _kat_ad_norm(istenen) in k_:
                return v
    return ""


RENK_SOZLUK = {"siyah": "Siyah", "beyaz": "Beyaz", "kirmizi": "Kırmızı", "mavi": "Mavi", "lacivert": "Lacivert", "yesil": "Yeşil", "sari": "Sarı",
               "pembe": "Pembe", "mor": "Mor", "gri": "Gri", "kahverengi": "Kahverengi", "bej": "Bej", "turuncu": "Turuncu", "bordo": "Bordo",
               "krem": "Krem", "gumus": "Gümüş", "altin": "Altın", "ekru": "Ekru", "haki": "Haki", "turkuaz": "Turkuaz"}


def renk_basliktan(ad):
    """Başlıkta geçen ilk renk adı; yoksa ('Renkli', 'Melanj', set vb.) 'Çok Renkli'."""
    for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(ad)):
        if w in RENK_SOZLUK:
            return RENK_SOZLUK[w]
    return "Çok Renkli"


def hb_urun_listesi(df, ayar):
    """Hepsiburada 'Urun Bilgisi Gonderme' (POST /product/api/products/import) bicimi:
    [{categoryId, merchant, attributes:{merchantSku, VaryantGroupID, Barcode, UrunAdi, UrunAciklamasi, Marka,
    GarantiSuresi, kg, tax_vat_rate, price, stock, Image1..}}] -- dosya (integrator.json) olarak yuklenir."""
    hb_urun_adresi(ayar)
    _t_deg = time.time()
    pa = pa_al(ayar, "hb")
    merchant = kimlik(ayar, "hb_merchant_id")
    if not merchant:
        raise ValueError("Hepsiburada Merchant ID kayıtlı değil.")
    marka_gen = str(pa.get("marka", "") or "").strip()
    if not marka_gen and not tedarikci_marka_var_mi(ayar, "hb", "marka"):
        raise ValueError("Hepsiburada için Marka adı gerekli (Genel Ayarlar > Marka adı ya da tedarikçi ayarı).")
    ek = hb_ek_ozellikler(pa)
    onek = str(pa.get("sku_prefix", "") or "")
    kdv = _i(pa.get("kdv"), 20)
    garanti = _i(pa.get("garanti"), 24)
    kg = _f(pa.get("kg"), 1.0) or 1.0
    uret = bool(pa.get("gecici_barkod", True))
    liste, atlanan = [], 0
    kayitlar_ = kayit_listesi(df, True)
    # kategorilerin özellik şemaları (önbellekte yoksa en fazla ~25 sn; yetişmeyen şemasız devam eder)
    from concurrent.futures import ThreadPoolExecutor as _TPE, as_completed as _ac
    _kats = sorted({str(kat_sec(pa, ayar, r.get("kategori"), "hb", r.get("barkod"))) for r in kayitlar_} - {""})
    _sem = {}
    _ex = _TPE(max_workers=8)
    _fs = {_ex.submit(hb_ozellik_semasi, ayar, c): c for c in _kats}
    try:
        for _f_ in _ac(_fs, timeout=25):
            _sem[_fs[_f_]] = _f_.result()
    except Exception:
        pass
    _ex.shutdown(wait=False, cancel_futures=True)
    eksik_say, eksik_ornek = Counter(), {}
    for r in kayitlar_:
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        barkod = hb_barkod(kod, pa, merchant, uret)
        fiyat = round(_f(r.get("satis_fiyati")), 2)
        cat = kat_sec(pa, ayar, r.get("kategori"), "hb", r.get("barkod"))
        marka = tedarikci_marka(ayar, r.get("tedarikci"), "hb", "marka", marka_gen)
        if not gorsel.startswith("https") or fiyat <= 0 or not barkod or not cat or not marka:
            atlanan += 1
            continue
        ad = hb_baslik_temizle(varyant_eki_at(str(r["urun_adi"]).strip(), r), ayar)
        sku = onek + kod
        grup_ = str(r.get("grup") or "").strip()
        oz = {
            "merchantSku": sku, "VaryantGroupID": "VG-" + (onek + grup_ if grup_ else sku), "Barcode": barkod,
            "UrunAdi": ad[:200], "UrunAciklamasi": aciklama_sec(r, ad, 2500), "Marka": marka, "GarantiSuresi": garanti,
            "kg": str(kg).rstrip("0").rstrip(".") if "." in str(kg) else str(kg),
            "tax_vat_rate": str(kdv), "price": hb_fiyat_metni(fiyat),
            "stock": str(max(_i(r.get("stok")), 0)), **{f"Image{_k + 1}": _u for _k, _u in enumerate(gorsel_dizisi(r, gorsel, 5))},
        }
        for k, v in ek.items():
            oz.setdefault(k, v)
        if grup_:  # aynı ürünün bedenleri/renkleri tek sayfada seçilebilsin
            _bk, _rk = str(pa.get("beden_alani", "beden_variant_property") or "").strip(), str(pa.get("renk_alani", "renk_variant_property") or "").strip()
            if _bk and str(r.get("beden") or "").strip():
                oz.setdefault(_bk, str(r["beden"]).strip())
            if _rk and str(r.get("renk") or "").strip():
                oz.setdefault(_rk, str(r["renk"]).strip())
        sema = _sem.get(str(cat))
        if not sema and _bk and not str(r.get("beden") or "").strip():  # özellik şeması alınamadıysa en azından beden yedeği
            _m0 = re.search(r"\b(\d{2}\s*[-/]\s*\d{2})\b", ad)
            oz.setdefault(_bk, _m0.group(1).replace(" ", "") if _m0 else "Standart")
        if sema:  # kategorinin KENDİ özellik adlarıyla renk/beden ve zorunlu eksikleri doldur
            def _bul(*kelimeler):
                # önce VARYANT özellikleri (renk/beden listeden seçilen), kelime sırasına göre; 'Numara' gibi ikincil alan 'Beden'i gölgelemesin
                for _g in ("variantAttributes", "attributes"):
                    for w in kelimeler:
                        for k, v in sema.items():
                            if v["grup"] == _g and (k == w or w in k):
                                return v
                return None
            _rv, _bv = str(r.get("renk") or "").strip(), str(r.get("beden") or "").strip()
            if not _rv or not _bv:  # tedarikçi XML'inde yoksa başlıktan / makul varsayılanla (yalnızca kategori bu özelliği ZORUNLU istiyorsa)
                _ra, _ba = _bul("renk", "color"), _bul("beden", "numara", "size")
                if not _bv and _ba and _ba["zorunlu"]:
                    _m = re.search(r"\b(\d{2}\s*[-/]\s*\d{2})\b", ad)
                    _bv = _m.group(1).replace(" ", "") if _m else "Standart"
                if not _rv and _ra and _ra["zorunlu"]:
                    _rv = renk_basliktan(ad)
            for deger, anahtarlar, yed in ((_rv, ("renk", "color"), ("Çok Renkli", "Karışık", "Renkli")), (_bv, ("beden", "numara", "size"), ("Standart", "Tek Ebat", "Tek Beden", "Std", "Standart Beden"))):
                a_ = _bul(*anahtarlar) if deger else None
                if a_:
                    if True:
                        try:
                            _dl = hb_ozellik_degerleri(ayar, cat, a_["id"]) if time.time() - _t_deg < 40 else []
                        except Exception:
                            _dl = []
                        _sec = hb_deger_sec(deger, _dl, yed) if _dl else deger
                        if _sec:
                            oz[a_["id"]] = _sec
                    
            for v in sema.values():
                if v["zorunlu"] and v["grup"] != "baseAttributes" and v["id"] not in oz:
                    eksik_say[v["ad"]] += 1
                    eksik_ornek.setdefault(v["ad"], kod)
        liste.append({"categoryId": int(cat) if str(cat).isdigit() else cat, "merchant": merchant, "attributes": oz})
    st.session_state["hb_oz_eksik"] = (dict(eksik_say), eksik_ornek)
    return liste, atlanan


def hb_urun_gonder(ayar, liste, ilerleme=None):
    url = hb_urun_adresi(ayar)
    kayit = [(u["attributes"]["merchantSku"], u) for u in liste]
    baslik = {k: v for k, v in hb_header(ayar).items() if k.lower() != "content-type"}  # multipart sinirini requests koyar

    def gonder(grup):
        govde = json.dumps(grup, ensure_ascii=False).encode("utf-8")
        r = http("POST", url, files={"file": ("integrator.json", govde, "application/json")},
                 headers=baslik, timeout=120, tries=2)
        ok = r.status_code in (200, 201, 202)
        ozet = yanit_ozet(r)
        try:
            jj = r.json()
        except Exception:
            jj = None
        if ok and isinstance(jj, dict) and (jj.get("success") is False or jj.get("errors")):
            ok = False  # HTTP 200 olsa bile gövde 'başarısız' diyorsa başarılı sayma
        if ok:
            t = re.search(r'"trackingId"\s*:\s*"([^"]+)"', r.text or "")
            if t:
                log_yaz("Hepsiburada", "OK", f"Ürün yükleme izleme kodu: {t.group(1)}")
                ozet += f" | izleme kodu: {t.group(1)}"
                liste_ = [str(x) for x in (kv_oku("takip:hb", []) or []) if str(x) != t.group(1)]
                kv_yaz("takip:hb", (liste_ + [t.group(1)])[-30:])
            else:
                ok = False
                ozet += " | UYARI: yanıtta izleme kodu (trackingId) yok; Hepsiburada dosyayı işleme almamış olabilir."
        return ok, ozet

    ok_k, hata_k, loglar = paketle(kayit, 100, gonder, ilerleme, "Hepsiburada", durdur=3)
    return len(ok_k), len(hata_k), loglar


def hb_yukleme_durumu(ayar, tur, uid):
    """Hepsiburada fiyat/stok yükleme sonucu: GET /listings/merchantid/{m}/{price|stock}-uploads/id/{id}. Dönüş: (http_kod, ham metin)."""
    m = kimlik(ayar, "hb_merchant_id")
    r = http("GET", f"{HB_BASE}/listings/merchantid/{m}/{'price' if tur == 'fiyat' else 'stock'}-uploads/id/{uid}", headers=hb_header(ayar), timeout=60, tries=1)
    return r.status_code, (r.text or "")[:4000]


def hb_urun_sonuc_sorgula(ayar, tid):
    """Hepsiburada ürün yükleme sonucu: GET <ürün adresi tabanı>/products/status/{trackingId}. Dönüş: (http_kod, json_ya_da_None, ham)."""
    tid = str(tid or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9\-_]{6,80}", tid):
        raise ValueError("Geçersiz izleme kodu.")
    taban = hb_urun_adresi(ayar).rstrip("/")
    taban = taban[: -len("/products/import")]
    r = http("GET", f"{taban}/products/status/{tid}", headers=hb_header(ayar), timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:4000]


def hb_toplu_ozet(ayar, adet=20, en_fazla_sayfa=12, ilerleme=None):
    """Son 'adet' yüklemenin tüm sayfalarını okuyup importStatus ve neden sayımı çıkarır; hbSku'su olanları (katalogda zaten var) ayırır."""
    kodlar = list(reversed(kv_oku("takip:hb", []) or []))[:adet]
    durum, mesaj, ornek = Counter(), Counter(), {}
    var_olan, okunan, toplam_urun, ham_ornek = {}, 0, 0, {}
    taban = hb_urun_adresi(ayar).rstrip("/")[:-len("/products/import")]
    for i, tid in enumerate(kodlar):
        for sayfa in range(en_fazla_sayfa):
            r = http("GET", f"{taban}/products/status/{tid}", params={"page": sayfa, "size": 100}, headers=hb_header(ayar), timeout=60, tries=1)
            try:
                j = r.json()
            except Exception:
                break
            if r.status_code != 200 or not isinstance(j, dict):
                break
            veri = j.get("data") or []
            okunan += 1
            for u in veri:
                if not isinstance(u, dict):
                    continue
                toplam_urun += 1
                d_, m_, o_ = n11_gorev_ozet(u)
                durum.update(d_)
                for m0, n0 in m_.items():
                    m1 = re.sub(r"\d{4,}", "#", m0)  # barkod/SKU numaraları nedeniyle aynı hata ayrı satırlara bölünmesin
                    mesaj[m1] += n0
                    ornek.setdefault(m1, o_.get(m0, ""))
                    ham_ornek.setdefault(m1, u)
                if u.get("hbSku") and any("matched or in catalog" in x for x in m_):
                    var_olan[str(u.get("merchantSku"))] = str(u.get("hbSku"))
            if j.get("last", True) or not veri:
                break
        if ilerleme:
            ilerleme((i + 1) / max(len(kodlar), 1))
    return {"durum": durum, "mesaj": mesaj, "ornek": ornek, "var_olan": var_olan, "kod": len(kodlar), "sayfa": okunan, "urun": toplam_urun, "ham": ham_ornek}


def hb_sonuc_goster(ayar, tid):
    try:
        kod_, j_, ham_ = hb_urun_sonuc_sorgula(ayar, tid)
    except Exception as e:
        st.error(f"Sorgulanamadı: {e}")
        return
    (st.success if kod_ == 200 else st.error)(f"Hepsiburada yükleme {tid}: HTTP {kod_}")
    if j_ is None:
        st.code(ham_)
        return
    durum, mesaj, ornek = n11_gorev_ozet(j_)
    if durum:
        st.write("Durumlar: " + ", ".join(f"**{k}**: {n}" for k, n in durum.most_common()))
    if mesaj:
        st.error("Hepsiburada'nın ürünleri REDDETME / uyarı nedenleri (en sık):")
        st.dataframe(pd.DataFrame([{"Neden": m, "Adet": n, "Örnek SKU": ornek.get(m, "")} for m, n in mesaj.most_common(15)]), hide_index=True)
    with st.expander("Ham yanıt", expanded=not mesaj):
        st.json(j_)


HB_OMS = "https://oms-external.hepsiburada.com"
SIPARIS_TANI = _P("SIPARIS_TANI", lambda: {})  # son siparis cekme ayrintilari (sorun giderme icin)


def _hb_liste_cek(ayar, yol, params_ek, etiket, sayfa_boyu=50, en_fazla_sayfa=40):
    """HB oms-external liste servisleri (limit/offset zorunlu); ayrintilari SIPARIS_TANI'ya yazar."""
    m = kimlik(ayar, "hb_merchant_id")
    url = f"{HB_OMS}/{yol}/merchantid/{urllib.parse.quote(str(m), safe='')}"
    hepsi, son_kod, ornek = [], None, ""
    for sayfa in range(en_fazla_sayfa):
        prm = dict(params_ek)
        prm.update({"limit": sayfa_boyu, "Offset" if yol == "packages" else "offset": sayfa * sayfa_boyu})
        r = http("GET", url, params=prm, headers=hb_header(ayar), timeout=30, tries=2)
        son_kod = r.status_code
        if sayfa == 0:
            ornek = (getattr(r, "text", "") or "")[:1500]
        r.raise_for_status()
        j = r.json() or []
        if isinstance(j, dict):
            j = j.get("items") or j.get("data") or j.get("packages") or j.get("content") or []
        hepsi += j
        if len(j) < sayfa_boyu:
            break
    SIPARIS_TANI[etiket] = {"http": son_kod, "adet": len(hepsi), "adres": url, "ornek_yanit": ornek}
    return hepsi


def hb_siparisler(ayar, saat=96, sayfa_boyu=50, en_fazla_sayfa=40):
    """GET /packages/merchantid/{id}: paketlenmis siparisler (limit/offset zorunlu)."""
    m = kimlik(ayar, "hb_merchant_id")
    if not m:
        return []
    return _hb_liste_cek(ayar, "packages", {"timespan": saat}, "paketler", sayfa_boyu, en_fazla_sayfa)


def hb_paketleri_topla(ayar, saat=96):
    """Paketlenmiş (Gönderime Hazır) siparişleri farklı parametre biçimleriyle dener ve birleştirir.
    HB bazı hesaplarda 'timespan' ile boş döner; tarih penceresi (begindate/enddate, 'yyyy-MM-dd HH:mm') ya da
    parametresiz çağrı sonuç verebilir. Her denemenin sonucu SIPARIS_TANI'ya yazılır."""
    if not kimlik(ayar, "hb_merchant_id"):
        return []
    bulunan = {}

    def dene(ad, prm):
        try:
            liste = _hb_liste_cek(ayar, "packages", prm, f"paketler:{ad}")
        except Exception as e:
            SIPARIS_TANI[f"paketler:{ad}"] = {"hata": str(e)[:300]}
            return
        for p in liste:
            if isinstance(p, dict):
                anahtar = str(p.get("packageNumber") or p.get("packageId") or p.get("id") or id(p))
                bulunan.setdefault(anahtar, p)

    dene("timespan", {"timespan": min(max(int(saat), 1), 96)})
    dene("parametresiz", {})
    simdi = simdi_tr()
    for g in range(min(max(int(saat) // 24 + 1, 3), 8)):  # 24 saatlik pencereler, bugünden geriye
        bit = simdi - timedelta(days=g)
        bas = bit - timedelta(days=1)
        dene(f"pencere{g}", {"begindate": bas.strftime("%Y-%m-%d %H:%M"), "enddate": bit.strftime("%Y-%m-%d %H:%M")})
    SIPARIS_TANI["paketler"] = {"toplam_benzersiz_paket": len(bulunan)}
    return list(bulunan.values())


def hb_yeni_siparis_kalemleri(ayar, sayfa_boyu=100, en_fazla_sayfa=40):
    """GET /orders/merchantid/{id}: henuz paketlenmemis YENI siparis kalemleri."""
    if not kimlik(ayar, "hb_merchant_id"):
        return []
    return _hb_liste_cek(ayar, "orders", {}, "yeni_siparisler", sayfa_boyu, en_fazla_sayfa)


# --------------------------------------------------------------------------
# PTT AVM
# --------------------------------------------------------------------------
PTT_BASE = "https://integration-api.pttavm.com/api/v1"
PTT_URUN_YOLU = "products/upsert"  # PTT dokümanı: POST /api/v1/products/upsert (Ürün Ekleme Güncelleme)


def ptt_header(ayar):
    """PTT dokümanı: Api-Key, access-token ve X-Correlation-Id zorunlu (her istekte yeni benzersiz değer)."""
    return {
        "access-token": kimlik(ayar, "ptt_token"), "api-key": kimlik(ayar, "ptt_key"),
        "X-Correlation-Id": str(uuid.uuid4()),
        "Accept": "application/json", "Content-Type": "application/json",
    }


def ptt_test(key, token):
    if not key or not token:
        return False, "API Key (Shop ID) veya Token eksik."
    try:
        h = {"access-token": token, "api-key": key, "X-Correlation-Id": str(uuid.uuid4()), "Accept": "application/json"}
        r = requests.get(f"{PTT_BASE}/categories/main", headers=h, timeout=15)
        if r.status_code in (200, 201):
            return True, f"✅ PTT AVM bağlantısı başarılı (HTTP {r.status_code})"
        return False, f"❌ PTT AVM bağlantısı başarısız ({yanit_ozet(r)})"
    except Exception as e:
        return False, f"Bağlantı hatası: {e}"


def ptt_yanit_kontrol(r):
    """HTTP durumu + (varsa) yanıttaki success=false / message bilgisi. Dönüş: (basarili, mesaj)."""
    ok = r.status_code in (200, 201, 202)
    mesaj = ""
    try:
        j = r.json()
    except Exception:
        j = None
    if isinstance(j, dict):
        if j.get("success") is False:
            ok = False
        if j.get("message"):
            mesaj = f" | {str(j['message'])[:200]}"
    return ok, mesaj


def _ptt_istek(method, url, ayar, **kw):
    """PTT hız sınırı (429 / Cloudflare 'Just a moment'): 60 s, 120 s, 180 s bekleyip yeniden dener (her denemede yeni X-Correlation-Id).
    Hâlâ 429 ise son yanıtı döndürür; çağıran 'HIZ_LIMITI' ile gönderimi hatasız durdurur."""
    r = None
    for bekle in (0, 60, 120, 180):
        if bekle:
            time.sleep(bekle)
        r = http(method, url, headers=ptt_header(ayar), tries=1, **kw)
        if r.status_code != 429:
            return r
    return r


def _ptt_sonuc_oku(ayar, tid, deneme=6):
    """trackingId sonucunu tam okur (tamamlanana kadar kısa bekler). Dönüş: {barkod: (durum, mesaj, neden)} ya da None."""
    for i in range(deneme):
        try:
            r = http("POST", f"{PTT_BASE}/products/tracking-result/{tid}", headers=ptt_header(ayar), timeout=30, tries=1)
            if r.status_code == 429:
                time.sleep(20)
                continue
            if r.status_code in (404, 405):
                r = http("GET", f"{PTT_BASE}/products/tracking-result/{tid}", headers=ptt_header(ayar), timeout=30, tries=1)
            j = r.json()
        except Exception:
            time.sleep(3)
            continue
        d = j.get("data") if isinstance(j, dict) and isinstance(j.get("data"), dict) and "productsSubTrackingResult" in j["data"] else j
        if not isinstance(d, dict):
            return None
        alt = d.get("productsSubTrackingResult") or {}
        if str(d.get("status", "")).upper() not in ("COMPLETED", "DONE", "FINISHED") and (alt.get("countOfWaitingProducts") or alt.get("countOfInProgressProducts")):
            time.sleep(4)
            continue
        cikti = {}
        for b in alt.get("productBasedInfos") or []:
            if isinstance(b, dict) and b.get("barcode") is not None:
                cikti[str(b["barcode"])] = (str(b.get("status", "")).upper(), str(b.get("message") or ""), "; ".join(str(x) for x in (b.get("failureReasons") or [])))
        return cikti
    return None


def ptt_dogrula(ayar, izler, b2k, ok_k, hata_k, loglar, en_fazla=150, sifir_anahtar=None):
    """PTT isteği 'sıraya aldım' derken ürünü bulamamış/reddetmiş olabilir: trackingId sonuçlarını okuyup
    gerçekten güncellenmeyenleri ok listesinden çıkarır (böylece 'gönderildi' sayılmaz, sonraki turda yeniden denenir)."""
    if not izler:
        return ok_k, hata_k
    reddedilen, nedenler, ornek = set(), Counter(), {}
    sifir_yok = 0
    kontrol = izler[:en_fazla]
    okunan = 0
    for tid in kontrol:
        sonuc = _ptt_sonuc_oku(ayar, tid)
        time.sleep(1.0)
        if not sonuc:
            continue
        okunan += 1
        for bk, (durum, mesaj, neden) in sonuc.items():
            k = b2k.get(bk)
            if k is None:
                continue
            degisiklik_yok = "değişiklik tespit edilemedi" in mesaj.lower()  # PTT'de değer zaten aynı: sorun yok
            if durum in ("COMPLETED", "SUCCESS", "DONE") or degisiklik_yok:
                continue
            if durum in ("CANCELLED", "FAILED", "ERROR", "REJECTED"):
                if sifir_anahtar and k in sifir_anahtar and "bulunamad" in mesaj.lower():
                    sifir_yok += 1  # stoğu zaten 0 olan ürün PTT'de yok: sorun değil (kapatılacak stok yok)
                    continue
                reddedilen.add(k)
                n_ = (mesaj + (" | " + neden if neden else "")).strip()[:120] or durum
                nedenler[n_] += 1
                ornek.setdefault(n_, bk)
    if len(izler) > len(kontrol):
        loglar.append(f"ℹ️ PTT doğrulama: {len(izler)} isteğin ilk {len(kontrol)} tanesi kontrol edildi (kalanı doğrulanmadı).")
    if sifir_yok:
        loglar.append(f"ℹ️ {sifir_yok:,} stoksuz ürün PTT'de zaten yok (sorun değil, güncellenecek stok yok).")
    if reddedilen:
        ok_yeni = [k for k in ok_k if k not in reddedilen]
        hata_yeni = list(hata_k) + [k for k in ok_k if k in reddedilen]
        loglar.append(f"⚠️ PTT doğrulama: {len(reddedilen):,} ürün PTT tarafından GÜNCELLENMEDİ (kabul edilmiş görünse de). 'gönderildi' sayılmadı:")
        for n_, adet in nedenler.most_common(6):
            loglar.append(f"   • {adet:,} ürün — {n_} (örnek barkod: {ornek.get(n_)})")
        log_yaz("PTT AVM", "UYARI", f"{len(reddedilen):,} ürün PTT'de güncellenmedi: " + "; ".join(f"{a} × {n}" for n, a in nedenler.most_common(3)))
        return ok_yeni, hata_yeni
    if okunan:
        loglar.append(f"✅ PTT doğrulama: kontrol edilen {okunan} istekte reddedilen ürün yok.")
    return ok_k, hata_k


def ptt_guncelle(ayar, df, ilerleme=None):
    """PTT 'Fiyat Stok Güncelle': POST /products/stock-prices (en çok 1000 ürün/istek; aynı istek 5 dk içinde
    tekrar gönderilemez; aynı barkod bir istekte tek kez; KDV dahil fiyat 1'den büyük olmalı)."""
    if not (kimlik(ayar, "ptt_key") and kimlik(ayar, "ptt_token")):
        raise RuntimeError("PTT API Key / Token eksik.")
    uret = bool(pa_al(ayar, "ptt").get("gecici_barkod", True))
    tekil, atlanan, tukenen_atlanan = {}, 0, 0
    son = son_fiyatlar("ptt")
    for r in kayit_listesi(df):
        fiyat = fiyat_belirle(r, son)  # fiyatı yoksa son gönderilen fiyatla STOK yine de gider
        if fiyat <= 1 and _i(r.get("stok")) <= 0:
            fiyat = 999.0  # stok 0 gönderirken son fiyat bilinmiyorsa (ör. yeniden başlatma sonrası) PTT yine de fiyat ister; stok 0 olduğundan satılmaz, sonraki normal gönderimde fiyat düzelir
        if fiyat <= 1:  # PTT KDV dahil fiyatın 1'den büyük olmasını ister
            atlanan += 1
            if _i(r.get("stok")) <= 0:
                tukenen_atlanan += 1
            continue
        ptt_b = sabit_barkod(str(r["barkod"]).strip(), uret)  # ürün oluştururken kullanılan barkodla aynı
        if not ptt_b or len(ptt_b) > 250:
            atlanan += 1
            continue
        tekil[ptt_b] = (str(r["barkod"]), {"barcode": ptt_b, "quantity": max(_i(r.get("stok")), 0), "priceWithVAT": fiyat})
    kayit = list(tekil.values())  # aynı barkod tek kez (sonuncusu)
    izler = []

    def gonder(grup):
        # tries=1: PTT aynı isteğin 5 dk içinde tekrarını reddeder; otomatik yeniden deneme anlamsız
        r = _ptt_istek("POST", f"{PTT_BASE}/products/stock-prices", ayar, json={"items": grup}, timeout=60)
        if r.status_code == 429:
            return False, "HIZ_LIMITI PTT istek sınırı (429); biraz bekleyip yeniden denenecek."
        tid = ptt_tracking_id(r)
        if tid:
            izler.append(tid)
        ok, ek = ptt_yanit_kontrol(r)
        return ok, yanit_ozet(r) + ek + (f" | trackingId: {tid}" if tid else "")

    ok_k, hata_k, loglar = paketle(kayit, 500, gonder, ilerleme, "PTT", bekle=3.0)
    try:
        ptt_takip_kaydet(ayar, izler)
    except Exception:
        pass
    try:
        _b2k = {v_["barcode"]: k_ for k_, v_ in kayit}
        _sifir = {k_ for k_, v_ in kayit if _i(v_.get("quantity")) <= 0}
        ok_k, hata_k = ptt_dogrula(ayar, list(izler), _b2k, ok_k, hata_k, loglar, sifir_anahtar=_sifir)
        SON_PAKET["ok"], SON_PAKET["hata"] = list(ok_k), list(hata_k)
    except Exception as e:
        loglar.append(f"ℹ️ PTT doğrulama yapılamadı: {e}")
    if hata_k:
        loglar.append("ℹ️ PTT aynı isteği 5 dakika içinde tekrar kabul etmez; hata aldıysanız 5 dk bekleyip tekrar deneyin.")
    return _sonuc("ptt", ok_k, hata_k, loglar, atlanan, tukenen_atlanan)


def ptt_urun_listesi(df, ayar):
    """PTT AVM 'Ürün Ekleme Güncelleme' (POST /products/upsert) — varyantsız ürün.
    Alan adları PTT dokümanındaki örnek istekten alınmıştır. Doğrulanamayanlar (hangi alan zorunlu,
    KDV'li/KDV'siz fiyat kuralı) için önce 'Tek ürün (Test)' ile deneyip sonucu sorgulayın."""
    pa = pa_al(ayar, "ptt")
    cat_varsayilan = str(pa.get("category_id", "") or "").strip()
    if cat_varsayilan and not cat_varsayilan.isdigit():
        raise ValueError(f"PTT 'Varsayılan kategori ID' bir SAYI olmalı (örn. 55) ama şu yazılmış: '{cat_varsayilan[:60]}'. "
                         "Genel Ayarlar'dan düzeltin.")
    kdv = _i(pa.get("kdv"), 20)
    uret = bool(pa.get("gecici_barkod", True))
    marka_gen = str(pa.get("marka", "") or "").strip()
    desi = _f(pa.get("desi"), 1.0) or 1.0
    desi = int(desi) if float(desi).is_integer() else desi
    kargo = str(pa.get("kargo_profil", "") or "").strip()
    aktif = bool(pa.get("aktif_gonder", False))
    liste, atlanan = [], 0
    for r in kayit_listesi(df, True):
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        barkod = sabit_barkod(kod, uret)
        fiyat = round(_f(r.get("satis_fiyati")), 2)
        cat = kat_sec(pa, ayar, r.get("kategori"), "ptt", r.get("barkod"))
        if not gorsel.startswith("https") or fiyat <= 0 or not barkod or not cat.isdigit():
            atlanan += 1
            continue
        ad = str(r["urun_adi"]).strip()
        u = {
            "categoryId": int(cat), "barcode": barkod, "productCode": kod, "name": ad[:250],
            "shortDescription": ad[:250], "longDescription": aciklama_sec(r, ad),
            "priceWithVat": fiyat, "priceWithoutVat": round(fiyat / (1 + kdv / 100), 2), "vatRate": kdv,
            "quantity": max(_i(r.get("stok")), 0), "desi": desi,
            "images": [{"url": u_} for u_ in gorsel_dizisi(r, gorsel, 8)], "active": aktif,
        }
        if gecerli_barkod(kod):  # yalnızca gerçek barkodlarda GTIN/EAN gönder
            u["ean"] = kod
            u["gtin"] = kod
        marka = tedarikci_marka(ayar, r.get("tedarikci"), "ptt", "marka", marka_gen)
        if marka:
            u["brand"] = marka
        if kargo:
            u["cargoProfileId"] = int(kargo) if kargo.isdigit() else kargo
        liste.append(u)
    return liste, atlanan


def ptt_tracking_id(r):
    """Yanıttaki trackingId'yi (büyük/küçük harf fark etmeksizin) bulur."""
    try:
        j = r.json()
    except Exception:
        return ""

    def ara(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k).lower().replace("_", "") == "trackingid" and v:
                    return str(v)
            for v in o.values():
                b = ara(v)
                if b:
                    return b
        elif isinstance(o, list):
            for v in o:
                b = ara(v)
                if b:
                    return b
        return ""
    return ara(j)


def ptt_takip_kaydet(ayar, idler):
    liste = [i for i in idler if i]
    if not liste:
        return
    def _d(a):
        onceki = [i for i in (a.get("ptt_takip") or []) if i not in liste]
        a["ptt_takip"] = (liste + onceki)[:20]
    ayar_kismi_yaz(_d, ayar)


def ptt_urun_gonder(ayar, liste, ilerleme=None):
    if not (kimlik(ayar, "ptt_key") and kimlik(ayar, "ptt_token")):
        raise RuntimeError("PTT API Key / Token eksik.")
    kayit = [(u["productCode"], u) for u in liste]
    izler = []

    def gonder(grup):
        r = _ptt_istek("POST", f"{PTT_BASE}/{PTT_URUN_YOLU}", ayar, json={"items": grup}, timeout=60)
        if r.status_code == 429:
            return False, "HIZ_LIMITI PTT istek sınırı (429); biraz bekleyip yeniden denenecek."
        tid = ptt_tracking_id(r)
        if tid:
            izler.append(tid)
        ok, ek = ptt_yanit_kontrol(r)
        return ok, yanit_ozet(r) + ek + (f" | trackingId: {tid}" if tid else "")

    ok_k, hata_k, loglar = paketle(kayit, 25, gonder, ilerleme, "PTT", durdur=3, bekle=2.5)
    try:
        ptt_takip_kaydet(ayar, izler)
    except Exception:
        pass
    try:
        _b2k = {u_["barcode"]: u_["productCode"] for u_ in liste}
        ok_k, hata_k = ptt_dogrula(ayar, list(izler), _b2k, ok_k, hata_k, loglar, en_fazla=120)
        SON_PAKET["ok"], SON_PAKET["hata"] = list(ok_k), list(hata_k)
    except Exception as e:
        loglar.append(f"ℹ️ PTT doğrulama yapılamadı: {e}")
    return len(ok_k), len(hata_k), loglar


def ptt_kategori_agaci(ayar):
    """PTT 'Kategori Ağacı': GET /categories/category-tree."""
    r = http("GET", f"{PTT_BASE}/categories/category-tree", headers=ptt_header(ayar), timeout=90, tries=2)
    if r.status_code != 200:
        raise RuntimeError(f"Kategori ağacı alınamadı ({yanit_ozet(r)})")
    j = r.json()
    if isinstance(j, dict) and j.get("success") is False:
        ayrinti = j.get("error") or {k: v for k, v in j.items() if k != "category_tree"}
        raise RuntimeError("PTT kategori ağacını vermedi. PTT'nin yanıtı: " + json.dumps(ayrinti, ensure_ascii=False)[:800])
    return j


def ptt_kategori_duzlestir(veri):
    """Yanıt biçimi dokümanda görünmediği için toleranslı okur: id+ad taşıyan düğümleri ve alt listelerini gezer."""
    sonuc = []

    def id_ad(d):
        i = next((d[k] for k in ("id", "Id", "ID", "categoryId", "category_id") if d.get(k) not in (None, "")), None)
        a = next((d[k] for k in ("name", "Name", "categoryName", "title", "displayName") if isinstance(d.get(k), str) and d[k].strip()), None)
        return i, a

    def alt(d):
        for k, v in d.items():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v) and \
                    k.lower().replace("_", "") in ("children", "subcategories", "subcategorylist", "categories", "childcategories", "nodes", "items"):
                return v
        for k, v in d.items():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v) and any(id_ad(x)[0] is not None and id_ad(x)[1] for x in v):
                return v
        return []

    def gez(o, yol, derinlik=0):
        if derinlik > 12:
            return
        if isinstance(o, list):
            for x in o:
                gez(x, yol, derinlik + 1)
        elif isinstance(o, dict):
            i, a = id_ad(o)
            cocuk = alt(o)
            y = yol
            if i is not None and a:
                y = yol + [a]
                sonuc.append({"ID": str(i), "Kategori": " > ".join(y), "Alt kategorisi var": bool(cocuk)})
            if cocuk:
                gez(cocuk, y, derinlik + 1)
            elif i is None:
                for v in o.values():
                    if isinstance(v, (list, dict)):
                        gez(v, y, derinlik + 1)

    gez(veri, [])
    return sonuc


def ptt_kategori_getir(ayar, yol):
    """PTT kategori uçları: 'main' (Ana Kategori Listesi) veya bir kategori ID'si (Kategori Bilgisi)."""
    yol = str(yol or "").strip()
    if yol != "main" and not yol.isdigit():
        raise ValueError("Kategori ID bir sayı olmalı.")
    r = http("GET", f"{PTT_BASE}/categories/{yol}", headers=ptt_header(ayar), timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:1500]


def ptt_kategori_gez():
    """Ağaç çalışmazsa: ana kategorilerden başlayıp ID ile alt kategorilere inerek gezme."""
    st.markdown("**Ana kategorilerden gezerek bul**")
    c1, c2 = st.columns(2)
    istek = None
    if gen(c1.button, "📂 Ana kategorileri getir", key="ptt_kat_main"):
        istek = "main"
    hedef = c2.text_input("Kategori ID (içindekileri görmek için)", key="ptt_kat_gez_id")
    if gen(c2.button, "➡️ Bu kategoriyi aç", key="ptt_kat_ac"):
        istek = hedef
    if istek is not None:
        try:
            kod, j, ham = ptt_kategori_getir(ayarlar, istek)
            st.session_state["ptt_kat_gez"] = {
                "yol": str(istek), "kod": kod, "ham": ham,
                "liste": ptt_kategori_duzlestir(j) if j is not None else [],
                "json": j,
            }
        except Exception as e:
            st.session_state["ptt_kat_gez"] = None
            st.error(f"Hata: {e}")
    g = st.session_state.get("ptt_kat_gez")
    if not g:
        return
    (st.success if g["kod"] == 200 else st.error)(f"'{g['yol']}' için PTT yanıtı: HTTP {g['kod']}")
    if g["liste"]:
        d = pd.DataFrame(g["liste"]).head(300)
        st.dataframe(d[["ID", "Kategori"]], hide_index=True)
        secenek = [f"{r.ID} — {r.Kategori}" for r in d.itertuples()]
        sec = st.selectbox("Bu listeden seç", secenek, key="ptt_kat_gez_sec")
        k1, k2 = st.columns(2)
        if gen(k1.button, "📂 Seçileni aç (alt kategorileri)", key="ptt_kat_gez_ac"):
            st.session_state["ptt_kat_gez_id"] = sec.split(" — ")[0].strip()
            st.rerun()
        if gen(k2.button, "✅ Seçileni varsayılan yap", key="ptt_kat_gez_varsayilan"):
            secilen = sec.split(" — ")[0].strip()
            varsayilan_kategori_yaz("ptt", secilen)
    else:
        st.warning("Listede kategori okunamadı; ham yanıtı aşağıdan inceleyebilirsiniz.")
    with st.expander("Ham yanıt"):
        if g.get("json") is not None:
            st.json(g["json"])
        else:
            st.text(g["ham"])


MODA_KELIMELERI = {"moda", "giyim", "kadin", "erkek", "cocuk", "bebek", "ic", "aksesuar", "corap", "spor", "ayakk", "tekst", "tak"}


def _ptt_durum_dosyasi():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ptt_tarama_v3.json")


def ptt_tarama(ayar, oncelik=None, sure=150):
    """PTT kategori ağacını kaldığı yerden taramaya devam eder (durum diske yazılır). (düğümler, tamam_mı) döner.
    'oncelik': önce bu kelimeleri taşıyan dalları açar (örn. tedarikçi kategorilerinin kelimeleri)."""
    import concurrent.futures as cf
    import time as _t
    durum = st.session_state.get("ptt_tarama_durum")
    if durum is None:
        try:
            with open(_ptt_durum_dosyasi(), encoding="utf-8") as f:
                durum = json.load(f)
        except Exception:
            durum = None
    if durum is None:
        durum = {"yaprak": [], "kuyruk": [], "gorulen": [], "tamam": False, "basladi": False}
    durum.setdefault("hata_say", {})
    durum.setdefault("vazgecilen", [])
    if not durum["tamam"]:
        if not durum["basladi"]:
            for _dn in range(4):  # hız sınırı/geçici hata: birkaç kez dene
                kod, j, _ham = ptt_kategori_getir(ayar, "main")
                if kod == 200 and j is not None:
                    break
                if kod in (400, 401, 403):
                    break
                _t.sleep(2 * (_dn + 1))
            if kod != 200 or j is None:
                raise RuntimeError(f"PTT ana kategori listesi alınamadı (HTTP {kod}). API bilgilerini kontrol edin.")
            durum["kuyruk"] = [[x["ID"], x["Kategori"]] for x in ptt_kategori_duzlestir(j) if str(x["ID"]).isdigit()]
            durum["basladi"] = True
        oncelik = set(oncelik or set()) | MODA_KELIMELERI
        gorulen = set(durum["gorulen"])
        bitis = _t.time() + sure

        def ac(oge):
            """(oge, alt_listesi|None, kalici_hata). Geçici hata (429/5xx/zaman aşımı) tekrar denenir; yine olmazsa sıraya geri konur, DÜŞMEZ."""
            cid, yol = oge
            for deneme in range(3):
                try:
                    kod_, j_, _h = ptt_kategori_getir(ayar, cid)
                except Exception:
                    kod_, j_ = None, None
                if kod_ == 200 and j_ is not None:
                    return oge, [x for x in ptt_kategori_duzlestir(j_) if x["ID"] != str(cid)], False
                if kod_ in (400, 401, 403, 404):
                    return oge, None, True
                _t.sleep(1.5 * (deneme + 1))
            return oge, None, False

        while durum["kuyruk"] and _t.time() < bitis:
            durum["kuyruk"].sort(key=lambda o: -len(_kat_kelimeler(o[1]) & oncelik))
            parti, durum["kuyruk"] = durum["kuyruk"][:48], durum["kuyruk"][48:]
            parti = [o for o in parti if o[0] not in gorulen]
            gorulen.update(o[0] for o in parti)
            _gecici = 0
            with cf.ThreadPoolExecutor(max_workers=5) as ex:
                for oge, alt, kalici in ex.map(ac, parti):
                    if alt is None:
                        if kalici:
                            durum["vazgecilen"].append(str(oge[0]))
                        else:
                            _gecici += 1
                            gorulen.discard(oge[0])
                            _k = str(oge[0])
                            durum["hata_say"][_k] = durum["hata_say"].get(_k, 0) + 1
                            if durum["hata_say"][_k] < 6:
                                durum["kuyruk"].append(oge)
                            else:
                                durum["vazgecilen"].append(_k)
                        continue
                    if not alt:
                        durum["yaprak"].append({"ID": str(oge[0]), "Kategori": oge[1]})
                        continue
                    for x in alt:
                        if str(x["ID"]).isdigit() and x["ID"] not in gorulen:
                            durum["kuyruk"].append([x["ID"], oge[1] + " > " + x["Kategori"].split(" > ")[-1]])
            if _gecici and _gecici * 2 > max(len(parti), 1):
                _t.sleep(4)  # PTT hız sınırına takıldık: biraz bekle
        durum["gorulen"] = list(gorulen)
        durum["tamam"] = not durum["kuyruk"]
        try:
            with open(_ptt_durum_dosyasi(), "w", encoding="utf-8") as f:
                json.dump(durum, f, ensure_ascii=False)
        except Exception:
            pass
    st.session_state["ptt_tarama_durum"] = durum
    out = [{"ID": k["ID"], "yol": k["Kategori"], "son": kat_belirtec(k["Kategori"].split(">")[-1]), "tum": kat_belirtec(k["Kategori"])}
           for k in durum["yaprak"]]
    st.session_state["ptt_oto_agac"] = out
    return out, bool(durum["tamam"]), len(durum["kuyruk"])


def ptt_tarama_sifirla():
    """PTT kategori taramasını baştan başlatır (kayıtlı durum dosyasını ve oturum önbelleğini siler)."""
    try:
        os.remove(_ptt_durum_dosyasi())
    except Exception:
        pass
    for k in ("ptt_tarama_durum", "ptt_oto_agac", "kk_dugum_ptt"):
        st.session_state.pop(k, None)


def ptt_oto_dugumler(ayar):
    """Öneri/otomatik eşleştirme için PTT uç kategorileri. Ağaç ucu çalışırsa onu kullanır, yoksa taramaya devam eder."""
    if st.session_state.get("ptt_oto_agac") and (st.session_state.get("ptt_tarama_durum") or {}).get("tamam"):
        return st.session_state["ptt_oto_agac"]
    out, tamam, _kalan = ptt_tarama(ayar)
    if not out:
        raise RuntimeError("PTT kategori listesi okunamadı. 'Ana kategorileri getir' ile bir kategori açıp ekran görüntüsünü gönderin.")
    return out


def ptt_kategori_kontrol_tablosu(liste, ayar, pid="ptt"):
    """Gönderilecek ürünleri kategori ID'sine göre gruplar; ID'nin pazardaki adını ve örnek ürün adlarını gösterir."""
    gruplar = {}
    for u in liste:
        g = gruplar.setdefault(str(u.get("categoryId") or u.get("category_id")), {"n": 0, "orn": []})
        g["n"] += 1
        if len(g["orn"]) < 2:
            g["orn"].append(str(u.get("name") or u.get("title") or "")[:45])
    ad_sozluk = {}
    if pid == "ptt":
        try:
            for k in st.session_state.get("ptt_oto_agac") or []:
                ad_sozluk[str(k["ID"])] = k["yol"]
        except Exception:
            pass
    else:
        yuk = {"n11": n11_oto_dugumler, "hb": hb_oto_dugumler, "idefix": idefix_oto_dugumler, "trendruum": trendruum_agac_yukle, "pazarama": pazarama_oto_dugumler}.get(pid)
        if yuk:
            onb = st.session_state.get(f"kk_dugum_{pid}")
            if onb is None:
                onb = yuk(ayar)
                st.session_state[f"kk_dugum_{pid}"] = onb
            ad_sozluk = {str(k["ID"]): k["yol"] for k in onb}
    satirlar = []
    for cid, g in sorted(gruplar.items(), key=lambda x: -x[1]["n"])[:40]:
        ad = ad_sozluk.get(cid, "")
        if not ad and pid == "ptt":
            try:
                kod, j, _h = ptt_kategori_getir(ayar, cid)
                dz = ptt_kategori_duzlestir(j) if (kod == 200 and j is not None) else []
                ad = next((x["Kategori"] for x in dz if x["ID"] == cid), dz[0]["Kategori"] if dz else f"(PTT adı vermedi, HTTP {kod})")
            except Exception as e:
                ad = f"(sorgulanamadı: {str(e)[:40]})"
        satirlar.append({"Kategori ID": cid, "Pazardaki kategori adı": ad or "(listede bulunamadı)", "Ürün": g["n"], "Örnek ürünler": " | ".join(g["orn"])})
    return pd.DataFrame(satirlar)


def ptt_kategori_bulucu():
    if not pazar_bagli(ayarlar, "ptt"):
        st.caption("Kategori aramak için önce PTT API bilgilerini kaydedin.")
        return
    ptt_kategori_gez()
    st.divider()
    st.markdown("**Tüm kategori ağacı (PTT bu hesapta hata verebilir)**")
    if gen(st.button, "📥 Kategorileri PTT'den yükle", key="ptt_kat_yukle"):
        try:
            with st.spinner("PTT kategori ağacı alınıyor..."):
                veri = ptt_kategori_agaci(ayarlar)
            st.session_state["ptt_kat_ham"] = json.dumps(veri, ensure_ascii=False)[:60000]
            st.session_state["ptt_kat"] = ptt_kategori_duzlestir(veri)
        except Exception as e:
            st.error(f"Hata: {e}")
    kat = st.session_state.get("ptt_kat")
    if kat is None:
        return
    if not kat:
        st.warning("Kategori listesi okunamadı. Aşağıdaki ham yanıtın ilk kısmını bana gönderin, okuyucuyu ona göre düzelteyim.")
        ham = str(st.session_state.get("ptt_kat_ham", ""))[:3000]
        try:
            st.json(json.loads(ham))
        except Exception:
            st.text(ham)
        return
    ara = st.text_input("Kategori ara (örn. elbise)", key="ptt_kat_ara")
    yaprak = st.checkbox("Sadece en alt (yaprak) kategoriler", value=True, key="ptt_kat_yaprak")
    d = pd.DataFrame(kat)
    if yaprak:
        d = d[~d["Alt kategorisi var"]]
    if ara.strip():
        d = d[d["Kategori"].map(tr_norm).str.contains(tr_norm(ara.strip()), regex=False)]
    st.caption(f"{len(d):,} sonuç" + (" (ilk 300 gösteriliyor)" if len(d) > 300 else ""))
    d = d.head(300)
    st.dataframe(d[["ID", "Kategori"]], hide_index=True)
    secenek = [f"{r.ID} — {r.Kategori}" for r in d.itertuples()]
    if secenek:
        sec = st.selectbox("Varsayılan yapmak istediğiniz kategori", secenek, key="ptt_kat_sec")
        if gen(st.button, "✅ Bunu varsayılan kategori yap", key="ptt_kat_varsayilan"):
            secilen_id = sec.split(" — ")[0].strip()
            pa_al(ayarlar, "ptt")["category_id"] = secilen_id
            ayar_yaz(ayarlar)
            st.success(f"Varsayılan kategori ID: {secilen_id}")


def ptt_sonuc_ozet(metin):
    """PTT tracking-result yanıtını (dokümandaki örnek biçim) okunur özete çevirir."""
    try:
        j = json.loads(metin)
    except Exception:
        return None
    if not isinstance(j, dict):
        return None
    d = j.get("data") if isinstance(j.get("data"), dict) and ("productsSubTrackingResult" in j["data"] or "status" in j["data"]) else j
    alt = d.get("productsSubTrackingResult") or {}
    ozet = (f"Durum: {d.get('status')} | İlerleme: {d.get('progress')} | Toplam: {alt.get('countOfTotalProducts')} | "
            f"Bekleyen: {alt.get('countOfWaitingProducts')} | İşlenen: {alt.get('countOfInProgressProducts')} | "
            f"Tamamlanan: {alt.get('countOfCompletedProducts')} | İptal/hatalı: {alt.get('countOfCancelledProducts')}")
    satirlar = []
    for b in (alt.get("productBasedInfos") or [])[:200]:
        if not isinstance(b, dict):
            continue
        neden = "; ".join(str(x) for x in (b.get("failureReasons") or []))
        satirlar.append({"Barkod": b.get("barcode"), "Durum": b.get("status"), "Mesaj": b.get("message"), "Hata nedenleri": neden})
    return {"ozet": ozet, "satirlar": satirlar}


def ptt_sonuc_sorgula(ayar, takip_id):
    """PTT 'Ürün Güncelleme Kontrol': POST /products/tracking-result/{trackingId}. Dönüş: (http_durum, metin)."""
    tid = str(takip_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,100}", tid):
        raise ValueError("Geçersiz trackingId.")
    r = http("POST", f"{PTT_BASE}/products/tracking-result/{tid}", headers=ptt_header(ayar), timeout=30, tries=2)
    if r.status_code in (404, 405):  # yöntem yanlışsa (405) GET ile dene
        r2 = http("GET", f"{PTT_BASE}/products/tracking-result/{tid}", headers=ptt_header(ayar), timeout=30, tries=2)
        if r2.status_code == 200 or r.status_code == 405:
            r = r2
    return r.status_code, r.text[:4000]


# --------------------------------------------------------------------------
# Trendruum
# --------------------------------------------------------------------------
TR_BASE = "https://api.trendruum.com/api/v1/integration"


def trendruum_token(key, secret):
    r = requests.post(
        f"{TR_BASE}/auth/login",
        json={"client_id": key.strip(), "client_secret": secret.strip()}, timeout=30,
    )
    try:
        j = r.json()
    except Exception:
        j = {}
    token = (j.get("data") or {}).get("token") or j.get("token") or ""
    if r.status_code != 200 or not token:
        raise RuntimeError(f"Trendruum girişi başarısız (HTTP {r.status_code})")
    return token


def trendruum_siparisler(ayar):
    key, secret = kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret")
    if not key or not secret:
        return []
    token = trendruum_token(key, secret)
    r = http("GET", f"{TR_BASE}/orders", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    r.raise_for_status()
    j = r.json()
    return j.get("data") or j.get("orders") or []


def trendruum_ayar(ayar):
    pa = pa_al(ayar, "trendruum")
    brand = pa.get("brand_id") or kimlik(ayar, "trendruum_brand")
    cat = pa.get("category_id") or kimlik(ayar, "trendruum_category")
    uret = bool(pa.get("gecici_barkod", True))
    return str(brand or "").strip(), str(cat or "").strip(), uret, _i(pa.get("kdv"), 20)


def _tr_aciklama(r):
    """Trendruum 'açıklama' alanını zorunlu tutar: tedarikçi açıklaması varsa onu (HTML temizlenmiş), yoksa ürün adını kullanır."""
    ad = str(r.get("urun_adi") or "").strip()
    for alan in ("aciklama", "description", "detay"):
        ham = str(r.get(alan) or "").strip()
        if ham and ham.lower() != "nan":
            temiz = re.sub(r"<[^>]+>", " ", ham)
            temiz = re.sub(r"\s+", " ", html.unescape(temiz)).strip()
            if len(temiz) >= 10:
                return temiz[:4000]
    return ad if len(ad) >= 10 else (ad + " - ürün açıklaması")


def trendruum_urun_listesi(df, ayar):
    pa = pa_al(ayar, "trendruum")
    brand_gen, cat_varsayilan, uret, kdv = trendruum_ayar(ayar)
    if not objectid_mi(brand_gen) and not tedarikci_marka_var_mi(ayar, "trendruum", "brand_id"):
        raise ValueError("Trendruum 'Marka ID' geçersiz/boş (24 karakterlik ID olmalı). Genel Ayarlar'dan ya da tedarikçi ayarından girin.")
    liste, atlanan = [], 0
    for r in kayit_listesi(df, True):
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        barkod = sabit_barkod(kod, uret)
        fiyat = _f(r.get("satis_fiyati"))
        cat = kat_sec(pa, ayar, r.get("kategori"), "trendruum", r.get("barkod"))
        brand = tedarikci_marka(ayar, r.get("tedarikci"), "trendruum", "brand_id", brand_gen)
        if not objectid_mi(brand):
            brand = brand_gen  # tedarikçiye özel marka geçersizse genel marka ID'sine dön
        if not gorsel or fiyat <= 0 or not barkod or not objectid_mi(cat) or not objectid_mi(brand):
            atlanan += 1
            continue
        liste.append({
            "name": str(r["urun_adi"]), "description": _tr_aciklama(r), "model_code": kod, "category_id": cat, "brand_id": brand,
            "children_products": [{
                "barcode": barkod, "stock_code": kod, "price": fiyat,
                "stock": max(_i(r.get("stok")), 0), "tax": kdv, "images": gorsel_dizisi(r, gorsel, 8),
            }],
        })
    return liste, atlanan


def trendruum_kategori_duzlestir(j):
    """GET /categories yanitini (liste ya da {data:[...]}, ic ice sub_categories) duz listeye cevirir."""
    if isinstance(j, dict):
        for a in ("data", "categories", "items", "results"):
            if isinstance(j.get(a), list):
                j = j[a]
                break
        else:
            j = [j]
    cikti, goruldu = [], set()

    def gez(dugum):
        if not isinstance(dugum, dict):
            return
        cid = str(dugum.get("id") or dugum.get("_id") or "").strip()
        alt = dugum.get("sub_categories")
        if objectid_mi(cid) and cid not in goruldu:
            goruldu.add(cid)
            ad = str(dugum.get("name") or "")
            cikti.append({
                "ID": cid, "Kategori": str(dugum.get("full_path") or ad),
                "Uc kategori": "evet" if not alt else "hayir",
            })
        for a in (alt or []):
            gez(a)

    for d in (j if isinstance(j, list) else []):
        gez(d)
    return cikti


def trendruum_kategori_ara(ayar, ad, limit=300):
    ad = str(ad or "").strip()
    if len(ad) < 2:
        raise ValueError("Aramak icin en az 2 harf yazin.")
    token = trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
    r = http("GET", f"{TR_BASE}/categories", params={"name": ad, "limit": int(limit)},
             headers={"Authorization": f"Bearer {token}"}, timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:1500]


def trendruum_kategori_sema(ayar, cid):
    """GET /categories/{id}: kategorinin ozellik ve varyant semasi."""
    if not objectid_mi(cid):
        raise ValueError("Kategori ID 24 karakterlik olmali.")
    token = trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
    r = http("GET", f"{TR_BASE}/categories/{cid}", headers={"Authorization": f"Bearer {token}"}, timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j


def kat_belirtec(t):
    """Turkce-guvenli, ekleri kabaca kirpilmis kelime kumesi (ilk 5 harf)."""
    m = tr_norm(t).translate(str.maketrans("çğöşü", "cgosu"))
    m = re.sub(r"\bt\s*[-/]?\s*shirt", "tshirt", m)
    for _e, _y in (("t-shirt", "tshirt"), ("t shirt", "tshirt"), ("tisort", "tshirt"), ("sweat shirt", "sweatshirt"), ("kapsonlu", "kapuson"), ("kapüşonlu", "kapuson")):
        m = m.replace(_e, _y)  # eş anlamlı yazımlar aynı kök olsun (Tişört = T-Shirt)
    dur = {"ve", "ile", "icin", "diger"}
    # Çorap türü sıfatları (Babet/Patik/Görünmez/Kısa/Bilek/Sneaker çorap) pazarlarda ayrı kategori değildir → Soket Çorap.
    # Böylece 'Babet' kelimesi Kadın Ayakkabı > Babet'e kaçmaz.
    m = re.sub(r"\b(?:(?:babet|patik|gorunmez|kisa|bilek|sneaker|sneakers)\s+)+corap", "soket corap", m)
    m = re.sub(r"\bcorab(?=[a-z]*\b)", "corap", m)  # Çorabı/Çorabını → çorap (b/p ünsüz yumuşaması)
    m = re.sub(r"\b(?:parfumlu|kokulu|bilekli)\b", " ", m)  # 'Parfümlü/Bilekli' sıfatları ürün tipi değildir
    if re.search(r"\bcorap", m) and not re.search(r"soket|kulotlu|tayt|\bdiz|konc|termal", m):
        m += " soket"  # türü belirtilmemiş çorap = soket çorap (PTT'de genel 'Kadın Çorap' yaprağı yok); iki taraf da aynı dönüşümden geçer
    if re.search(r"\bcorap", m) and not re.search(r"spor|futbol|basket|tenis|kosu|kaydirmaz|fitness|yoga|outdoor|trekking|klasik", m):
        m += " klasik"  # PTT erkek çorabı yalnızca 'Klasik' ve 'Spor' yapraklarından oluşur; spor belirtilmemişse klasik
    m = re.sub(r"\bfantezi", "fantazi", m)  # Fantezi = Fantazi
    m = re.sub(r"\bkablosuz\b", "wireless", m)  # 5 harfli kök 'kablo' = 'kablosuz' çakışmasını önler (Şarj Kablosu ≠ Kablosuz Şarj)
    m = re.sub(r"\bsarj alet(?:i|leri|ler)?\b", "sarj cihazi", m)  # PTT/pazarlar: 'Şarj Cihazları'
    m = re.sub(r"\b(?:bilezik kelepce|kelepce bilezik)\b", "bilezik", m)  # tek ürün tipi
    m = re.sub(r"\bbayan", "kadin", m)  # Bayan = Kadın (pazar kategorileri 'Kadın' der)
    m = re.sub(r"\btriko\b", "kazak", m)  # Triko = Kazak (başlıkta 'Triko', kategoride 'Kazak')

    def _kok(w):  # çoğul/iyelik eki: piller = pil, uçları = uç
        if len(w) >= 7 and w.endswith(("leri", "lari")):
            return w[:-4]
        if len(w) >= 6 and w.endswith(("ler", "lar")):
            return w[:-3]
        return w
    return {_kok(w)[:5] for w in re.findall(r"[a-z0-9]+", m) if len(w) > 1 and w not in dur}


def trendruum_agac_yukle(ayar):
    """GET /categories?limit=5000 -> uc kategorilerin duz listesi (tek istek)."""
    token = trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
    r = http("GET", f"{TR_BASE}/categories", params={"limit": 5000},
             headers={"Authorization": f"Bearer {token}"}, timeout=120, tries=2)
    if r.status_code != 200:
        raise RuntimeError(f"Trendruum kategori listesi alinamadi (HTTP {r.status_code})")
    try:
        j = r.json()
    except Exception:
        raise RuntimeError("Trendruum kategori yaniti okunamadi.")
    dugumler = []
    for d in trendruum_kategori_duzlestir(j):
        if d["Uc kategori"] != "evet":
            continue
        son = d["Kategori"].split(">")[-1]
        dugumler.append({"ID": d["ID"], "yol": d["Kategori"], "son": kat_belirtec(son), "tum": kat_belirtec(d["Kategori"])})
    if not dugumler:
        raise RuntimeError("Trendruum kategori listesi bos geldi.")
    return dugumler


def kategori_oner(ted_yol, dugumler):
    """Tedarikci kategorisine en yakin Trendruum uc kategorisi: (ID, yol, guven)."""
    parcalar = [x.strip() for x in re.split(r"[>/|]+", str(ted_yol)) if x.strip()]
    if not parcalar:
        return "", "", "yok"
    sl, st_ = kat_belirtec(parcalar[-1]), kat_belirtec(ted_yol)
    en, en_puan, en_son = None, 0.0, 0.0
    for d in dugumler:
        u = sl | d["son"]
        son_sim = len(sl & d["son"]) / len(u) if u else 0.0
        u2 = st_ | d["tum"]
        tum_sim = len(st_ & d["tum"]) / len(u2) if u2 else 0.0
        puan = 0.65 * son_sim + 0.35 * tum_sim
        if puan > en_puan or (puan == en_puan and en and len(d["yol"]) < len(en["yol"])):
            en, en_puan, en_son = d, puan, son_sim
    if not en or en_puan < 0.3:
        return "", "", "yok"
    guven = "yuksek" if (en_son >= 0.8 and en_puan >= 0.6) else ("orta" if en_son >= 0.5 else "dusuk")
    return en["ID"], en["yol"], guven


def kategori_siralama(liste, aranan):
    """Aranan ada en yakin (son parcasi kisa ve aranani iceren) uc kategorileri uste alir."""
    q = tr_norm(aranan).strip()

    def anahtar(k):
        son = tr_norm(k["Kategori"].split(">")[-1]).strip()
        icerir = all(w in son for w in q.split()) if q else False
        uc = 0 if k.get("Uc kategori", "evet") == "evet" else 1
        return (0 if icerir else 1, uc, abs(len(son) - len(q)), len(k["Kategori"]))

    return sorted(liste, key=anahtar)


def kategoriye_ata_paneli(pid, secilen):
    """Bulucuda secilen pazar yeri kategorisini, bir tedarikci kategorisine tek tikla atar."""
    bilgi = st.session_state.pop(f"ata_bilgi_{pid}", None)
    if bilgi:
        st.success(bilgi)
    df = urunleri_oku()
    if df.empty or "kategori" not in df.columns:
        return
    ana = df["kategori"].dropna().astype(str).map(lambda k: k.split(">>>")[0].strip())
    adet = ana[ana != ""].value_counts()
    if adet.empty:
        return
    mevcut = (pa_al(ayarlar, pid).get("kategori_eslesme") or {})
    isaret = " ✓"
    etiket = {}
    for k in adet.index:
        etiket[f"{k} ({int(adet[k])} ürün){isaret if mevcut.get(k) else ''}"] = k
    sec = st.selectbox("Bu kategoriyi şu tedarikçi kategorisine ata", list(etiket), key=f"ata_sec_{pid}")
    if gen(st.button, "Seçili kategoriyi bu tedarikçi kategorisine ata", key=f"ata_btn_{pid}"):
        k = etiket[sec]
        yeni = dict(mevcut)
        yeni[k] = str(secilen)
        pa_al(ayarlar, pid)["kategori_eslesme"] = yeni
        ayar_yaz(ayarlar)
        st.session_state[f"ata_bilgi_{pid}"] = f"'{k}' kategorisi artık {secilen} ID'sine eşleşti. Önceki gönderilmiş ürünler değişmez; gerekirse silip yeniden gönderin."
        st.rerun()


def trendruum_kategori_bulucu():
    if not pazar_bagli(ayarlar, "trendruum"):
        st.caption("Kategori aramak icin once Trendruum API bilgilerini kaydedin.")
        return
    st.caption("Urun tipini yazin (ornek: laptop, kulaklik, tencere). 'Uc kategori = evet' olanlari secin.")
    c1, c2 = st.columns([3, 1])
    ad = c1.text_input("Kategori adi", key="trk_ara_ad")
    if gen(c2.button, "Ara", key="trk_ara_btn"):
        try:
            kod, j, ham = trendruum_kategori_ara(ayarlar, ad)
            st.session_state["trk_sonuc"] = {
                "kod": kod, "ham": ham, "json": j,
                "liste": kategori_siralama(trendruum_kategori_duzlestir(j), ad) if j is not None else [],
            }
        except Exception as e:
            st.session_state["trk_sonuc"] = None
            st.error(f"Hata: {e}")
    g = st.session_state.get("trk_sonuc")
    if not g:
        return
    if g["kod"] != 200:
        st.error(f"Trendruum yaniti: HTTP {g['kod']}")
    if not g["liste"]:
        st.warning("Sonuc bulunamadi; farkli bir kelime deneyin.")
        with st.expander("Ham yanit"):
            st.text(g["ham"])
        return
    d = pd.DataFrame(g["liste"]).head(200)
    st.caption(f"{len(g['liste'])} sonuç; aranan ada en yakın olanlar üstte.")
    st.dataframe(d, hide_index=True)
    secenek = [f"{r.ID} — {r.Kategori}" for r in d.itertuples()]
    sec = st.selectbox("Listeden sec", secenek, key="trk_sec")
    secilen = sec.split(" — ")[0].strip()
    mevcut_vk = pa_al(ayarlar, "trendruum").get("category_id") or "(boş)"
    st.caption(f"Şu an kayıtlı varsayılan kategori ID: {mevcut_vk}")
    kategoriye_ata_paneli("trendruum", secilen)
    k1, k2 = st.columns(2)
    if gen(k1.button, "Varsayilan kategori yap", key="trk_varsayilan"):
        varsayilan_kategori_yaz("trendruum", secilen)
    if gen(k2.button, "Bu kategorinin zorunlu alanlari", key="trk_sema"):
        try:
            kod, j = trendruum_kategori_sema(ayarlar, secilen)
            st.session_state["trk_sema_sonuc"] = (secilen, kod, j)
        except Exception as e:
            st.error(f"Hata: {e}")
    sm = st.session_state.get("trk_sema_sonuc")
    if sm and sm[0] == secilen:
        j = sm[2] if isinstance(sm[2], dict) else {}
        j = j.get("data") if isinstance(j.get("data"), dict) else j
        st.caption(f"Yanit: HTTP {sm[1]}")
        for baslik, anahtar in (("Ozellikler", "attributes"), ("Varyantlar", "variants")):
            for x in (j.get(anahtar) or []):
                if isinstance(x, dict):
                    st.write(f"- {baslik}: {x.get('name')} ({x.get('slug')})" + (" - ZORUNLU" if x.get("required") else ""))


def trendruum_gonder(ayar, liste, ilerleme=None):
    token = trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    kayit = [(u["model_code"], u) for u in liste]

    def gonder(grup):
        r = http("POST", f"{TR_BASE}/products/bulk", json={"products": grup}, headers=h, timeout=60, tries=2)
        return r.status_code in (200, 201, 202), yanit_ozet(r)

    ok_k, hata_k, loglar = paketle(kayit, 50, gonder, ilerleme, "Trendruum", durdur=3)
    return len(ok_k), len(hata_k), loglar


SON_YANIT = _P("SON_YANIT", lambda: {})  # pazar -> son güncelleme isteğinin ham yanıtı (teşhis için)


def trendruum_guncelle(ayar, df, ilerleme=None):
    token = trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    _, _, uret, _ = trendruum_ayar(ayar)
    kayit, atlanan = [], 0
    for r in kayit_listesi(df):
        fiyat = _f(r.get("satis_fiyati"))
        sb = sabit_barkod(r["barkod"], uret)
        if not sb:
            atlanan += 1
            continue
        govde = {"barcode": sb, "stock": max(_i(r.get("stok")), 0)}
        if fiyat > 0:  # fiyati olmayan urunde sadece STOK gider (tukenen urun satista kalmasin)
            govde["price"] = fiyat
        kayit.append((str(r["barkod"]), govde))

    def gonder(grup):
        parcalar = [[p for p in grup if "price" in p], [p for p in grup if "price" not in p]]
        toplam, guncel_top, mesajlar = 0, 0, []
        for parca in parcalar:
            if not parca:
                continue
            r = http("POST", f"{TR_BASE}/products/bulk-update", json={"products": parca}, headers=h, timeout=120)
            SON_YANIT["trendruum"] = {"istek_ornek": parca[:3], "kod": r.status_code, "yanit": (r.text or "")[:3000]}
            if r.status_code != 200:
                return False, yanit_ozet(r)
            try:
                d = r.json().get("data") or {}
            except Exception:
                d = {}
            guncel = d.get("updated_count")
            toplam += len(parca)
            guncel_top += guncel if guncel is not None else len(parca)
            mesajlar.append(yanit_ozet(r))
        if guncel_top == 0 and toplam > 0:
            return False, f"0/{toplam} ürün güncellendi; barkodlar Trendruum mağazasında bulunamadı olabilir. " + " | ".join(mesajlar)
        uyari = f" (UYARI: {toplam - guncel_top} ürün güncellenmedi)" if guncel_top < toplam else ""
        return True, f"güncellenen: {guncel_top}/{toplam}{uyari}"

    ok_k, hata_k, loglar = paketle(kayit, 1000, gonder, ilerleme, "Trendruum")
    return _sonuc("trendruum", ok_k, hata_k, loglar, atlanan)


_UK_ONBELLEK = _P("_UK_ONBELLEK", lambda: {})  # pid -> (zaman, {barkod: kategori_id})


def urun_kat_haritasi(pid):
    """Ürün başlığına göre bulunmuş ürün-bazlı kategori eşleşmeleri (durum_kv'de saklanır; 30 sn önbellek)."""
    t, d = _UK_ONBELLEK.get(pid, (0, None))
    if d is None or time.time() - t > 30:
        d = kv_oku(f"urun_kat:{pid}", {}) or {}
        _UK_ONBELLEK[pid] = (time.time(), d)
    return d


def urun_kat_yaz(pid, harita):
    kv_yaz(f"urun_kat:{pid}", harita)
    _UK_ONBELLEK[pid] = (time.time(), harita)


_KR_ONBELLEK = _P("_KR_ONBELLEK", lambda: {})


def kat_red_haritasi(pid):
    """Doğrulamadan geçemeyen ürünler: {barkod: 'x' (hiçbir eşleşme güvenli değil → gönderme) | 'u' (tedarikçi eşleşmesi güvensiz, ürün-bazlı olanı kullan)}."""
    t, d = _KR_ONBELLEK.get(pid, (0, None))
    if d is None or time.time() - t > 30:
        d = kv_oku(f"kat_red:{pid}", {}) or {}
        _KR_ONBELLEK[pid] = (time.time(), d)
    return d


def kategori_dogrula(pid):
    """GÜVENLİK KAPISI: bir pazar için, ürüne atanacak kategoriyi ürün başlığı + tedarikçi kategorisiyle ÜRÜN ÜRÜN doğrular.
    Güvensiz olanlar kat_red kaydına yazılır; kat_sec onları artık döndürmez (yanlış kategoriye ürün gitmez)."""
    pa = pa_al(ayarlar, pid)
    dug = globals()[_KAT_YUKLEYICI[pid]](ayarlar)
    on = baglam_onhazirla(dug)
    idx = {str(d["ID"]): j for j, d in enumerate(dug)}
    d_ = urunleri_oku()
    ukh = urun_kat_haritasi(pid)
    red, ornek, kontrol, gecenler = {}, [], 0, []
    for b_, ad_, kat_ in zip(d_["barkod"].astype(str), d_["urun_adi"].astype(str), d_["kategori"].fillna("").astype(str)):
        ana = kat_.split(">>>")[0].strip()
        v = kategori_id(pa, ayarlar, kat_, pid)
        u = str(ukh.get(b_, "") or "").strip()
        if not v and not u:
            continue
        T = urun_belirtec(ad_, kat_)

        def gecerli(cid):
            j = idx.get(str(cid))
            if j is None:
                return True  # pazar listesinde bulunamayan ID doğrulanamaz; dokunma
            return urun_kat_uygun_mu(dug[j], on[j], T, ad_, kat_)
        kontrol += 1
        if v and gecerli(v):
            gecenler.append(b_)
            continue
        if u and gecerli(u):
            if v:
                red[b_] = "u"
            gecenler.append(b_)
            continue
        red[b_] = "x"
        if len(ornek) < 60:
            cid = v or u
            j = idx.get(str(cid))
            ornek.append({"Ürün": ad_[:80], "Atanmış kategori": dug[j]["yol"][-80:] if j is not None else str(cid)})
    kv_yaz(f"kat_red:{pid}", red)
    _KR_ONBELLEK[pid] = (time.time(), red)
    kv_yaz(f"kat_ok:{pid}", gecenler)
    _KO_ONBELLEK[pid] = (time.time(), set(gecenler))
    return {"kontrol": kontrol, "red": sum(1 for x in red.values() if x == "x"), "ornek": ornek, "gecen": len(gecenler)}


_KO_ONBELLEK = _P("_KO_ONBELLEK", lambda: {})


def kat_ok_kumesi(pid):
    """Güvenlik kapısından GEÇMİŞ barkodlar (kategori_dogrula çalıştırılmadıysa None)."""
    t, d = _KO_ONBELLEK.get(pid, (0, None))
    if time.time() - t > 30:
        v = kv_oku(f"kat_ok:{pid}", None)
        d = set(map(str, v)) if isinstance(v, list) else None
        _KO_ONBELLEK[pid] = (time.time(), d)
    return d


_AGAC_ONB = _P("_AGAC_ONB", lambda: {})
_UA_ONB = _P("_UA_ONB", lambda: {"t": 0, "d": {}})


def pazar_agac(pid):
    """Pazarın uç kategori ağacı + bağlam önhazırlığı + ID dizini (1 saat önbellek). Alınamazsa None (2 dk sonra yeniden dener)."""
    t, v = _AGAC_ONB.get(pid, (0, None))
    if time.time() - t > (3600 if v else 120):
        try:
            dug = globals()[_KAT_YUKLEYICI[pid]](ayarlar)
            v = (dug, baglam_onhazirla(dug), {str(d["ID"]): j for j, d in enumerate(dug)})
        except Exception:
            v = None
        _AGAC_ONB[pid] = (time.time(), v)
    return v


def urun_adi_bul(barkod):
    if time.time() - _UA_ONB["t"] > 120 or not _UA_ONB["d"]:
        try:
            d_ = urunleri_oku()
            _UA_ONB["d"] = dict(zip(d_["barkod"].astype(str), d_["urun_adi"].astype(str)))
        except Exception:
            pass
        _UA_ONB["t"] = time.time()
    return _UA_ONB["d"].get(str(barkod), "")


def kat_dogru(pid, cid, ad, kat):
    """Bu kategori bu ürüne CANLI olarak uyuyor mu? True/False; ağaç alınamazsa None."""
    ag = pazar_agac(pid)
    if ag is None:
        return None
    dug, on, idx = ag
    j = idx.get(str(cid))
    if j is None:
        return False
    T = urun_belirtec(ad, kat)
    return bool(urun_kat_uygun_mu(dug[j], on[j], T, ad, kat))


def kat_sec(pa, ayar, kategori, pid, barkod=None):
    """GÖNDERİM için kategori. Her ürün için CANLI karar: önce ürün başlığından bulunan (ürün-bazlı) eşleşme, o uymuyorsa tedarikçi
    kategorisi eşleşmesi; ikisi de ürün başlığıyla UYUMLU değilse kategori verilmez (ürün gönderilmez). Varsayılan kategori kullanılmaz."""
    if barkod is None or pid not in _KAT_YUKLEYICI:
        return kat_sec_ham(pa, ayar, kategori, pid, barkod)
    ad = urun_adi_bul(barkod)
    _oy = (ayar.get("kat_onayli") or {}).get(pid) or {}
    if str(kategori) in _oy:  # İNSAN ONAYLI tedarikçi-kategorisi eşleşmesi (sihirbazdan): güvenilir; yalnızca açık ürün-tipi çelişkisi engeller
        _c = str(_oy[str(kategori)] or "").strip()
        if not _c:
            return ""  # 'bu kategoriyi gönderme'
        if _c != "@baslik":
            try:
                _ag = pazar_agac(pid)
                _j = _ag[2].get(_c) if _ag else None
                if _j is None or not tip_celiskisi(_ag[0][_j], ad):
                    return _c
            except Exception:
                return _c

    if ayar.get("kat_sadece_onayli") and str(kategori) not in _oy:  # KATI MOD: insan onayı olmayan tedarikçi kategorisi hiçbir pazara gitmez
        return ""
    u = str(urun_kat_haritasi(pid).get(str(barkod), "") or "").strip()
    v = str(kategori_id(pa, ayar, kategori, pid) or "").strip()
    for cid, ham in ((u, True), (v, False)):
        if not cid or (pid == "trendruum" and not objectid_mi(cid)):
            continue
        d = kat_dogru(pid, cid, ad, kategori)
        if d is True or (d is None and ham):  # ağaç alınamadıysa yalnızca başlıktan bulunan kullanılır
            return cid
    return ""


def kat_sec_ham(pa, ayar, kategori, pid, barkod=None):
    """Eslesmis kategori ID'si (önce tedarikçi kategorisi eşleşmesi, sonra ürün başlığından bulunan ürün-bazlı eşleşme);
    yoksa varsayilan SADECE 'varsayilan kategoriyi kullan' acikken. 'Güvenlik kapısı' (kategori_dogrula) güvensiz bulduğu ürünlere kategori vermez."""
    bayrak = kat_red_haritasi(pid).get(str(barkod)) if barkod is not None else None
    v = kategori_id(pa, ayar, kategori, pid)
    if v and bayrak is None and (pid != "trendruum" or objectid_mi(v)):  # geçersiz (24 karakterlik ID olmayan) eşleştirme yok sayılır, varsayılana düşer
        return v
    if bayrak == "x":
        return ""
    if barkod is not None:
        u = str(urun_kat_haritasi(pid).get(str(barkod), "") or "").strip()
        if u and (pid != "trendruum" or objectid_mi(u)):
            return u
    if pa.get("varsayilan_kategori_kullan"):
        return str(pa.get("category_id") or "").strip()
    return ""


def yol_anahtari(kategori, n=None):
    """'A >>> B >>> C' → 'A>>>B>>>C' (boşluksuz, ilk n parça)."""
    p = [x.strip() for x in str(kategori or "").split(">>>") if x.strip()]
    return ">>>".join(p if n is None else p[:n])


def kategori_id(pa, ayar, kategori, pid):
    ana = str(kategori or "").split(">>>")[0].strip()
    em = pa.get("kategori_eslesme") or {}
    p = [x.strip() for x in str(kategori or "").split(">>>") if x.strip()]
    for n in range(len(p), 1, -1):  # önce EN ÖZEL (en derin) tedarikçi kategori yolu, sonra daha genel
        v = em.get(">>>".join(p[:n]))
        if v:
            return str(v).strip()
    v = em.get(ana)
    if not v and pid == "trendruum":  # eski sürümden kalan eşleştirme
        v = (ayar.get("kategori_eslesme") or {}).get(ana)
    return str(v).strip() if v else ""


# --------------------------------------------------------------------------
# Gönderim orkestrasyonu
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Pazarama (stok + fiyat güncelleme; ürün oluşturma ikinci aşamada)
# --------------------------------------------------------------------------
PZ_GIRIS = "https://isortagimgiris.pazarama.com/connect/token"
PZ_BASE = "https://isortagimapi.pazarama.com"
_PZ_TOKEN = _P("_PZ_TOKEN", lambda: {"t": 0, "v": ""})


def pazarama_token(ayar, zorla=False):
    """client_credentials (Basic: API Key:Secret), scope merchantgatewayapi.fullaccess; token ~1 saat geçerli, 50 dk önbelleklenir."""
    if not zorla and _PZ_TOKEN["v"] and time.time() - _PZ_TOKEN["t"] < 3000:
        return _PZ_TOKEN["v"]
    k, x = kimlik(ayar, "pazarama_key").strip(), kimlik(ayar, "pazarama_secret").strip()
    tok = base64.b64encode(f"{k}:{x}".encode()).decode()
    sc = "merchantgatewayapi.fullaccess"
    # Pazarama'nın kimlik doğrulama biçimi belgelerde net değil: sırayla üç biçim denenir, ilk çalışan kullanılır.
    denemeler = [
        ("Basic başlık + scope", {"Authorization": f"Basic {tok}"}, {"grant_type": "client_credentials", "scope": sc}),
        ("Gövdede client_id/secret + scope", {}, {"grant_type": "client_credentials", "client_id": k, "client_secret": x, "scope": sc}),
        ("Basic başlık, scope yok", {"Authorization": f"Basic {tok}"}, {"grant_type": "client_credentials"}),
    ]
    sonuclar = []
    for ad, ek_baslik, veri in denemeler:
        try:
            r = requests.post(PZ_GIRIS, headers={"Content-Type": "application/x-www-form-urlencoded", **ek_baslik}, data=veri, timeout=30)
        except Exception as e:
            sonuclar.append(f"{ad}: bağlantı hatası {e}")
            continue
        try:
            j = r.json()
        except Exception:
            j = {}
        d_ = j.get("data") if isinstance(j.get("data"), dict) else {}
        v = d_.get("accessToken") or d_.get("access_token") or j.get("access_token") or j.get("accessToken") or ""
        if r.status_code == 200 and v:
            _PZ_TOKEN.update(t=time.time(), v=v)
            return v
        sonuclar.append(f"{ad}: HTTP {r.status_code} {(r.text or '')[:160]}")
    raise RuntimeError("Pazarama girişi başarısız. Denenen biçimler: " + " || ".join(sonuclar))


def pazarama_istek(ayar, yol, govde):
    h = {"Authorization": f"Bearer {pazarama_token(ayar)}", "Content-Type": "application/json"}
    r = http("POST", f"{PZ_BASE}{yol}", json=govde, headers=h, timeout=120, tries=2)
    if r.status_code == 401:  # token süresi dolmuş olabilir
        _PZ_TOKEN["v"] = ""
        h["Authorization"] = f"Bearer {pazarama_token(ayar, zorla=True)}"
        r = http("POST", f"{PZ_BASE}{yol}", json=govde, headers=h, timeout=120, tries=1)
    SON_YANIT["pazarama"] = {"yol": yol, "istek_ornek": (govde.get("items") or govde.get("products") or [])[:3], "kod": r.status_code, "yanit": (r.text or "")[:3000]}
    ok = r.status_code in (200, 201, 202)
    try:  # HTTP 200 olsa bile gövdede success=false olabilir
        j = r.json()
        if isinstance(j, dict) and j.get("success") is False:
            ok = False
    except Exception:
        pass
    return ok, yanit_ozet(r)


def pazarama_guncelle(ayar, df, ilerleme=None):
    kayit, atlanan, tukenen_atlanan = [], 0, 0
    son = son_fiyatlar("pazarama")
    for r in kayit_listesi(df):
        kod = str(r["barkod"]).strip()
        fiyat = fiyat_belirle(r, son)
        stok = max(_i(r.get("stok")), 0)
        if not kod:
            atlanan += 1
            continue
        govde = {"code": kod, "stock": stok}
        if fiyat > 0:  # fiyatı olmayan üründe yalnızca STOK gider (tükenen ürün satışta kalmasın)
            govde["price"] = fiyat
        else:
            atlanan += 1
            if stok == 0:
                tukenen_atlanan += 1
        kayit.append((kod, govde))

    def gonder(grup):
        stok_k = [{"code": g["code"], "stockCount": g["stock"]} for g in grup]
        ok1, m1 = pazarama_istek(ayar, "/product/updateStock", {"items": stok_k})
        if not ok1 and "404" in m1 and len(stok_k) > 1:
            # 404: paketteki kodlardan biri/birkaçı Pazarama'da yok. Paketi tekrar tekrar ikiye bölüp Pazarama'da OLAN ürünleri güncelle.
            gecen, eksik, kalan_cagri = [], [], [240]

            def _bol(parca):
                if kalan_cagri[0] <= 0:
                    return None  # çağrı bütçesi bitti: bu parça belirsiz
                kalan_cagri[0] -= 1
                o_, mm_ = pazarama_istek(ayar, "/product/updateStock", {"items": parca})
                time.sleep(0.5)
                if o_:
                    gecen.extend(x["code"] for x in parca)
                    return True
                if "404" not in mm_:
                    return False  # 404 dışı hata (kimlik, hız sınırı vb.): bölmenin anlamı yok
                if len(parca) == 1:
                    eksik.append(parca[0]["code"])
                    return True
                orta = len(parca) // 2
                r1, r2 = _bol(parca[:orta]), _bol(parca[orta:])
                return r1 is not False and r2 is not False

            # Hızlı ön kontrol: paketten eşit aralıklı 8 kodu TEK TEK dene. Hepsi 404 ise pakette Pazarama'da olan ürün yok sayılır
            # (1000'lik paketi dibine kadar bölmek yüzlerce çağrı harcar).
            _adim = max(1, len(stok_k) // 8)
            _ornek = stok_k[::_adim][:8]
            _var = 0
            for _o in _ornek:
                _okx, _mmx = pazarama_istek(ayar, "/product/updateStock", {"items": [_o]})
                time.sleep(0.4)
                if _okx:
                    _var += 1
                    gecen.append(_o["code"])
                elif "404" not in _mmx:
                    return False, "stok: " + _mmx
            if _var == 0:
                _yn = ((SON_YANIT.get("pazarama") or {}).get("yanit") or "")[:160].replace("\n", " ")
                return True, (f"stok: bu pakette örnek alınan {len(_ornek)} ürünün hiçbiri Pazarama'da yok (404); paketteki {len(stok_k):,} ürün Pazarama'da yok sayıldı "
                              f"(güncellenecek ürün yok). Örnek kod: {_ornek[0]['code']}. Pazarama yanıtı: {_yn or '(boş)'}")
            gecen.clear()  # ön kontrolde bulunanlar tam bölmede yeniden işlenir
            durum_ = _bol(stok_k)
            if durum_ is False:
                return False, "stok: " + m1 + " (404 dışı hata nedeniyle bölme durduruldu)"
            belirsiz = len(stok_k) - len(gecen) - len(eksik)
            if not gecen:
                return True, (f"stok: bu pakette {len(eksik):,} ürün Pazarama'da bulunamadı (güncellenecek ürün yok)"
                              + (f", {belirsiz:,} ürün belirsiz kaldı (çağrı sınırı)" if belirsiz else "") + f". Örnek kod: {(eksik or [''])[0]}")
            gecen_s = set(gecen)
            grup = [g for g in grup if g["code"] in gecen_s]
            stok_k = [x for x in stok_k if x["code"] in gecen_s]
            m1 = f"(404 nedeniyle bölündü: {len(gecen):,} güncellendi, {len(eksik):,} Pazarama'da yok" + (f", {belirsiz:,} belirsiz" if belirsiz else "") + f"; örnek yok: {(eksik or [''])[0]}) " + m1
        elif not ok1:
            return False, "stok: " + m1
        fiyat_k = [{"code": g["code"], "listPrice": g["price"], "salePrice": g["price"]} for g in grup if "price" in g]
        if not fiyat_k:
            return True, f"stok: {len(stok_k)} kayıt kuyruğa alındı. " + m1
        time.sleep(10)  # Pazarama iki çağrı arasında ~10 sn bekletmeyi öneriyor
        ok2, m2 = pazarama_istek(ayar, "/product/updatePrice", {"items": fiyat_k})
        return ok2, (f"stok+fiyat: {len(stok_k)}/{len(fiyat_k)} kayıt kuyruğa alındı (Pazarama işlemi arka planda yapar). " + m2) if ok2 else "fiyat: " + m2

    ok_k, hata_k, loglar = paketle(kayit, 1000, gonder, ilerleme, "Pazarama", bekle=10)
    return _sonuc("pazarama", ok_k, hata_k, loglar, atlanan, tukenen_atlanan)


def guid_mi(v):
    return bool(re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", str(v or "").strip()))


def pazarama_get(ayar, yol, params=None):
    h = {"Authorization": f"Bearer {pazarama_token(ayar)}"}
    r = http("GET", f"{PZ_BASE}{yol}", params=params, headers=h, timeout=120, tries=2)
    if r.status_code == 401:
        _PZ_TOKEN["v"] = ""
        h["Authorization"] = f"Bearer {pazarama_token(ayar, zorla=True)}"
        r = http("GET", f"{PZ_BASE}{yol}", params=params, headers=h, timeout=120, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    SON_YANIT["pazarama_get"] = {"yol": yol, "kod": r.status_code, "yanit": (r.text or "")[:3000]}
    return r.status_code, j, (r.text or "")[:3000]


def _pz_veri(j):
    return j.get("data") if isinstance(j, dict) and "data" in j else j


def pazarama_kategori_duzlestir(j):
    """Kategori ağacı yanıtı (iç içe children ya da parentId'li düz liste) -> [{ID, Kategori, Uc kategori}]. Alan adları esnek okunur."""
    veri = _pz_veri(j)
    if isinstance(veri, dict):
        for a in ("categories", "items", "result", "list", "data"):
            if isinstance(veri.get(a), list):
                veri = veri[a]
                break
        else:
            veri = [veri]
    kayit, goruldu = {}, set()

    def gez(d, ust_yol, ust_id):
        if not isinstance(d, dict):
            return
        cid = str(d.get("id") or d.get("categoryId") or "").strip()
        ad = str(d.get("displayName") or d.get("name") or "").strip()
        alt = next((d[a] for a in ("children", "subCategories", "sub_categories", "childCategories") if isinstance(d.get(a), list)), None)
        yol = (ust_yol + " > " + ad) if ust_yol else ad
        if cid and cid not in goruldu:
            goruldu.add(cid)
            yaprak = d.get("leaf") if d.get("leaf") is not None else d.get("isLeaf")
            kayit[cid] = {"ad": ad, "yol": yol, "ust": str(d.get("parentId") or ust_id or ""), "yaprak": yaprak, "alt": bool(alt)}
        for a in (alt or []):
            gez(a, yol, cid)
    for d in (veri if isinstance(veri, list) else []):
        gez(d, "", "")
    # düz liste (parentId) ise yolları kur
    if kayit and not any(k["alt"] for k in kayit.values()) and any(k["ust"] in kayit for k in kayit.values()):
        cocuklu = {k["ust"] for k in kayit.values()}

        def yol_kur(cid, derin=0):
            k = kayit[cid]
            if k["ust"] in kayit and derin < 12:
                return yol_kur(k["ust"], derin + 1) + " > " + k["ad"]
            return k["ad"]
        for cid, k in kayit.items():
            k["yol"] = yol_kur(cid)
            k["alt"] = cid in cocuklu
    cikti = []
    yapisal = any(k["alt"] for k in kayit.values())  # çocuk yapısı biliniyorsa yaprak = çocuğu olmayan (API bayrağına güvenme)
    for cid, k in kayit.items():
        uc = (not k["alt"]) if yapisal else (k["yaprak"] if isinstance(k["yaprak"], bool) else (not k["alt"]))
        cikti.append({"ID": cid, "Kategori": k["yol"], "Uc kategori": "evet" if uc else "hayir"})
    return cikti


def pazarama_agac_yukle(ayar):
    kod, j, ham = pazarama_get(ayar, "/category/getCategoryTree")
    if kod != 200 or j is None:
        raise RuntimeError(f"Pazarama kategori ağacı alınamadı (HTTP {kod}): {ham[:300]}")
    dz = pazarama_kategori_duzlestir(j)
    if not dz:
        raise RuntimeError("Pazarama kategori listesi okunamadı. Ham yanıt: " + ham[:300])
    return dz


def pazarama_oto_dugumler(ayar):
    out = []
    for k in pazarama_agac_yukle(ayar):
        if k["Uc kategori"] != "evet":
            continue
        out.append({"ID": k["ID"], "yol": k["Kategori"], "son": kat_belirtec(k["Kategori"].split(">")[-1]), "tum": kat_belirtec(k["Kategori"])})
    return out


_PZ_OZ = _P("_PZ_OZ", lambda: {})  # categoryId -> (zaman, zorunlu özellikler n11 biçiminde)


def pazarama_zorunlu_ozellikler(ayar, cid):
    """Kategorinin ZORUNLU özellikleri. n11_ozellik_sec ile uyumlu biçime çevrilir; hata olursa None."""
    cid = str(cid)
    o = _PZ_OZ.get(cid)
    if o and time.time() - o[0] < (6 * 3600 if o[1] is not None else 600):
        return o[1]
    try:
        kod, j, _ = pazarama_get(ayar, "/category/getCategoryWithAttributes", {"Id": cid})
    except Exception:
        _PZ_OZ[cid] = (time.time(), None)  # başarısızlığı 10 dk hatırla: her yeniden çalışmada API'yi dövmesin
        return None
    if kod != 200 or j is None:
        _PZ_OZ[cid] = (time.time(), None)
        return None
    veri = _pz_veri(j)
    if isinstance(veri, list) and veri:
        veri = veri[0]
    ozl = []
    if isinstance(veri, dict):
        for a in ("attributes", "categoryAttributes", "attributeList"):
            if isinstance(veri.get(a), list):
                ozl = veri[a]
                break
    zor = []
    for x in ozl:
        if not isinstance(x, dict):
            continue
        if not any(x.get(a) for a in ("isRequired", "required", "isMandatory", "mandatory")):
            continue
        vals = []
        for v in (x.get("attributeValues") or x.get("values") or []):
            if isinstance(v, dict):
                vid = v.get("id") if v.get("id") is not None else v.get("attributeValueId")
                vad = v.get("displayName") or v.get("name") or v.get("value") or ""
                if vid is not None and vad:
                    vals.append({"id": vid, "value": vad})
        zor.append({"attributeId": x.get("id") or x.get("attributeId"), "attributeName": x.get("displayName") or x.get("name") or "",
                    "isMandatory": True, "attributeValues": vals})
    _PZ_OZ[cid] = (time.time(), zor)
    return zor


def pazarama_urun_listesi(df, ayar):
    pa = pa_al(ayar, "pazarama")
    brand_gen = str(pa.get("brand_id") or "").strip()
    if not guid_mi(brand_gen) and not tedarikci_marka_var_mi(ayar, "pazarama", "brand_id"):
        raise ValueError("Pazarama 'Marka ID' geçersiz/boş (uzun kimlik kodu olmalı). Pazarama ayarlarındaki 'Marka bulucu'yu kullanın.")
    kdv, desi = _i(pa.get("kdv"), 20), _f(pa.get("desi"), 1.0) or 1.0
    notr = bool(pa.get("ozellik_notr", True))
    kayitlar_ = kayit_listesi(df, True)
    from concurrent.futures import ThreadPoolExecutor
    kats = sorted({str(kat_sec(pa, ayar, r.get("kategori"), "pazarama", r.get("barkod"))) for r in kayitlar_} - {""})
    sema = {}
    # Önbellekte olmayan kategoriler için en fazla ~25 sn harca; yetmeyenler şemasız geçilir (sayfa donmasın)
    from concurrent.futures import as_completed
    _ex = ThreadPoolExecutor(max_workers=8)
    _fs = {_ex.submit(pazarama_zorunlu_ozellikler, ayar, c): c for c in kats}
    try:
        for _f_ in as_completed(_fs, timeout=25):
            sema[_fs[_f_]] = _f_.result()
    except Exception:
        pass
    _ex.shutdown(wait=False, cancel_futures=True)
    for c_ in kats:
        sema.setdefault(c_, None)
    liste, atlanan = [], 0
    eksik_say, eksik_ornek = Counter(), {}
    for r in kayitlar_:
        gorsel = https_yap(str(r.get("gorsel", "")).strip())
        kod = str(r["barkod"]).strip()
        fiyat = round(_f(r.get("satis_fiyati")), 2)
        cat = str(kat_sec(pa, ayar, r.get("kategori"), "pazarama", r.get("barkod")) or "").strip()
        brand = tedarikci_marka(ayar, r.get("tedarikci"), "pazarama", "brand_id", brand_gen)
        if not guid_mi(brand):
            brand = brand_gen
        if not gorsel.startswith("http") or fiyat <= 0 or not kod or not guid_mi(cat) or not guid_mi(brand):
            atlanan += 1
            continue
        ad = str(r["urun_adi"]).strip()
        atr = []
        if sema.get(cat):
            sec_, eksik_ = n11_ozellik_sec(sema[cat], ad + " " + str(r.get("kategori") or "").replace(">>>", " "), notr)
            if eksik_:
                atlanan += 1
                for e_ in eksik_:
                    eksik_say[e_] += 1
                    eksik_ornek.setdefault(e_, kod)
                continue
            atr = [{"attributeId": a["id"], "attributeValueId": a["valueId"]} for a in sec_]
        liste.append({
            "name": ad[:200], "displayName": ad[:200], "description": _tr_aciklama(r), "brandId": brand, "categoryId": cat,
            "desi": desi, "code": kod, "groupCode": kod, "stockCount": max(_i(r.get("stok")), 0), "currencyType": "TRY",
            "listPrice": fiyat, "salePrice": fiyat, "vatRate": kdv, "images": [{"imageurl": u_} for u_ in gorsel_dizisi(r, gorsel, 8)], "attributes": atr,
        })
    try:
        st.session_state["pz_oz_eksik"] = (dict(eksik_say), eksik_ornek)
    except Exception:
        pass
    return liste, atlanan


def pz_takip_ekle(bid, en_fazla=300):
    liste = [str(x) for x in (kv_oku("takip:pazarama", []) or []) if str(x) != str(bid)]
    kv_yaz("takip:pazarama", (liste + [str(bid)])[-en_fazla:])


def pazarama_urun_gonder(ayar, liste, ilerleme=None):
    kayit = [(u["code"], u) for u in liste]

    def gonder(grup):
        ok, ozet = pazarama_istek(ayar, "/product/create", {"products": grup})
        if ok:
            m = re.search(r'"batchRequestId"\s*:\s*"?([\w-]+)', (SON_YANIT.get("pazarama") or {}).get("yanit", ""))
            if m:
                pz_takip_ekle(m.group(1))
                ozet += f" | batchRequestId: {m.group(1)} (kabul = ürün onayı değildir; sonucu 'Pazarama gönderim sonucu'ndan sorgulayın)"
        return ok, ozet

    ok_k, hata_k, loglar = paketle(kayit, 100, gonder, ilerleme, "Pazarama", durdur=3, bekle=10)
    return len(ok_k), len(hata_k), loglar


def pazarama_batch_sorgula(ayar, bid):
    return pazarama_get(ayar, "/product/getProductBatchResult", {"BatchRequestId": str(bid).strip()})


def pazarama_batch_goster(ayar, bid):
    try:
        kod, j, ham = pazarama_batch_sorgula(ayar, bid)
    except Exception as e:
        st.error(f"Sorgulanamadı: {e}")
        return
    (st.success if kod == 200 else st.error)(f"Pazarama sonucu {bid}: HTTP {kod}")
    if j is None:
        st.code(ham)
        return
    durum, mesaj, ornek = Counter(), Counter(), {}

    def gez(x):
        if isinstance(x, dict):
            d = x.get("status") or x.get("state")
            if d is not None and not isinstance(d, (dict, list)):
                durum[str(d)] += 1
            kod_ = str(x.get("code") or x.get("stockCode") or "")
            for k_ in ("failReason", "errorMessage", "message", "error", "reason", "failMessage"):
                v = x.get(k_)
                if isinstance(v, str) and v.strip() and "başar" not in v.lower() and v.strip().lower() not in ("ok", "success"):
                    mesaj[v.strip()[:220]] += 1
                    ornek.setdefault(v.strip()[:220], kod_)
            for v in x.values():
                if isinstance(v, (dict, list)):
                    gez(v)
        elif isinstance(x, list):
            for e in x:
                gez(e)
    gez(j)
    if durum:
        st.write("Durumlar: " + ", ".join(f"**{k}**: {n}" for k, n in durum.most_common()))
    if mesaj:
        st.error("Reddetme / hata nedenleri (en sık):")
        st.dataframe(pd.DataFrame([{"Neden": m, "Adet": n, "Örnek kod": ornek.get(m, "")} for m, n in mesaj.most_common(15)]), hide_index=True)
    with st.expander("Ham yanıt"):
        st.json(j)


_PZ_MARKALAR = _P("_PZ_MARKALAR", lambda: {})


def pazarama_marka_ara(ayar, ad, en_fazla_sayfa=60):
    """Pazarama marka listesi sayfa sayfa gezilir; ada göre yerelde süzülür. Dönüş: [{ID, Marka}]."""
    q = tr_norm(ad).strip()
    if len(q) < 2:
        raise ValueError("Aramak için en az 2 harf yazın.")
    bulunan, goruldu = [], set()
    from concurrent.futures import ThreadPoolExecutor

    def sayfa(p):
        kod, j, _ = pazarama_get(ayar, "/brand/getBrands", {"Page": p, "Size": 100, "Name": ad})
        veri = _pz_veri(j)
        if isinstance(veri, dict):
            for a in ("items", "brands", "data", "result", "list"):
                if isinstance(veri.get(a), list):
                    veri = veri[a]
                    break
        return kod, (veri if isinstance(veri, list) else [])
    for baslangic in range(1, en_fazla_sayfa + 1, 6):
        with ThreadPoolExecutor(max_workers=6) as ex:
            sonuc = list(ex.map(sayfa, range(baslangic, baslangic + 6)))
        bos = 0
        for kod, liste in sonuc:
            if kod != 200 or not liste:
                bos += 1
            for b in liste:
                if isinstance(b, dict):
                    bid = str(b.get("id") or b.get("brandId") or "")
                    bad = str(b.get("name") or b.get("displayName") or "")
                    if bid and bid not in goruldu and q in tr_norm(bad):
                        goruldu.add(bid)
                        bulunan.append({"ID": bid, "Marka": bad})
        if bulunan or bos:
            break
    return bulunan


def pazarama_marka_bulucu():
    if not pazar_bagli(ayarlar, "pazarama"):
        st.caption("Marka aramak için önce Pazarama API bilgilerini kaydedin.")
        return
    kayitli = str(pa_al(ayarlar, "pazarama").get("brand_id", "") or "").strip()
    st.caption(f"Şu an kayıtlı Marka ID: {kayitli or '(boş)'}")
    ad = st.text_input("Marka adı", key="pzm_ara")
    if gen(st.button, "Marka ara", key="pzm_ara_btn"):
        try:
            with st.spinner("Pazarama markaları aranıyor..."):
                st.session_state["pzm_sonuc"] = pazarama_marka_ara(ayarlar, ad)
        except Exception as e:
            st.session_state["pzm_sonuc"] = None
            st.error(f"Hata: {e}")
    liste = st.session_state.get("pzm_sonuc")
    if liste is None:
        return
    if not liste:
        st.warning("Marka bulunamadı. Ham yanıt için aşağıya bakın; marka Pazarama'da yoksa Pazarama destekten markanızın eklenmesini isteyin.")
        with st.expander("Son marka yanıtı (teşhis)"):
            st.json(SON_YANIT.get("pazarama_get"))
        return
    st.dataframe(pd.DataFrame(liste), hide_index=True)
    sec = st.selectbox("Listeden seç", [f"{m['ID']} — {m['Marka']}" for m in liste], key="pzm_sec")
    if gen(st.button, "Bu markayı Marka ID olarak kaydet", key="pzm_kaydet"):
        marka_id_yaz("pazarama", sec.split(" — ")[0].strip())


GUNCELLEYICI = {
    "trendruum": trendruum_guncelle, "trendyol": trendyol_guncelle, "hb": hb_guncelle,
    "n11": n11_guncelle, "idefix": idefix_guncelle, "ptt": ptt_guncelle, "pazarama": pazarama_guncelle,
}


_YETIM_ONB = _P("_YETIM_ONB", dict)


def _yetim_onbellekli(ayar, pid):
    """Silinmiş ürün taraması iki büyük tabloyu okur; sayfa her tıklamada değil en fazla 3 dakikada bir çalışsın."""
    o = _YETIM_ONB.get(pid)
    if o is not None and time.time() - o[0] < 180:
        return o[1]
    r = pazar_yetim_barkodlar(ayar, pid)
    _YETIM_ONB[pid] = (time.time(), r)
    return r


def pazar_yetim_barkodlar(ayar, pid):
    """Pazar yerine gonderilmis ama artik hicbir tedarikcide olmayan (silinmis) urunlerin barkodlari."""
    with closing(baglan()) as c:
        anahtarlar = [str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM pazar_durum WHERE pazar = ? AND durum = 'ok'", (pid,))]
        mevcut = {str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM urunler")}
    if len(mevcut) < 100:  # veritabani bos/yeni ise (ornegin uygulama yeniden kurulduysa) hicbir urun yetim sayilmaz
        return []
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
    yetim = set()
    for k in anahtarlar:
        ham = k[len(onek):] if (onek and k.startswith(onek)) else k
        if ham and ham not in mevcut:
            yetim.add(ham)
    return sorted(yetim)


def pazar_yetim_sifirla(ayar, pid, ilerleme=None):
    """Tedarikcide kalmayan urunlerin stogunu pazar yerinde 0'lar. Donus: (ok, hata, yetim_sayisi)."""
    if pid not in GUNCELLEYICI or not pazar_bagli(ayar, pid):
        return 0, 0, 0
    yetim = pazar_yetim_barkodlar(ayar, pid)
    if not yetim:
        return 0, 0, 0
    df = pd.DataFrame({"barkod": yetim, "stok": 0, "satis_fiyati": 0.0})
    ok, hata, loglar = GUNCELLEYICI[pid](ayar, df, ilerleme)
    log_yaz(PAZAR_AD.get(pid, pid), "OK" if hata == 0 else "KISMİ", f"Tedarikçide kalmayan {len(yetim)} ürünün stoğu 0'landı: {ok} gönderildi, {hata} hata.")
    if ok > 0 and hata == 0:
        onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
        anahtarlar = list(yetim) + ([onek + b for b in yetim] if onek else [])
        with closing(baglan()) as c:
            for i in range(0, len(anahtarlar), 500):
                parca = anahtarlar[i:i + 500]
                c.execute(f"UPDATE pazar_durum SET durum = 'sifirlandi' WHERE pazar = ? AND durum = 'ok' AND barkod IN ({','.join('?' * len(parca))})", [pid] + parca)
            c.commit()
    return ok, hata, len(yetim)


def snapshot_oku(pid):
    with closing(baglan()) as c:
        return {str(r[0]): (r[1], r[2]) for r in c.execute("SELECT barkod, stok, fiyat FROM pazar_son WHERE pazar = ? AND barkod != '__tam__'", (pid,))}


def son_tam_zamani(pid):
    with closing(baglan()) as c:
        r = c.execute("SELECT zaman FROM pazar_son WHERE pazar = ? AND barkod = '__tam__'", (pid,)).fetchone()
    try:
        return datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S") if r and r[0] else None
    except (TypeError, ValueError):
        return None


def oncelik_sirala(d):
    """Once stoku 0 olanlar (stoksuz satis riski en yuksek), sonra kritik (<=5), sonra digerleri."""
    if d is None or d.empty or "stok" not in d.columns:
        return d
    sk = d["stok"].map(_i)
    o = sk.map(lambda x: 0 if x <= 0 else (1 if x <= 5 else 2))
    return d.assign(_o=o).sort_values("_o", kind="stable").drop(columns=["_o"])


def degisenleri_sec(ayar, pid, df, simdi=None):
    """Otomatik turda yalnizca son basarili gonderimden BERI DEGISEN urunleri secer (pazar yeri hiz limitine takilmamak icin).
    Donus: (df, tam_tur_mu, frenlenen_sayi). Ilk tur ve her 6 saatte bir TAM gonderim yapilir."""
    simdi = simdi or simdi_tr()
    snap = snapshot_oku(pid)
    tam_z = son_tam_zamani(pid)
    _SINIR = 6000  # reboot sonrası ilk yükleme: 60 bin ürünü tek turda değil parça parça gönder (panel donmasın)
    if not snap:
        _t = oncelik_sirala(df)
        return (_t.head(_SINIR), False, 0) if len(_t) > _SINIR else (_t, True, 0)
    if tam_z is not None and (simdi - tam_z) > timedelta(hours=12):
        return oncelik_sirala(df), True, 0
    d = df.copy()
    k = d["barkod"].astype(str)
    yeni_stok = d["stok"].map(_i).clip(lower=0)
    yeni_fiyat = d["satis_fiyati"].map(_f).round(2)
    onceki_stok = k.map(lambda x: snap.get(x, (None, None))[0])
    onceki_fiyat = k.map(lambda x: snap.get(x, (None, None))[1])
    yeni_urun = onceki_stok.isna()
    s_deg = yeni_urun | (onceki_stok.fillna(-1).astype(float) != yeni_stok.astype(float))
    f_deg = yeni_urun | ((onceki_fiyat.fillna(-1).astype(float) - yeni_fiyat).abs() > 0.004)
    secil = s_deg | f_deg
    sifirlanan = (yeni_stok == 0) & (onceki_stok.fillna(0).astype(float) > 0)
    esik = max(300, int(0.30 * len(snap)))
    fren = 0
    if int(sifirlanan.sum()) > esik:
        fren = 0  # ENGELLEME YOK: tedarikçi stoğu biten ürün pazarda satışta kalırsa stoksuz sipariş gelir.
        # Bozuk XML koruması senkron aşamasındadır (senkron_supheli_mi + sifir_teyit); buraya gelen sıfırlamalar onaylıdır.
        mesaj_ = (f"{PAZAR_AD.get(pid, pid)}: {int(sifirlanan.sum())} ürünün stoğu aynı anda 0'a düşüyor ve pazara bildiriliyor. "
                  "Beklenmedik bir düşüşse tedarikçi XML'ini kontrol edin.")
        log_yaz(PAZAR_AD.get(pid, pid), "BILGI", mesaj_)
        bildir(mesaj_, tekil=f"toplu_sifir:{pid}", bekleme_dk=120)
    d["_stok_degisti"] = s_deg
    d["_fiyat_degisti"] = f_deg
    d = d[secil]
    # ilk yukleme tamamlanmadiysa (tam zamani yok) kaldigi yerden devam eder; bitince tam isaretlenir
    if tam_z is None and len(d) > _SINIR:
        return oncelik_sirala(d).head(_SINIR), False, fren
    return oncelik_sirala(d), tam_z is None, fren


def snapshot_guncelle(pid, df_gonder, baslangic, tam_tur, hata):
    """Basarili gonderilen urunlerin son gonderilen stok/fiyatini kaydeder."""
    if df_gonder is None or df_gonder.empty:
        return 0
    with closing(baglan()) as c:
        okset = {str(r[0]) for r in c.execute("SELECT barkod FROM pazar_durum WHERE pazar = ? AND durum = 'ok' AND zaman >= ?", (pid, baslangic))}
        z = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
        eski_fiyat = {str(r[0]): float(r[1]) for r in c.execute("SELECT barkod, fiyat FROM pazar_son WHERE pazar = ?", (pid,))}
        satirlar = [(pid, str(b), _i(sk), (round(_f(fy), 2) if _f(fy) > 0 else eski_fiyat.get(str(b), 0.0)), z)
                    for b, sk, fy in zip(df_gonder["barkod"], df_gonder["stok"], df_gonder["satis_fiyati"]) if str(b) in okset]
        if satirlar:
            c.executemany("INSERT OR REPLACE INTO pazar_son (pazar, barkod, stok, fiyat, zaman) VALUES (?,?,?,?,?)", satirlar)
        if tam_tur and hata == 0 and len(satirlar) >= 0.99 * len(df_gonder):
            c.execute("INSERT OR REPLACE INTO pazar_son (pazar, barkod, stok, fiyat, zaman) VALUES (?,?,?,?,?)", (pid, "__tam__", 0, 0, z))
        c.commit()
    return len(satirlar)


_ARKA = _P("_ARKA_DURUM", dict)


def pazara_gonder(ayar, pid, df, ilerleme=None, tam=True):
    """Arka plan durumunu (kenar çubuğunda görünür) işaretleyip asıl gönderimi çalıştırır."""
    _ad = PAZAR_AD.get(pid, pid)
    _ARKA["g:" + str(pid)] = f"{_ad}'e gönderim ({len(df):,} ürün) · başladı {simdi_tr().strftime('%H:%M')}"
    try:
        return _pazara_gonder_ic(ayar, pid, df, ilerleme, tam)
    finally:
        _ARKA.pop("g:" + str(pid), None)


def _pazara_gonder_ic(ayar, pid, df, ilerleme=None, tam=True):
    """Stok + fiyat gönderir. Dönüş: (başarılı, hatalı, özet_metin)."""
    ad = PAZAR_AD.get(pid, pid)
    try:
        try:
            taze = ayar_oku()
            for _k in ("fiyat_sistemi", "fiyat_sabit", "acil_durdur", "zarar_korumasi", "stok_sifir", "kara_liste", "pazar_ted_sifir", "pazar_ted_haric", "pazar_kat_sifir"):
                if _k in taze:
                    ayar[_k] = taze[_k]
        except Exception:
            pass
        if pid not in GUNCELLEYICI:
            raise RuntimeError(f"{ad} için entegrasyon yok.")
        if not pazar_bagli(ayar, pid):
            raise RuntimeError(f"{ad} API bilgileri eksik.")
        _hrc = [str(x) for x in ((ayar.get("pazar_ted_haric") or {}).get(pid) or [])]
        if _hrc and not df.empty and "tedarikci" in df.columns:  # başka entegratörün yönettiği tedarikçilere dokunma
            df = df[~df["tedarikci"].astype(str).isin(_hrc)].reset_index(drop=True)
            if df.empty:
                return 0, 0, "Gönderilecek ürün kalmadı (tedarikçiler 'dokunma' listesinde)."
        if not df.empty and "barkod" in df.columns and df["barkod"].duplicated().any():  # aynı barkod iki tedarikçide: stoğu yüksek olan tek kayıt gitsin
            _sk = pd.to_numeric(df.get("stok"), errors="coerce").fillna(0) if "stok" in df.columns else 0
            df = df.assign(_sk=_sk).sort_values("_sk", ascending=False, kind="stable").drop_duplicates("barkod", keep="first").drop(columns="_sk").reset_index(drop=True)
        df = fiyat_artis_uygula(ayar, pid, df)
        kara = kara_liste_maskesi(ayar, df) | stok_sifir_maskesi(ayar, df)
        _pts = list((ayar.get("pazar_ted_sifir") or {}).get(pid) or [])
        if _pts and "tedarikci" in df.columns:  # bu pazarda stoğu kapatılmış tedarikçiler (yalnızca bu pazara 0 gider)
            kara = kara | df["tedarikci"].astype(str).isin([str(x) for x in _pts])
        _ks = {str(x) for x in ((ayar.get("pazar_kat_sifir") or {}).get(pid) or [])}
        if _ks and "barkod" in df.columns:  # kategorisi yanlış/geçersiz bulunup temizlenen ürünler: otomatik senkron stoğu geri AÇMASIN
            kara = kara | df["barkod"].astype(str).isin(_ks)
        if kara.any():  # kara listedeki ürünler pazarda satıştan kalksın (stok 0)
            df = df.copy()
            df.loc[kara, "stok"] = 0
        if ayar.get("zarar_korumasi", True) and "alis_fiyati" in df.columns and "stok" in df.columns and not df.empty:
            zarar = (df["alis_fiyati"].map(_f) > 0) & (df["satis_fiyati"].map(_f) <= df["alis_fiyati"].map(_f) * 1.03) & (df["stok"].map(_i) > 0)
            if zarar.any():  # satış fiyatı alış fiyatına (bayi fiyatına) eşit/altında: kargo+komisyon yüzünden zarar. Satıştan kaldır.
                df = df.copy()
                df.loc[zarar, "stok"] = 0
                log_yaz(ad, "UYARI", f"ZARAR KORUMASI: {int(zarar.sum())} ürünün satış fiyatı alış fiyatına yakın/altında olduğu için stoğu 0 gönderildi. "
                                     "Genel & Yedek > Fiyatlandırma'yı açıp kaydedin ve yeniden gönderin.")
        pay, tavan, acil = _i(ayar.get("stok_guvenlik_payi")), _i(ayar.get("pazar_stok_tavani")), bool(ayar.get("acil_durdur"))
        if "stok" in df.columns and (pay > 0 or tavan > 0 or acil):
            df = df.copy()
            sk = df["stok"].map(_i).clip(lower=0)
            if pay > 0:
                sk = (sk - pay).clip(lower=0)
            if tavan > 0:
                sk = sk.clip(upper=tavan)
            if acil:
                sk = sk * 0
            df["stok"] = sk.astype(int)
        baslangic = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
        tam_tur, df_gonder = True, df
        if tam is None:  # otomatik tur: yalnizca degisenler
            df_gonder, tam_tur, _fren = degisenleri_sec(ayar, pid, df)
            if df_gonder.empty:
                return 0, 0, "Değişen ürün yok; gönderim gerekmedi."
        df_gonder = oncelik_sirala(df_gonder)
        ok, hata, loglar = GUNCELLEYICI[pid](ayar, df_gonder, ilerleme)
        try:
            snapshot_guncelle(pid, df_gonder, baslangic, tam_tur, hata)
        except Exception:
            pass
    except Exception as e:
        log_yaz(ad, "HATA", f"Gönderilemedi: {e}")
        raise
    try:  # ürünlerin çoğu pazarda yoksa (HTTP 404) otomatik güncelleme her turda onbinlerce boş istek atıp belleği/CPU'yu tüketir → o pazarın otomatik güncellemesini kapat
        if hata >= 500 and hata > 20 * max(ok, 1) and "404" in " ".join(map(str, loglar[-8:])) and OTO_BAYRAK.get(pid):
            _t = ayar_oku()
            if _t.get(OTO_BAYRAK[pid]):
                _t[OTO_BAYRAK[pid]] = False
                ayar_yaz(_t)
                log_yaz(ad, "BILGI", f"{ad}: ürünlerin çoğu pazarda bulunamadı (404). Otomatik stok/fiyat güncellemesi KAPATILDI; ürünleri gönderince Genel Ayarlar'dan yeniden açın.")
    except Exception:
        pass
    son = loglar[-1] if loglar else ""
    if ok == 0 and hata == 0:
        durum = "UYARI"
    elif hata == 0:
        durum = "OK"
    elif ok > 0:
        durum = "KISMİ"
    else:
        durum = "HATA"
    log_yaz(ad, durum, f"{ok} gönderildi, {hata} hata. {son}")
    return ok, hata, "\n".join(loglar[-8:])


def son_senkron_zamani():
    """Son basarili tedarikci senkronunun zamani (senkron_log'dan)."""
    with closing(baglan()) as c:
        r = c.execute("SELECT MAX(zaman) FROM senkron_log WHERE durum = 'OK' AND mesaj LIKE '% ürün güncellendi'").fetchone()
    try:
        return datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S") if r and r[0] else None
    except (TypeError, ValueError):
        return None


def senkron_gecikme_dk(ayar, simdi=None):
    """(dakika, bayat_mi). Hic senkron yoksa (None, True)."""
    z = son_senkron_zamani()
    if z is None:
        return None, True
    dk = ((simdi or simdi_tr()) - z).total_seconds() / 60
    return dk, dk > max(2 * senkron_dk_degeri(ayar), 30.0)


def acil_durdur_uygula(ayar, aktif):
    """Acil durdur: tum bagli pazar yerlerine stok 0 gonderir. Kapatinca gercek stoklar yeniden gider."""
    ayar["acil_durdur"] = bool(aktif)
    ayar_yaz(ayar)
    df = urunleri_oku()
    sonuc = []
    for _, _, pid in OTO_ANAHTAR:
        if pid in GUNCELLEYICI and pazar_bagli(ayar, pid):
            try:
                ok, hata, _ = pazara_gonder(ayar, pid, df)
                sonuc.append((PAZAR_AD.get(pid, pid), ok, hata))
            except Exception as e:
                sonuc.append((PAZAR_AD.get(pid, pid), 0, str(e)))
    log_yaz("Sistem", "UYARI" if aktif else "OK", "ACİL DURDURMA açıldı: tüm pazar yerlerinde stok 0." if aktif else "Acil durdurma kapatıldı: gerçek stoklar yeniden gönderildi.")
    return sonuc


def son_fren_uyarisi():
    with closing(baglan()) as c:
        r = c.execute("SELECT zaman, mesaj, id, tedarikci FROM senkron_log WHERE durum = 'UYARI' AND mesaj LIKE 'Toplu stok%' ORDER BY id DESC LIMIT 1").fetchone()
        if r:  # aynı tedarikçi sonradan başarıyla senkronlandıysa uyarı artık geçerli değil
            sonra = c.execute("SELECT 1 FROM senkron_log WHERE tedarikci = ? AND durum = 'OK' AND id > ? LIMIT 1", (r[3], r[2])).fetchone()
            if sonra:
                return None
    try:
        if r and (simdi_tr() - datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S")).total_seconds() < 86400:
            return r[1]
    except (TypeError, ValueError):
        pass
    return None


def guvenlik_paneli():
    """Her sayfanin ustunde: acil durdurma ve bayat stok uyarilari."""
    try:
        t_, s_, y_ = stok_saglik()
    except Exception:
        t_, s_, y_ = 0, 0, 0
    if stok_sorunlu_mu(t_, s_, y_):
        st.error(f"🚨 Ürünlerin %{100 - int(100 * s_ / max(t_, 1))}'inin stoğu 0 görünüyor ({s_:,}/{t_:,} stoklu), ama son sağlıklı kayıtta {y_:,} ürün stoklu idi. Pazar yerlerinde satıştan kalkmış olabilirler.")
        if gen(st.button, "↩️ Son sağlıklı stokları geri yükle ve pazar yerlerine gönder", key="stok_geri_yukle", type="primary"):
            with st.spinner("Stoklar geri yükleniyor ve pazar yerlerine gönderiliyor..."):
                n_g, sonuc_g = stok_yedekten_geri_yukle(ayarlar)
            st.session_state["acil_sonuc"] = [f"{n_g:,} ürünün stoğu son sağlıklı kayıttan geri yüklendi."] + [
                f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc_g]
            st.rerun()
    fren = son_fren_uyarisi()
    if fren:
        st.warning("🛑 " + fren)
    sip_u = son_log_uyari("siparişte stok sorunu")
    if sip_u:
        st.error(f"📦 SİPARİŞTE STOK SORUNU ({sip_u[0]}): {sip_u[2]}")
    tuk_u = son_log_uyari("TÜKENEN ürünün stoğu")
    if tuk_u:
        st.warning(f"⚠️ {tuk_u[1]}: {tuk_u[2]}")
    for m in st.session_state.pop("acil_sonuc", []) or []:
        st.info(m)
    if ayarlar.get("acil_durdur"):
        st.error("🚨 ACİL DURDURMA AÇIK: pazar yerlerine tüm ürünlerde stok 0 gönderiliyor, satış alınmaz. Kapatmak için kenar çubuğundaki düğmeyi kullanın.")
    if ayarlar.get("tedarikciler"):
        dk, bayat = senkron_gecikme_dk(ayarlar)
        if not ayarlar.get("oto_senkron", True):
            st.warning("⚠️ Otomatik stok senkronu KAPALI. Stoklar tedarikçiden otomatik gelmiyor, stoksuz satış riski var. Ayarlar > Tedarikçiler'den açın.")
        elif bayat:
            gecen = "hiç yapılmamış" if dk is None else (f"{int(dk)} dakika önce" if dk < 120 else f"{dk / 60:.1f} saat önce")
            st.warning(f"⚠️ Son başarılı stok senkronu {gecen}. Stoklar eski olabilir. Ayarlar > Tedarikçiler'den 'Tümünü Şimdi Senkronla'ya basın.")


def acil_kontrol_kenar():
    st.sidebar.markdown("---")
    with st.sidebar.expander("📜 Senkron geçmişi (kanıt)"):
        st.caption("Her tedarikçi senkronunun özeti: kaç ürün, kaçı stoklu, XML'deki ham stok örnekleri ve sonuç. Stoklar sıfırlanırsa nedenini bu kayıt gösterir.")
        if st.checkbox("Tabloyu göster (açıkken her sayfa geçişi yavaşlar)", key="gecmis_goster"):
            try:
                with closing(baglan()) as c:
                    gecmis = pd.read_sql("SELECT zaman AS Zaman, tedarikci AS Tedarikçi, urun AS Ürün, stoklu AS Stoklu, toplam_stok AS 'Toplam stok', ornek AS 'XML stok örnekleri', sonuc AS Sonuç FROM senkron_ozet ORDER BY id DESC LIMIT 40", c)
                st.dataframe(gecmis, hide_index=True)
            except Exception as e:
                st.caption(f"Kayıt okunamadı: {e}")
    if ayarlar.get("acil_durdur"):
        st.sidebar.error("🚨 ACİL DURDURMA AÇIK")
        if gen(st.sidebar.button, "✅ Satışa geri aç", key="acil_kapat"):
            with st.spinner("Gerçek stoklar pazar yerlerine gönderiliyor..."):
                sonuc = acil_durdur_uygula(ayarlar, False)
            st.session_state["acil_sonuc"] = ["Acil durdurma kapatıldı."] + [f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc]
            st.rerun()
    else:
        with st.sidebar.expander("🚨 Acil durdur"):
            st.caption("Tüm pazar yerlerinde tüm ürünlerin stoğunu 0 yapar (satış alınmaz). Stok güvenilmezken kullanın.")
            onay = st.checkbox("Onaylıyorum", key="acil_onay")
            if gen(st.button, "Tüm pazarlarda stoğu 0'la", key="acil_ac", disabled=not onay):
                with st.spinner("Stoklar sıfırlanıyor..."):
                    sonuc = acil_durdur_uygula(ayarlar, True)
                st.session_state["acil_sonuc"] = ["Acil durdurma AÇILDI."] + [f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc]
                st.rerun()


def _bellek_birak():
    """Büyük XML/ürün tabloları serbest bırakıldıktan sonra belleği işletim sistemine geri verir (Streamlit Cloud bellek sınırı için)."""
    try:
        import gc
        gc.collect()
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def tumunu_senkronla(oto=True, zorla=False, sadece=None):
    if not SENKRON_KILIDI.acquire(blocking=False):
        return [("Sistem", False, "Başka bir senkronizasyon zaten çalışıyor.")]
    try:
        ayar = ayar_oku()
        sonuclar = []
        for ad, bilgi in ayar["tedarikciler"].items():
            if sadece and ad != sadece:
                continue
            _ARKA["senkron"] = f"Tedarikçi senkronu: {ad} · {simdi_tr().strftime('%H:%M')}"
            try:
                n = tedarikci_senkron(ad, bilgi, _i(ayar.get("kritik_esik")), stok_ust_degeri(ayar), zorla=zorla)
                log_yaz(ad, "OK", f"{n} ürün güncellendi")
                sonuclar.append((ad, True, f"{n} ürün"))
            except Exception as e:
                log_yaz(ad, "HATA", e)
                sonuclar.append((ad, False, str(e)))
            _bellek_birak()
        _ARKA.pop("senkron", None)
        kurtarildi = False
        if oto and not ayar.get("oto_stok_kurtarma", False):  # varsayılan KAPALI: tedarikçide gerçekten biten stoklar eski haline döndürülmesin
            try:
                toplam_, stoklu_, yedek_ = stok_saglik()
                if stok_sorunlu_mu(toplam_, stoklu_, yedek_):
                    log_yaz("Sistem", "UYARI", "Ürünlerin çoğu 0 stoklu görünüyor ama son sağlıklı kayıtta çok ürün stoklu idi. Otomatik geri yükleme KAPALI; doğruysa Ana Sayfa'daki 'Son sağlıklı stokları geri yükle' düğmesini kullanın.")
                    bildir("Ürünlerin çoğu 0 stoklu görünüyor. Otomatik geri yükleme kapalı; panelden kontrol edin.", tekil="stok_sifir_uyari", bekleme_dk=180)
            except Exception:
                pass
        if oto and ayar.get("oto_stok_kurtarma", False):
            try:
                toplam_, stoklu_, yedek_ = stok_saglik()
                if stok_sorunlu_mu(toplam_, stoklu_, yedek_):
                    n_k, _ = stok_yedekten_geri_yukle(ayar, pazarlara_gonder=False)
                    kurtarildi = n_k > 0
                    log_yaz("Sistem", "UYARI", f"Toplu stok değişimi: ürünlerin %{100 - int(100 * stoklu_ / max(toplam_, 1))}'i 0 görünüyordu; son sağlıklı yedekten {n_k} ürünün stoğu OTOMATİK geri yüklendi.")
            except Exception as e:
                log_yaz("Sistem", "HATA", f"Otomatik stok kurtarma başarısız: {e}")
        if oto and (any(x[1] for x in sonuclar) or kurtarildi):
            for _, anahtar_, pid_ in OTO_ANAHTAR:
                ayar = ayar_oku()  # senkron dakikalar sürer: kullanıcının bu arada kaydettiği fiyat sistemi/ayarlar ezilmesin
                if ayar.get(anahtar_) and pazar_bagli(ayar, pid_):
                    try:
                        pazara_gonder(ayar, pid_, urunleri_oku(), tam=None)
                    except Exception:
                        pass  # pazara_gonder zaten günlüğe yazdı
                    _bellek_birak()
                    time.sleep(20)  # pazarlar art arda değil, aralıklı gitsin: panel arayüzü ve bellek nefes alsın
        return sonuclar
    finally:
        _ARKA.pop("senkron", None)
        _bellek_birak()
        SENKRON_KILIDI.release()


def senkron_dk_degeri(ayar):
    return max(5.0, _f(ayar.get("senkron_dk"), 10.0) or 10.0)


def arka_plan_dongusu():
    time.sleep(300)  # açılışta ilk 5 dk sayfalar rahat açılsın; senkron hemen başlayıp belleği/işlemciyi doldurmasın
    while True:
        dk = 10.0
        try:
            ayar = ayar_oku()
            bulut_yedek_gonder(zorla=True)
            dk = senkron_dk_degeri(ayar)
            if ayar.get("oto_senkron", True) and not arka_fren_acik():
                tumunu_senkronla()
            try:
                siparis_stok_kontrol(ayar_oku())
            except Exception as e:
                log_yaz("Sistem", "HATA", f"Sipariş stok kontrolü: {e}")
        except Exception:
            pass
        try:
            with closing(baglan()) as _c:
                _c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # WAL şişmesin
        except Exception:
            pass
        time.sleep(dk * 60)


@st.cache_resource
def arka_plan_baslat():
    t = threading.Thread(target=arka_plan_dongusu, daemon=True, name=ARKA_AD)
    t.start()
    return t


def baglanti_testi(ayar, pid):
    try:
        if not pazar_bagli(ayar, pid):
            return False, "Eksik bilgi: tüm kimlik alanlarını doldurup kaydedin."
        if pid == "trendruum":
            trendruum_token(kimlik(ayar, "trendruum_key"), kimlik(ayar, "trendruum_secret"))
            return True, "✅ Trendruum girişi başarılı."
        if pid == "hb":
            return hb_dene(ayar)
        if pid == "ptt":
            return ptt_test(kimlik(ayar, "ptt_key"), kimlik(ayar, "ptt_token"))
        if pid == "trendyol":
            s_, k_, x_ = (kimlik(ayar, a) for a in ("trendyol_seller_id", "trendyol_key", "trendyol_secret"))
            r = http("GET", f"{TY_BASE}/order/sellers/{s_}/orders", params={"size": 1}, headers=trendyol_header(s_, k_, x_), timeout=30)
        elif pid == "n11":
            r = http("GET", f"{N11_BASE}/rest/delivery/v1/shipmentPackages",
                     params={"status": "Created", "page": 0, "size": 1},
                     headers=n11_header(kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret")), timeout=30)
        elif pid == "idefix":
            r = http("GET", f"{ID_BASE}/pim/product-category", headers=idefix_header(ayar), timeout=60)
        elif pid == "pazarama":
            pazarama_token(ayar, zorla=True)
            return True, "✅ Pazarama girişi (token alma) başarılı."
        else:
            return False, "Desteklenmiyor."
        if r.status_code == 200:
            return True, "✅ Bağlantı başarılı (HTTP 200)"
        return False, f"❌ Bağlantı başarısız ({yanit_ozet(r)})"
    except Exception as e:
        return False, f"Bağlantı kurulamadı: {e}"


# --------------------------------------------------------------------------
# Sipariş normalleştirme
# --------------------------------------------------------------------------
TR_TZ = timezone(timedelta(hours=3))  # Turkiye: UTC+3, yaz/kis saati yok


def simdi_tr():
    """Turkiye saati (sunucu UTC olsa da)."""
    return datetime.now(TR_TZ).replace(tzinfo=None)


def tr_tarih(v):
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            n = float(v)
            n = n / 1000 if n > 1e11 else n
            return datetime.fromtimestamp(n, TR_TZ).strftime("%d.%m.%Y %H:%M")
        if v:
            t = str(v).strip()
            if "T" in t and (t.endswith("Z") or "+" in t[10:]):  # UTC/ofsetli ISO tarihi Turkiye saatine cevrilir
                try:
                    return datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(TR_TZ).strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    pass
            return t[:16].replace("T", " ")
    except Exception:
        pass
    return ""


def metin(v):
    if isinstance(v, dict):
        return ", ".join(str(x) for x in v.values() if x not in (None, ""))
    return "" if v is None else str(v)


DURUM_ETIKET = {
    "yeni": "🆕 Yeni", "hazir": "🚚 Gönderime Hazır", "kargoda": "🚛 Kargoda",
    "teslim": "✅ Teslim Edildi", "iptal": "❌ İptal",
}


def durum_kodu(pid, d):
    d = str(d or "").lower()
    if pid in ("trendyol", "n11"):
        harita = {"created": "yeni", "picking": "hazir", "invoiced": "hazir", "shipped": "kargoda",
                  "delivered": "teslim", "cancelled": "iptal"}
    else:
        harita = {"new": "yeni", "pending": "yeni", "in_progress": "hazir", "shipped": "kargoda",
                  "delivered": "teslim", "cancelled": "iptal"}
    return harita.get(d, "yeni")


def siparis_normalle_ty(p):
    adr = p.get("shipmentAddress") or {}
    return {
        "pid": "trendyol", "id": str(p.get("id", "")), "no": str(p.get("orderNumber", "")),
        "tarih": tr_tarih(p.get("orderDate")),
        "durum": durum_kodu("trendyol", p.get("status") or p.get("shipmentPackageStatus")),
        "alici": adr.get("fullName") or f"{adr.get('firstName', '')} {adr.get('lastName', '')}".strip(),
        "adres": adr.get("fullAddress") or metin(adr.get("address1")),
        "urunler": [{"ad": l.get("productName", ""), "sku": l.get("merchantSku") or l.get("barcode", ""), "adet": l.get("quantity", 1)}
                    for l in (p.get("lines") or [])],
        "tutar": p.get("totalPrice"), "kargo": p.get("cargoProviderName", ""),
        "barkod": str(p.get("cargoTrackingNumber", "") or ""),
    }


def siparis_normalle_n11(p):
    adr = p.get("shippingAddress") or {}
    if not isinstance(adr, dict):
        adr = {}
    gecmis = [g for g in (p.get("packageHistories") or []) if isinstance(g, dict)]
    ilk = (gecmis[0].get("createdDate") if gecmis else None) or p.get("lastModifiedDate") or p.get("orderDate") or p.get("createdDate")
    return {
        "pid": "n11", "id": str(p.get("id", "")), "no": str(p.get("orderNumber", "")),
        "tarih": tr_tarih(ilk), "durum": durum_kodu("n11", p.get("shipmentPackageStatus")),
        "alici": adr.get("fullName") or p.get("customerfullName") or "",
        "adres": ", ".join(x for x in (adr.get("address"), adr.get("district"), adr.get("city")) if x),
        "urunler": [{"ad": l.get("productName", ""), "sku": l.get("stockCode") or l.get("barcode") or "", "adet": l.get("quantity", 1),
                     "fiyat": l.get("price") or l.get("dueAmount")}
                    for l in (p.get("lines") or [])],
        "tutar": n11_paket_tutari(p), "kargo": p.get("cargoProviderName", "") or "",
        "barkod": str(p.get("cargoTrackingNumber", "") or ""), "ham": p,
    }


def n11_paket_tutari(p):
    """Paketin tutarı = paketteki satırların (birim fiyat × adet) toplamı. N11'in 'totalAmount' alanı siparişin TÜMÜNÜ (başka paketler dahil) gösterebilir;
    kartta satır fiyatıyla çelişmesin diye satırlardan hesaplanır. Satır fiyatı yoksa totalAmount kullanılır."""
    toplam, tam = 0.0, True
    for l in (p.get("lines") or []):
        if not isinstance(l, dict):
            continue
        fiy = l.get("price") if l.get("price") not in (None, "") else l.get("dueAmount")
        if fiy in (None, ""):
            tam = False
            break
        toplam += _f(fiy) * max(_f(l.get("quantity")) or 1, 1)
    return round(toplam, 2) if tam and toplam > 0 else p.get("totalAmount")


HB_DURUM = {"open": "yeni", "unpacked": "yeni", "packaged": "hazir", "intransit": "kargoda", "in_transit": "kargoda",
            "delivered": "teslim", "cancelled": "iptal", "canceled": "iptal", "claimed": "iptal"}


def para_metni(x):
    """Tutari okunur yazar: {'currency','amount'} sozlugu, sayi ya da metin -> '1.222,01 ₺'."""
    birim = None
    if isinstance(x, dict):
        birim = x.get("currency")
        x = x.get("amount", x.get("value"))
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x) if x not in (None, "") else "-"
    t = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    sembol = {"TRY": "₺", "TL": "₺", None: "₺"}.get(birim, str(birim))
    return f"{t} {sembol}"


def hb_adres_metni(a):
    """(adres, telefon) -> HB adres nesnesini duzgun yaziya cevirir."""
    if isinstance(a, dict):
        satir = [a.get("address") or a.get("addressDetail") or a.get("fullAddress"), a.get("town") or a.get("district"), a.get("city")]
        return ", ".join(str(x) for x in satir if x), str(a.get("phoneNumber") or a.get("phone") or "")
    return (str(a) if a else ""), ""


def hb_kargo_adi(x):
    if isinstance(x, dict):
        return str(x.get("name") or x.get("shortName") or "")
    return str(x or "")


def siparis_normalle_hb_coklu(p):
    """HB paketini siparis(+musteri) bazinda ayirir: musteri adi, siparis no ve adres KALEMLERIN icindedir."""
    kalemler = [x for x in (p.get("items") or []) if isinstance(x, dict)]
    paket_no = str(p.get("packageNumber") or p.get("packageId") or p.get("id") or "")
    gruplar = {}
    for it in (kalemler or [{}]):
        no = str(it.get("orderNumber") or p.get("orderNumber") or "")
        musteri = str(it.get("customerName") or p.get("customerName") or p.get("recipientName") or "")
        gruplar.setdefault((no, musteri), []).append(it)
    cikti = []
    for (no, musteri), grup in gruplar.items():
        ilk = grup[0]
        adr_ham = ilk.get("shippingAddress") or ilk.get("deliveryAddress") or p.get("shippingAddress") or p.get("deliveryAddress")
        adres, tel = hb_adres_metni(adr_ham)
        alici = musteri or (adr_ham.get("name") if isinstance(adr_ham, dict) else "") or "Hepsiburada Müşterisi"
        toplam = 0.0
        for it in grup:
            tp = it.get("totalPrice")
            toplam += _f(tp.get("amount") if isinstance(tp, dict) else tp)
        if not toplam:
            tp = p.get("totalPrice")
            toplam = _f(tp.get("amount") if isinstance(tp, dict) else tp)
        durum = str(p.get("status") or ilk.get("status") or "").lower().replace(" ", "")
        uyari = "Bu paket birden fazla siparişi/müşteriyi içeriyor; ürünler aşağıda siparişe göre ayrıldı, kargo etiketini kontrol edin." if len(gruplar) > 1 else ""
        cikti.append({
            "pid": "hb", "id": paket_no, "no": no, "paket_no": paket_no,
            "tarih": tr_tarih(ilk.get("orderDate") or p.get("orderDate")), "durum": HB_DURUM.get(durum, "yeni"),
            "alici": alici, "telefon": tel, "adres": adres,
            "urunler": [{"ad": it.get("productName") or "Ürün", "sku": it.get("merchantSku") or "", "adet": it.get("quantity", 1),
                         "fiyat": it.get("price")} for it in grup],
            "tutar": toplam, "kargo": hb_kargo_adi(p.get("cargoCompany") or ilk.get("cargoCompanyModel") or ilk.get("cargoCompany")),
            "barkod": str(p.get("barcode") or p.get("cargoBarcode") or p.get("trackingNumber") or ""),
            "teslim_son": tr_tarih(ilk.get("dueDate")), "uyari": uyari,
            "ham": p,
        })
    return cikti


def siparis_normalle_hb(p):
    return siparis_normalle_hb_coklu(p)[0]


def siparis_normalle_tr(p):
    satirlar = p.get("items") or p.get("products") or []
    return {
        "pid": "trendruum", "id": str(p.get("id") or p.get("order_id") or ""),
        "no": str(p.get("order_number") or p.get("orderNo") or ""),
        "tarih": tr_tarih(p.get("created_at") or p.get("orderDate")),
        "durum": durum_kodu("trendruum", p.get("status")),
        "alici": p.get("customer_name") or p.get("recipient_name") or "Trendruum Müşterisi",
        "adres": metin(p.get("shipping_address") or p.get("address")),
        "urunler": [{"ad": l.get("name") or l.get("title") or "Ürün", "sku": l.get("barcode") or l.get("stock_code") or "",
                     "adet": l.get("quantity") or l.get("amount") or 1} for l in satirlar],
        "tutar": p.get("total_price") or p.get("grand_total") or 0,
        "kargo": p.get("cargo_company") or "", "barkod": str(p.get("cargo_barcode") or p.get("tracking_number") or ""),
    }


def siparis_stok_kontrol(ayar):
    """Yeni (açık) siparişlerde ürünün sistemdeki stoğu yetersizse uyarı üretir (günlük + Telegram).
    İlk çalıştırmada mevcut açık siparişler yalnızca 'görüldü' işaretlenir (uyarı yağmuru olmasın). Dönüş: uyarı listesi."""
    u = urunleri_oku()
    if u.empty:
        return []
    ham = u.groupby("barkod")["stok"].max().to_dict()
    uretilen = {}
    for b, v in ham.items():
        pb = sabit_barkod(b, True)
        if pb and pb != b:
            uretilen[pb] = v
    uyarilar = []
    for pid in ("trendyol", "n11", "hb", "trendruum"):
        if not pazar_bagli(ayar, pid):
            continue
        try:
            siparisler = siparis_cek(ayar, pid)
        except Exception as e:
            log_yaz(PAZAR_AD[pid], "HATA", f"Sipariş stok kontrolü: sipariş çekilemedi: {e}")
            continue
        with closing(baglan()) as c:
            ilk = c.execute("SELECT COUNT(*) FROM siparis_goruldu WHERE pazar = ?", (pid,)).fetchone()[0] == 0
            gorulen = {r[0] for r in c.execute("SELECT siparis FROM siparis_goruldu WHERE pazar = ?", (pid,))}
        yeni = []
        for o in siparisler:
            if o.get("durum") not in ("yeni", "hazir"):
                continue
            anahtar = f"{o.get('id') or ''}|{o.get('no') or ''}"
            if anahtar not in gorulen:
                yeni.append((anahtar, o))
        z = simdi_tr().strftime("%Y-%m-%d %H:%M:%S")
        if yeni:
            with closing(baglan()) as c:
                c.executemany("INSERT OR IGNORE INTO siparis_goruldu (pazar, siparis, zaman) VALUES (?,?,?)", [(pid, a, z) for a, _ in yeni])
                c.commit()
        if ilk:
            continue
        onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
        for _, o in yeni:
            for ur in o.get("urunler", []):
                sku = str(ur.get("sku") or "")
                ham_sku = sku[len(onek):] if (onek and sku.startswith(onek)) else sku
                adet = max(_i(ur.get("adet"), 1), 1)
                stok = ham.get(ham_sku, ham.get(sku, uretilen.get(sku)))
                if stok is None:
                    sorun_ = "sistemde bulunamadı"
                elif stok < adet:
                    sorun_ = f"sistem stoğu {int(stok)}, sipariş adedi {adet}"
                else:
                    continue
                uyarilar.append(f"{PAZAR_AD[pid]} sipariş {o.get('no') or o.get('id')}: {str(ur.get('ad'))[:60]} ({sku}) — {sorun_}")
    if uyarilar:
        log_yaz("Sistem", "UYARI", f"{len(uyarilar)} siparişte stok sorunu: " + " || ".join(uyarilar)[:400])
        bildir("Yeni siparişte STOK SORUNU! Tedarikçiyi kontrol edin ya da siparişi iptal edin:\n" + "\n".join(uyarilar[:8]),
               tekil="siparis_stok:" + hashlib.md5("".join(uyarilar).encode()).hexdigest()[:10], bekleme_dk=1440)
    return uyarilar


# --------------------------------------------------------------------------
# PTT AVM / İdefix / Pazarama sipariş çekme (EN İYİ ÇABA: yanıt alan adları esnek okunur, ham yanıt SIPARIS_TANI'ya yazılır)
# --------------------------------------------------------------------------
def _sip_liste_bul(j, derinlik=0):
    """Yanıtın içindeki sipariş listesini bulur (data/content/items/orders/result/list... iç içe olabilir)."""
    if isinstance(j, list):
        return [x for x in j if isinstance(x, dict)]
    if not isinstance(j, dict) or derinlik > 3:
        return []
    for k in ("orders", "data", "content", "items", "result", "results", "list", "records", "shipments", "packages", "orderList"):
        v = j.get(k)
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    for k in ("data", "result", "content", "payload"):
        if isinstance(j.get(k), dict):
            r = _sip_liste_bul(j[k], derinlik + 1)
            if r:
                return r
    return []


def _ilk(p, *anahtarlar, varsayilan=""):
    for k in anahtarlar:
        if isinstance(p, dict) and p.get(k) not in (None, "", [], {}):
            return p[k]
    return varsayilan


def siparis_durum_genel(d):
    t = tr_norm(str(d if d is not None else ""))
    if any(x in t for x in ("iptal", "cancel", "iade", "return", "refund", "unsupplied")):
        return "iptal"
    if any(x in t for x in ("teslim edildi", "delivered", "completed", "tamamlandi")):
        return "teslim"
    if any(x in t for x in ("shipped", "kargoda", "intransit", "in transit", "gonderildi", "yolda", "kargolandi")):
        return "kargoda"
    if any(x in t for x in ("picking", "packaged", "hazir", "ready", "invoiced", "hazirlan", "paketlendi", "approved", "onaylandi")):
        return "hazir"
    return "yeni"


def _sayi_alani_bul(d, ipuclari=("price", "fiyat", "amount", "tutar", "total")):
    """Alan adı bilinmeyen kayıtlarda fiyat benzeri ilk pozitif sayı."""
    if not isinstance(d, dict):
        return None
    for k, v in d.items():
        kl = str(k).lower()
        if any(i in kl for i in ipuclari) and not isinstance(v, (dict, list)):
            try:
                if float(str(v).replace(",", ".")) > 0:
                    return v
            except (TypeError, ValueError):
                pass
    for v in d.values():
        if isinstance(v, dict):
            r = _sayi_alani_bul(v, ipuclari)
            if r is not None:
                return r
    return None


def _metin_alani_bul(d, ipuclari):
    if not isinstance(d, dict):
        return ""
    for k, v in d.items():
        if any(i in str(k).lower() for i in ipuclari) and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
            return str(v)
    return ""


def siparis_normalle_genel(pid, p):
    adr = _ilk(p, "shippingAddress", "shipmentAddress", "deliveryAddress", "address", "customerAddress", varsayilan={})
    musteri = _ilk(p, "customer", "buyer", "customerInfo", varsayilan={})
    if not isinstance(adr, dict):
        adr = {"address": adr}
    if not isinstance(musteri, dict):
        musteri = {"fullName": musteri}
    kalemler = _ilk(p, "items", "lines", "orderItems", "orderLines", "products", "orderItemList", "details", "siparisUrunler", varsayilan=[])
    kalemler = [k for k in kalemler if isinstance(k, dict)] if isinstance(kalemler, list) else []
    alici = (_ilk(adr, "fullName", "name", "receiverName", "recipientName") or _ilk(musteri, "fullName", "name")
             or _ilk(p, "customerName", "buyerName", "receiverName", "customerFullName", "fullName")
             or (f"{_ilk(p, 'musteriAdi')} {_ilk(p, 'musteriSoyadi', 'musteriSovadi')}".strip())
             or (f"{_ilk(adr, 'firstName')} {_ilk(adr, 'lastName')}".strip()) or "Müşteri")
    adres = ", ".join(str(x) for x in (_ilk(adr, "fullAddress", "address", "addressDetail", "addressLine"), _ilk(adr, "district", "town", "ilce"),
                                       _ilk(adr, "city", "il")) if x) or ", ".join(str(x) for x in (_ilk(p, "siparisAdresi"), _ilk(p, "siparisIlce"), _ilk(p, "siparisIli")) if x)
    urunler = [{"ad": str(_ilk(k, "productName", "name", "title", "itemName", "urunAdi", "urun_adi") or _metin_alani_bul(k, ("name", "title", "adi"))),
                "sku": str(_ilk(k, "merchantSku", "vendorStockCode", "stockCode", "sku", "barcode", "productCode", "stokKodu", "urunKodu") or _metin_alani_bul(k, ("barcode", "sku", "code", "stok"))),
                "adet": _ilk(k, "quantity", "qty", "adet", "orderItemQuantity", varsayilan=1),
                "fiyat": _ilk(k, "salePrice", "price", "unitPrice", "totalPrice", "dueAmount", "listPrice", varsayilan=None) or _sayi_alani_bul(k)} for k in kalemler]
    return {
        "pid": pid, "id": str(_ilk(p, "id", "orderId", "orderID", "shipmentId", "packageId", "orderNumber", "orderNo")),
        "no": str(_ilk(p, "orderNumber", "orderNo", "siparisNo", "orderId", "number", "id")),
        "tarih": tr_tarih(_ilk(p, "orderDate", "createdDate", "createdAt", "created_at", "creationDate", "date", "siparisTarihi", "islemTarihi", varsayilan=None)),
        "durum": siparis_durum_genel(_ilk(p, "status", "orderStatus", "shipmentPackageStatus", "state", "statusName", "durum")),
        "alici": str(alici), "adres": adres, "urunler": urunler,
        "tutar": (_ilk(p, "totalPrice", "totalAmount", "grandTotal", "total", "orderAmount", "orderTotal", "dueAmount", "amount", varsayilan=None)
                  or _sayi_alani_bul({k: v for k, v in p.items() if not isinstance(v, list)})
                  or (sum(_f(u["fiyat"]) * max(_f(u["adet"]) or 1, 1) for u in urunler if u.get("fiyat")) or None)),
        "ham": p,
        "kargo": str(_ilk(p, "cargoProviderName", "cargoCompany", "cargoName", "shippingCompany", "carrier", "cargo", "kargoFirmasi")),
        "barkod": str(_ilk(p, "cargoTrackingNumber", "trackingNumber", "cargoBarcode", "trackingNo", "cargoTrackingNo")),
    }


def _sip_istek(ad, yontem, url, **kw):
    """Tek adres denemesi: (liste ya da None, kayıt). Ham sonucu SIPARIS_TANI['<ad>'] altına ekler."""
    try:
        r = http(yontem, url, tries=1, timeout=15, **kw)
        try:
            j = r.json()
        except Exception:
            j = None
        liste = _sip_liste_bul(j) if r.status_code == 200 else []
        SIPARIS_TANI.setdefault(ad, []).append({"istek": f"{yontem} {url}"[:160], "kod": r.status_code, "adet": len(liste), "yanit": (r.text or "")[:500]})
        return (liste if r.status_code == 200 else None), r.status_code
    except Exception as e:
        SIPARIS_TANI.setdefault(ad, []).append({"istek": f"{yontem} {url}"[:160], "hata": str(e)[:200]})
        return None, 0


def _tr_zaman(sn_once=0, gun=0):
    return (simdi_tr() - timedelta(days=gun, seconds=sn_once))


def pazarama_siparisler(ayar, saat=96):
    """Pazarama: POST /order/getOrdersForApi (PTT/İdefix gibi dokümana erişemedim; birkaç gövde biçimi denenir). 28 günlük pencere sınırı."""
    SIPARIS_TANI.pop("pazarama", None)
    bit = _tr_zaman() + timedelta(minutes=1)
    bas = max(_tr_zaman(gun=27), _tr_zaman(sn_once=int(saat) * 3600))
    f = "%Y-%m-%dT%H:%M"
    h = {"Authorization": f"Bearer {pazarama_token(ayar)}", "Content-Type": "application/json"}
    govdeler = [{"pageSize": 100, "pageNumber": 1, "startDate": bas.strftime(f), "endDate": bit.strftime(f)},
                {"PageSize": 100, "PageNumber": 1, "StartDate": bas.strftime(f), "EndDate": bit.strftime(f)}]
    for g in govdeler:
        liste, kod = _sip_istek("pazarama", "POST", f"{PZ_BASE}/order/getOrdersForApi", json=g, headers=h)
        if liste is not None:
            return [siparis_normalle_genel("pazarama", x) for x in liste]
    liste, kod = _sip_istek("pazarama", "GET", f"{PZ_BASE}/order/getOrdersForApi", headers=h,
                            params={"PageSize": 100, "PageNumber": 1, "StartDate": bas.strftime(f), "EndDate": bit.strftime(f)})
    if liste is not None:
        return [siparis_normalle_genel("pazarama", x) for x in liste]
    raise RuntimeError("Pazarama siparişleri alınamadı (ayrıntı için Pazarama > Siparişler sayfasındaki 'Çekme ayrıntısı'na bakın).")


def idefix_siparisler(ayar, saat=96):
    """İdefix: GET /oms/{satıcı}/list-v2 (alan adları doğrulanamadı; esnek okunur)."""
    SIPARIS_TANI.pop("idefix", None)
    v = kimlik(ayar, "idefix_satici_id")
    h = idefix_header(ayar)
    bas = _tr_zaman(sn_once=int(saat) * 3600)
    bit = _tr_zaman()
    deneme = [{"page": 1, "limit": 100},
              {"page": 1, "limit": 100, "startDate": bas.strftime("%Y-%m-%d"), "endDate": bit.strftime("%Y-%m-%d")},
              {"pageNumber": 1, "pageSize": 100}]
    for prm in deneme:
        liste, kod = _sip_istek("idefix", "GET", f"{ID_BASE}/oms/{v}/list-v2", headers=h, params=prm)
        if liste is not None:
            return [siparis_normalle_genel("idefix", x) for x in liste]
    raise RuntimeError("İdefix siparişleri alınamadı (ayrıntı için İdefix > Siparişler sayfasındaki 'Çekme ayrıntısı'na bakın).")


def siparis_normalle_ptt(p, aktif=False):
    """PTT 'Sipariş Kontrol V2' kaydı: sipariş bilgileri üstte, ürün satırları siparisUrunler içinde."""
    kal = [k for k in (p.get("siparisUrunler") or []) if isinstance(k, dict)]
    adr = ", ".join(str(x) for x in (p.get("siparisAdresi"), p.get("siparisIlce"), p.get("siparisIli")) if x)
    durumlar = [str(k.get("siparisDurumu") or "") for k in kal if k.get("siparisDurumu")]
    durum = "yeni" if aktif else siparis_durum_genel(" ".join(durumlar))
    urunler = []
    for k in kal:
        u = k.get("urun") if isinstance(k.get("urun"), dict) else {}
        urunler.append({"ad": str(u.get("urunAdi") or u.get("adi") or p.get("urunAdi") or ""),
                        "sku": str(k.get("variantBarkod") or k.get("urunBarkod") or u.get("barkod") or p.get("urunKodu") or ""),
                        "adet": k.get("toplamIslemAdedi") or 1, "fiyat": k.get("kdvDahilToplamTutar")})
    if not urunler:
        urunler = [{"ad": str(p.get("urunAdi") or ""), "sku": str(p.get("urunKodu") or ""), "adet": 1, "fiyat": None}]
    toplam = sum(_f(k.get("kdvDahilToplamTutar")) for k in kal) + _f(p.get("kargoTutari"))
    no = str(p.get("siparisNo") or "")
    return {
        "pid": "ptt", "id": no or str(p.get("musteriId") or ""), "no": no,
        "tarih": tr_tarih(p.get("islemTarihi")), "durum": durum,
        "alici": f"{p.get('musteriAdi') or ''} {p.get('musteriSoyadi') or p.get('musteriSovadi') or ''}".strip() or "PTT AVM Müşterisi",
        "adres": adr, "urunler": urunler, "tutar": toplam or None,
        "kargo": "PTT Kargo", "barkod": str(p.get("kargoBarkod") or ""), "ham": p,
    }


def ptt_siparisler(ayar, saat=96):
    """PTT AVM 'Sipariş Kontrol V2': GET /orders/search?startDate=&endDate=&isActiveOrders= (en fazla 40 gün).
    isActiveOrders=true: ödemesi yapılmış, kargo bekleyen siparişler; false: tüm siparişler (gönderilmiş, teslim, iptal, iade dahil)."""
    SIPARIS_TANI.pop("ptt", None)
    gun = min(40, max(1, int(saat) // 24 + 1))
    bas = _tr_zaman(gun=gun)
    bit = _tr_zaman()
    f = "%Y-%m-%dT%H:%M:%S"
    sonuc, gorulen, hata = [], set(), []
    for aktif in (True, False):
        liste, kod = _sip_istek("ptt", "GET", f"{PTT_BASE}/orders/search", headers=ptt_header(ayar),
                                params={"startDate": bas.strftime(f), "endDate": bit.strftime(f), "isActiveOrders": str(aktif).lower()})
        if liste is None:
            hata.append(f"{'aktif' if aktif else 'tümü'}: HTTP {kod}")
            continue
        for x in liste:
            o = siparis_normalle_ptt(x, aktif)
            if o["id"] in gorulen:
                continue
            gorulen.add(o["id"])
            sonuc.append(o)
    if hata and not sonuc and len(hata) == 2:
        raise RuntimeError("PTT AVM siparişleri alınamadı: " + "; ".join(hata) + " (ayrıntı: PTT AVM > Siparişler > 'Çekme ayrıntısı')")
    return sonuc


def siparis_cek(ayar, pid, saat=None):
    if pid == "trendyol":
        s_, k_, x_ = (kimlik(ayar, a) for a in ("trendyol_seller_id", "trendyol_key", "trendyol_secret"))
        gorulen, sonuc, hatalar = set(), [], []
        for durum in ("Created", "Picking", "Invoiced", "Shipped"):
            try:
                paketler_ = trendyol_siparisler(s_, k_, x_, durum, 100)
            except Exception as e:  # tek durum sorgusu patlasa bile diğerleri gelsin
                hatalar.append(f"{durum}: {e}")
                continue
            for p_ in paketler_:
                if p_.get("id") not in gorulen:
                    gorulen.add(p_.get("id"))
                    sonuc.append(siparis_normalle_ty(p_))
        if hatalar:
            log_yaz("Trendyol", "HATA", "Sipariş çekme (kısmi): " + " | ".join(hatalar)[:400])
            if not sonuc and len(hatalar) == 4:
                raise RuntimeError("Trendyol siparişleri alınamadı: " + hatalar[0])
        return sonuc
    if pid == "n11":
        k_, x_ = kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret")
        gorulen, sonuc, hatalar = set(), [], []
        for durum in ("Created", "Picking", "Shipped"):
            try:
                paketler_ = n11_siparisler(k_, x_, durum)
            except Exception as e:  # tek durum sorgusu patlasa bile diğerleri gelsin
                hatalar.append(f"{durum}: {e}")
                continue
            for p_ in paketler_:
                if p_.get("id") not in gorulen:
                    gorulen.add(p_.get("id"))
                    sonuc.append(siparis_normalle_n11(p_))
        if hatalar:
            log_yaz("N11", "HATA", "Sipariş çekme (kısmi): " + " | ".join(hatalar)[:400])
            if not sonuc and len(hatalar) == 3:
                raise RuntimeError("N11 siparişleri alınamadı: " + hatalar[0])
        return sonuc
    if pid == "hb":
        SIPARIS_TANI.clear()
        sonuc = []
        paketler = hb_paketleri_topla(ayar, int(saat) if saat else 96)
        for x in paketler:
            sonuc += siparis_normalle_hb_coklu(x)
        try:  # henuz paketlenmemis yeni siparisler ayri servisten gelir
            kalemler = hb_yeni_siparis_kalemleri(ayar)
        except requests.RequestException as e:
            kalemler = []
            SIPARIS_TANI["yeni_siparisler_hata"] = str(e)
        if kalemler:
            gorulen = {(o["no"], tuple(sorted(str(u.get("sku", "")) for u in o["urunler"]))) for o in sonuc}
            for o in siparis_normalle_hb_coklu({"items": kalemler, "status": ""}):
                if (o["no"], tuple(sorted(str(u.get("sku", "")) for u in o["urunler"]))) not in gorulen:
                    sonuc.append(o)
        SIPARIS_TANI["toplam_siparis"] = len(sonuc)
        return sonuc
    if pid == "trendruum":
        return [siparis_normalle_tr(x) for x in trendruum_siparisler(ayar)]
    if pid == "pazarama":
        return pazarama_siparisler(ayar, int(saat) if saat else 96)
    if pid == "idefix":
        return idefix_siparisler(ayar, int(saat) if saat else 96)
    if pid == "ptt":
        return ptt_siparisler(ayar, int(saat) if saat else 96)
    raise RuntimeError(f"{PAZAR_AD.get(pid, pid)} için sipariş çekme desteklenmiyor.")


# --------------------------------------------------------------------------
# Oturum (sayfa yenilense de açık kalır; imzalı, süreli jeton)
# --------------------------------------------------------------------------
def sifre_al():
    s = os.environ.get("APP_PASSWORD")
    if s:
        return s
    try:
        if "APP_PASSWORD" in st.secrets:
            return str(st.secrets["APP_PASSWORD"])
    except Exception:
        pass
    return None


def _oturum_surumu():
    try:
        return str(kv_oku("oturum_surumu", 0))
    except Exception:
        return "0"


def _imza(sifre, ts):
    return hmac.new(str(sifre).encode(), f"oturum:{ts}:{_oturum_surumu()}".encode(), hashlib.sha256).hexdigest()


def oturum_jetonu(sifre):
    ts = str(int(time.time()))
    return f"{ts}.{_imza(sifre, ts)}"


def jeton_gecerli(jeton, sifre):
    try:
        ts, imza = str(jeton).split(".", 1)
        return hmac.compare_digest(imza, _imza(sifre, ts)) and 0 <= time.time() - int(ts) < OTURUM_SURESI
    except Exception:
        return False


# --------------------------------------------------------------------------
# Arayüz yardımcıları
# --------------------------------------------------------------------------
def gen(fn, *a, **kw):
    """Streamlit sürümleri arasında 'tam genişlik' parametresi uyumu."""
    for ek in ({"width": "stretch"}, {"use_container_width": True}, {}):
        try:
            return fn(*a, **kw, **ek)
        except TypeError:
            continue
        except Exception as e:  # eski sürümde width='stretch' farklı hata verebilir
            if ek and "width" in str(e).lower():
                continue
            raise
    return fn(*a, **kw)


def tema_css():
    k = [".st-key-nav_%s button{background:%s;}" % (kid, renk) for kid, _, renk in ANA_MENU]
    k.append(".st-key-nav_Ayarlar button{background:#e2e8f0;}")
    for pid, p in PAZAR.items():
        k.append(".st-key-navp_%s button{background:%s;}" % (pid, p["pastel"]))
        for alt, _, _ in ALT:
            k.append(".st-key-sub_%s_%s button{background:#fff;border-left:5px solid %s;margin-left:16px;width:calc(100%% - 16px);}" % (pid, alt, p["renk"]))
    k.append('[data-testid="stSidebar"] button, [data-testid="stSidebar"] button p{color:#1e293b !important;}')
    k.append('[data-testid="stSidebar"] button[kind="primary"], [data-testid="stSidebar"] button[data-testid="stBaseButton-primary"]'
             '{font-weight:700;box-shadow:inset 0 0 0 2px #1e293b;}')
    return "<style>" + "".join(k) + "</style>"


ANA_MENU = [
    ("Anasayfa", "🏠 Anasayfa", "#dbeafe"),
    ("Bildirim", "🔔 Bildirimler", "#fef3c7"),
    ("Urunler", "📦 Sistemdeki Ürünler", "#f8fafc"),
    ("Kritik", "🔄 Oto Kritik Stok", "#dbeafe"),
]
ALT = [("siparis", "Siparişler", "🧾"), ("islemler", "Tüm İşlemleri", "🔗"), ("ayar", "Genel Ayarları", "⚙️")]


def git(sayfa_id):
    st.session_state["sayfa"] = sayfa_id


def git_pazar(pid, alt):
    st.session_state["acik_pazar"] = pid
    st.session_state["sayfa"] = f"{pid}:{alt}"


def ac_kapa(pid):
    st.session_state["acik_pazar"] = None if st.session_state.get("acik_pazar") == pid else pid


def cikis_yap():
    st.session_state.giris_ok = False
    try:  # çıkışta daha önce verilmiş tüm giriş bağlantıları (?t=...) geçersiz olsun
        kv_yaz("oturum_surumu", int(kv_oku("oturum_surumu", 0) or 0) + 1)
    except Exception:
        pass
    try:
        st.query_params.clear()
    except Exception:
        pass


def giris_ekrani(sifre):
    st.markdown(
        """<style>
[data-testid="stAppViewContainer"]{background:linear-gradient(135deg,#0f172a 0%,#1e293b 100%);}
.login-card{background:rgba(30,41,59,.85);border:1px solid rgba(255,255,255,.15);border-radius:20px;padding:45px;box-shadow:0 20px 40px rgba(0,0,0,.5);text-align:center;}
.login-title{color:#f8fafc;font-size:36px;font-weight:800;margin-bottom:10px;}
.login-sub{color:#94a3b8;font-size:16px;margin-bottom:20px;}
</style>""",
        unsafe_allow_html=True,
    )
    _, orta, _ = st.columns([1, 1.4, 1])
    with orta:
        st.markdown(
            '<div class="login-card"><div class="login-title">🦅 ŞahEntegre</div>'
            '<div class="login-sub">E-Ticaret Yönetim Paneli</div></div>',
            unsafe_allow_html=True,
        )
        with st.form("giris_formu"):
            girilen = st.text_input("🔑 Yönetici Şifresi", type="password", placeholder="••••••••")
            buton = gen(st.form_submit_button, "Giriş Yap", type="primary")
        if buton:
            simdi_g = time.time()
            son_hatalar = [t_ for t_ in (kv_oku("giris_hatalari", []) or []) if simdi_g - float(t_) < 900]
            if len(son_hatalar) >= 10:  # 15 dakikada 10 hatalı deneme: yeni sekme açmak sayacı sıfırlamaz
                st.error("⛔ Çok fazla hatalı deneme. 15 dakika sonra tekrar deneyin.")
                st.stop()
            hatalar = st.session_state.get("hatali_giris", 0)
            if hatalar >= 5:  # kaba kuvvet yavaşlatma
                time.sleep(min(2 ** (hatalar - 4), 30))
            if hmac.compare_digest(girilen.encode(), str(sifre).encode()):
                st.session_state.hatali_giris = 0
                st.session_state.giris_ok = True
                st.query_params["t"] = oturum_jetonu(sifre)
                st.rerun()
            else:
                st.session_state.hatali_giris = hatalar + 1
                try:
                    kv_yaz("giris_hatalari", son_hatalar + [simdi_g])
                except Exception:
                    pass
                st.error("❌ Hatalı şifre.")
    st.stop()


def secili_urunler(df, anahtar, kalici=False):
    if df.empty or "tedarikci" not in df.columns:
        return df
    liste = sorted(df["tedarikci"].dropna().unique().tolist())
    _hr = [str(x) for x in ((ayarlar.get("pazar_ted_haric") or {}).get(anahtar) or [])]
    if _hr:
        st.caption("🚫 Bu pazarda 'dokunma' listesinde olan tedarikçiler gönderim dışı: " + ", ".join(_hr))
        liste = [x for x in liste if str(x) not in _hr]
    if kalici:
        # Bilinçli seçim: hiçbir bayi kendiliğinden seçili gelmez; seçiminiz kaydedilir, sayfa yenilense/liste değişse de korunur.
        _anah = f"{anahtar}_ted_sec_k"
        _kv = f"gond_ted:{anahtar}"
        if _anah not in st.session_state:
            try:
                _kayit = [str(x) for x in (kv_oku(_kv, []) or [])]
            except Exception:
                _kayit = []
            st.session_state[_anah] = [x for x in liste if str(x) in _kayit]
        else:
            st.session_state[_anah] = [x for x in st.session_state[_anah] if x in liste]
        _sayim = df["tedarikci"].value_counts().to_dict()
        sec = st.multiselect("✅ Gönderilecek bayileri BİLİNÇLİ seçin (seçilmeyen bayi gönderilmez; seçiminiz kaydedilir)", liste,
                             format_func=lambda x: f"{x} ({int(_sayim.get(x, 0)):,} ürün)", key=_anah)
        try:
            if sorted(map(str, sec)) != sorted(str(x) for x in (kv_oku(_kv, []) or [])):
                kv_yaz(_kv, [str(x) for x in sec])
        except Exception:
            pass
        if not sec:
            st.warning("⚠️ Hiçbir bayi seçili değil: gönderilecek ürün yok. Yukarıdan göndermek istediğiniz bayiyi seçin.")
            return df.iloc[0:0]
        st.success("Gönderilecek bayiler: " + ", ".join(f"**{x}**" for x in sec))
        return df[df["tedarikci"].isin(sec)]
    sec = st.multiselect("Gönderilecek Tedarikçileri Seçin", liste, default=liste, key=f"{anahtar}_ted_sec")
    return df[df["tedarikci"].isin(sec)] if sec else df.iloc[0:0]


def hb_katalog_taban(ayar):
    """Katalog API tabani: urun adresindeki hepsiburada.com sunucusu, yoksa canli sunucu."""
    u = str(pa_al(ayar, "hb").get("urun_endpoint", "") or "").strip()
    host = (urllib.parse.urlparse(u).hostname or "").lower() if u else ""
    if not (host == "hepsiburada.com" or host.endswith(".hepsiburada.com")):
        host = "mpop.hepsiburada.com"
    return f"https://{host}/product/api"


def hb_kategori_ayikla(j):
    """get-all-categories yanitindan [{ID, Kategori}] cikarir (alan adlari esnek okunur)."""
    liste = None
    if isinstance(j, list):
        liste = j
    elif isinstance(j, dict):
        for a in ("data", "content", "items", "categories", "results"):
            v = j.get(a)
            if isinstance(v, list):
                liste = v
                break
            if isinstance(v, dict):
                for b in ("content", "items", "data", "categories"):
                    if isinstance(v.get(b), list):
                        liste = v[b]
                        break
                if liste is not None:
                    break
    cikti = []
    for x in (liste or []):
        if not isinstance(x, dict):
            continue
        cid = x.get("categoryId", x.get("id"))
        if cid in (None, ""):
            continue
        ad = str(x.get("displayName") or x.get("name") or "").strip()
        yol = x.get("paths") or x.get("path") or x.get("fullPath")
        if isinstance(yol, list):
            parca = [str(y.get("name") if isinstance(y, dict) else y).strip() for y in yol]
            yol = " > ".join(t for t in parca if t and t != "None")
        yol = str(yol or "").strip()
        if ad and not yol.endswith(ad):
            yol = f"{yol} > {ad}" if yol else ad
        cikti.append({"ID": str(cid).strip(), "Kategori": yol or str(cid)})
    return cikti


def hb_agac_yukle(ayar, en_fazla_sayfa=40, boyut=1000, filtre=None):
    """Tum uc kategorileri sayfa sayfa ceker (leaf=true, status=ACTIVE, available=true)."""
    taban = hb_katalog_taban(ayar)
    baslik = hb_header(ayar)
    sabit = dict(filtre) if filtre is not None else {"leaf": "true", "status": "ACTIVE", "available": "true"}
    hepsi, goruldu = [], set()
    sayfali = True
    for sayfa in range(en_fazla_sayfa):
        prm = dict(sabit)
        if sayfali:
            prm.update({"page": sayfa, "size": boyut, "version": 1})
        r = http("GET", f"{taban}/categories/get-all-categories", params=prm, headers=baslik, timeout=120, tries=2)
        if r.status_code in (400, 422) and sayfali and sayfa == 0:
            sayfali = False  # sayfalama parametreleri kabul edilmediyse yalnizca temel parametrelerle dene
            r = http("GET", f"{taban}/categories/get-all-categories", params=sabit, headers=baslik, timeout=120, tries=2)
        if r.status_code != 200:
            raise RuntimeError("Hepsiburada kategori listesi alinamadi: " + yanit_ozet(r))
        try:
            yeni = hb_kategori_ayikla(r.json())
        except Exception:
            raise RuntimeError("Hepsiburada kategori yaniti okunamadi: " + yanit_ozet(r))
        eklenen = 0
        for k in yeni:
            if k["ID"] not in goruldu:
                goruldu.add(k["ID"])
                hepsi.append(k)
                eklenen += 1
        if not sayfali or eklenen == 0 or len(yeni) < boyut:
            break
    if not hepsi:
        raise RuntimeError("Hepsiburada kategori listesi bos geldi.")
    return hepsi


def hb_oto_dugumler(ayar):
    """Otomatik eslestirme icin Hepsiburada uc kategorilerini Trendruum'daki gibi hazirlar."""
    out = []
    for k in hb_agac_yukle(ayar):
        son = k["Kategori"].split(">")[-1]
        out.append({"ID": k["ID"], "yol": k["Kategori"], "son": kat_belirtec(son), "tum": kat_belirtec(k["Kategori"])})
    return out


def hb_kategori_sema(ayar, cid):
    r = http("GET", f"{hb_katalog_taban(ayar)}/categories/{urllib.parse.quote(str(cid), safe='')}/attributes",
             headers=hb_header(ayar), timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:3000]


def hb_kategori_bulucu():
    if not pazar_bagli(ayarlar, "hb"):
        st.caption("Kategori aramak için önce Hepsiburada API bilgilerini kaydedin.")
        return
    st.caption("Önce 'Kategorileri yükle'ye basın (bir kez, birkaç yüz satır olabilir), sonra ürün tipini yazıp arayın. Seçeceğiniz kategori ürünün gerçek (uç) kategorisi olmalı.")
    if gen(st.button, "Kategorileri yükle", key="hbk_yukle"):
        try:
            with st.spinner("Hepsiburada kategorileri alınıyor..."):
                st.session_state["hbk_liste"] = hb_agac_yukle(ayarlar)
        except Exception as e:
            st.session_state["hbk_liste"] = None
            st.error(f"Hata: {e}")
    liste = st.session_state.get("hbk_liste")
    if not liste:
        return
    st.caption(f"{len(liste):,} uç kategori yüklendi.")
    ad = st.text_input("Kategori adı (birden çok kelime yazabilirsiniz)", key="hbk_ara")
    kel = tr_norm(ad).split()
    bulunan = kategori_siralama([k for k in liste if kel and all(w in tr_norm(k["Kategori"]) for w in kel)], ad)[:100]
    if not kel:
        return
    if not bulunan:
        st.warning("Sonuç bulunamadı; daha kısa ya da farklı bir kelime deneyin.")
        return
    d = pd.DataFrame(bulunan)
    st.dataframe(d, hide_index=True)
    secenek = [f"{k['ID']} — {k['Kategori']}" for k in bulunan]
    sec = st.selectbox("Listeden seç", secenek, key="hbk_sec")
    secilen = sec.split(" — ")[0].strip()
    mevcut_vk = pa_al(ayarlar, "hb").get("category_id") or "(boş)"
    st.caption(f"Şu an kayıtlı varsayılan kategori ID: {mevcut_vk}")
    kategoriye_ata_paneli("hb", secilen)
    k1, k2 = st.columns(2)
    if gen(k1.button, "Varsayılan kategori yap", key="hbk_varsayilan"):
        varsayilan_kategori_yaz("hb", secilen)
    if gen(k2.button, "Zorunlu alanları göster", key="hbk_sema"):
        try:
            st.session_state["hbk_sema_sonuc"] = (secilen,) + hb_kategori_sema(ayarlar, secilen)
        except Exception as e:
            st.error(f"Hata: {e}")
    sm = st.session_state.get("hbk_sema_sonuc")
    if sm and sm[0] == secilen:
        st.caption(f"Yanıt: HTTP {sm[1]}")
        j = sm[2] if isinstance(sm[2], dict) else {}
        veri = j.get("data") if isinstance(j.get("data"), (dict, list)) else j
        gruplar = veri if isinstance(veri, dict) else {"ozellikler": veri}
        gosterildi = 0
        for grup, oge in gruplar.items():
            if isinstance(oge, list):
                for x in oge:
                    if isinstance(x, dict) and (x.get("name") or x.get("id")):
                        zor = x.get("mandatory") or x.get("required")
                        st.write(f"- {grup}: {x.get('name') or x.get('id')}" + (" - ZORUNLU" if zor else ""))
                        gosterildi += 1
        if not gosterildi:
            st.text(sm[3])


def genel_kategori_ayikla(j):
    """Kategori yanitini (ic ice 'children' ya da duz 'parentId' listesi) [{ID, Kategori, Uc kategori}] yapar."""
    kok = j
    if isinstance(j, dict):
        for a in ("data", "content", "items", "categories", "result", "results"):
            if isinstance(j.get(a), list):
                kok = j[a]
                break
        else:
            kok = [j]
    kayit, goruldu = [], set()

    def al(d, *anahtar):
        for a in anahtar:
            if d.get(a) not in (None, ""):
                return d[a]
        return None

    def yuru(dugum, ust, derinlik=0):
        if not isinstance(dugum, dict) or derinlik > 12:
            return
        cid = al(dugum, "id", "categoryId", "_id")
        ad = al(dugum, "name", "title", "categoryName", "displayName")
        alt = None
        for a in ("children", "subCategories", "sub_categories", "categories", "subs"):
            if isinstance(dugum.get(a), list):
                alt = dugum[a]
                break
        yol = ust + ([str(ad)] if ad else [])
        if cid is not None and ad and str(cid) not in goruldu:
            goruldu.add(str(cid))
            kayit.append({"ID": str(cid), "yol": yol, "ust": al(dugum, "parentId", "parent_id", "parentCategoryId"),
                          "uc": not alt})
        for x in (alt or []):
            yuru(x, yol, derinlik + 1)

    for d in (kok if isinstance(kok, list) else []):
        yuru(d, [])
    # duz listede ust-alt iliskisi parentId ile kurulur
    by_id = {k["ID"]: k for k in kayit}
    ustler = {str(k["ust"]) for k in kayit if k["ust"] not in (None, "", 0, "0")}
    if ustler:
        def zincir(k, n=0):
            u = k["ust"]
            if n > 12 or u in (None, "", 0, "0") or str(u) not in by_id:
                return [k["yol"][-1]] if k["yol"] else []
            return zincir(by_id[str(u)], n + 1) + [k["yol"][-1]]
        for k in kayit:
            if len(k["yol"]) <= 1:
                k["yol"] = zincir(k)
            k["uc"] = k["ID"] not in ustler
    return [{"ID": k["ID"], "Kategori": " > ".join(k["yol"]), "Uc kategori": "evet" if k["uc"] else "hayir"} for k in kayit]


def idefix_agac_yukle(ayar):
    r = http("GET", f"{ID_BASE}/pim/product-category", headers=idefix_header(ayar), timeout=120, tries=2)
    if r.status_code != 200:
        raise RuntimeError("İdefix kategori listesi alınamadı: " + yanit_ozet(r))
    try:
        j = r.json()
    except Exception:
        raise RuntimeError("İdefix kategori yanıtı okunamadı: " + (r.text or "")[:400])
    liste = genel_kategori_ayikla(j)
    if not liste:
        raise RuntimeError("İdefix kategori yanıtı tanınamadı. Yanıtın başı: " + (r.text or "")[:500])
    return liste


def idefix_oto_dugumler(ayar):
    out = []
    for k in idefix_agac_yukle(ayar):
        if k["Uc kategori"] != "evet":
            continue
        out.append({"ID": k["ID"], "yol": k["Kategori"], "son": kat_belirtec(k["Kategori"].split(">")[-1]), "tum": kat_belirtec(k["Kategori"])})
    return out


def _idefix_marka_listesi(j):
    ogeler = j if isinstance(j, list) else ([j] if isinstance(j, dict) else [])
    out = []
    for x in ogeler:
        if isinstance(x, dict) and x.get("id") not in (None, ""):
            out.append({"ID": str(x["id"]), "Marka": str(x.get("title") or ""),
                        "Özel marka": "evet" if x.get("exclusiveBrand") else "hayır",
                        "Tür": "Yayınevi" if x.get("bookPublisher") else "Marka"})
    return out


def idefix_marka_ara(ayar, ad):
    """Dokumandaki marka servisleri: /pim/brand/by-name, olmazsa /pim/brand/search-by-name."""
    ad = str(ad or "").strip()
    if len(ad) < 2:
        raise ValueError("Aramak için en az 2 harf yazın.")
    h = idefix_header(ayar)
    for yol in ("by-name", "search-by-name"):
        r = http("GET", f"{ID_BASE}/pim/brand/{yol}", params={"title": ad}, headers=h, timeout=60, tries=1)
        if r.status_code == 200:
            try:
                liste = _idefix_marka_listesi(r.json())
            except Exception:
                liste = []
            if liste:
                return liste
        elif r.status_code not in (400, 404):
            raise RuntimeError("İdefix marka araması başarısız: " + yanit_ozet(r))
    return []


def idefix_marka_getir(ayar, marka_id):
    r = http("GET", f"{ID_BASE}/pim/brand/{urllib.parse.quote(str(marka_id).strip(), safe='')}",
             headers=idefix_header(ayar), timeout=60, tries=1)
    if r.status_code != 200:
        raise RuntimeError("Bu Marka ID İdefix'te bulunamadı: " + yanit_ozet(r))
    liste = _idefix_marka_listesi(r.json())
    if not liste:
        raise RuntimeError("Marka bilgisi okunamadı.")
    return liste[0]


def marka_id_yaz(pid, marka_id):
    pa_al(ayarlar, pid)["brand_id"] = str(marka_id).strip()
    ayar_yaz(ayarlar)
    st.session_state[f"marka_bilgi_{pid}"] = str(marka_id).strip()
    st.rerun()


def idefix_marka_bulucu():
    if not pazar_bagli(ayarlar, "idefix"):
        st.caption("Marka aramak için önce İdefix API bilgilerini kaydedin.")
        return
    st.caption("Ürünler bu markayla yüklenir. 'Özel marka = evet' olan markalara yetkiniz yoksa İdefix ürünü VENDOR_BRAND_ACCESS_DENIED ile reddeder.")
    kayitli = str(pa_al(ayarlar, "idefix").get("brand_id", "") or "").strip()
    if kayitli and gen(st.button, f"Kayıtlı Marka ID ({kayitli}) hangi marka?", key="idm_kontrol"):
        try:
            m = idefix_marka_getir(ayarlar, kayitli)
            ozel_m, tur_m = m["Özel marka"], m["Tür"]
            st.info(f"{m['ID']} = {m['Marka']} (özel marka: {ozel_m}, tür: {tur_m})")
        except Exception as e:
            st.error(f"Hata: {e}")
    ad = st.text_input("Marka adı", key="idm_ara")
    if gen(st.button, "Marka ara", key="idm_ara_btn"):
        try:
            st.session_state["idm_sonuc"] = idefix_marka_ara(ayarlar, ad)
            st.session_state["idm_aranan"] = ad
        except Exception as e:
            st.session_state["idm_sonuc"] = None
            st.error(f"Hata: {e}")
    liste = st.session_state.get("idm_sonuc")
    if liste is None:
        return
    if not liste:
        st.warning("Bu isimle marka bulunamadı. Marka İdefix'te kayıtlı değilse İdefix destekten marka ekletmeniz gerekir.")
        return
    st.dataframe(pd.DataFrame(liste), hide_index=True)
    secenek = []
    for m in liste:
        ozel_m = m["Özel marka"]
        secenek.append(f"{m['ID']} — {m['Marka']} (özel: {ozel_m})")
    sec = st.selectbox("Listeden seç", secenek, key="idm_sec")
    secilen = sec.split(" — ")[0].strip()
    if gen(st.button, "Bu markayı Marka ID olarak kaydet", key="idm_kaydet"):
        marka_id_yaz("idefix", secilen)


def n11_agac_yukle(ayar):
    """GET /cdn/categories: tum kategori agaci (subCategories null = en alt kategori)."""
    r = http("GET", f"{N11_BASE}/cdn/categories", headers=n11_header(kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret")), timeout=120, tries=2)
    if r.status_code != 200:
        raise RuntimeError("N11 kategori listesi alınamadı: " + yanit_ozet(r))
    try:
        j = r.json()
    except Exception:
        raise RuntimeError("N11 kategori yanıtı okunamadı: " + (r.text or "")[:400])
    liste = genel_kategori_ayikla(j)
    if not liste:
        raise RuntimeError("N11 kategori yanıtı tanınamadı. Yanıtın başı: " + (r.text or "")[:500])
    return liste


def n11_oto_dugumler(ayar):
    out = []
    for k in n11_agac_yukle(ayar):
        if k["Uc kategori"] != "evet":
            continue
        out.append({"ID": k["ID"], "yol": k["Kategori"], "son": kat_belirtec(k["Kategori"].split(">")[-1]), "tum": kat_belirtec(k["Kategori"])})
    return out


def n11_kategori_sema(ayar, cid):
    """GET /cdn/category/{id}/attribute: kategorinin ozellikleri (isMandatory true olanlar urun bazinda gonderilmeli)."""
    r = http("GET", f"{N11_BASE}/cdn/category/{urllib.parse.quote(str(cid), safe='')}/attribute",
             headers=n11_header(kimlik(ayar, "n11_key"), kimlik(ayar, "n11_secret")), timeout=60, tries=1)
    try:
        j = r.json()
    except Exception:
        j = None
    return r.status_code, j, (r.text or "")[:3000]


def n11_kategori_bulucu():
    if not pazar_bagli(ayarlar, "n11"):
        st.caption("Kategori aramak için önce N11 API bilgilerini kaydedin.")
        return
    st.caption("Önce 'Kategorileri yükle'ye basın, sonra ürün tipini yazıp arayın. N11 ürün eklemede yalnızca EN ALT düzey kategoriler kullanılır ('Uç kategori = evet').")
    if gen(st.button, "Kategorileri yükle", key="n11k_yukle"):
        try:
            with st.spinner("N11 kategorileri alınıyor..."):
                st.session_state["n11k_liste"] = n11_agac_yukle(ayarlar)
        except Exception as e:
            st.session_state["n11k_liste"] = None
            st.error(f"Hata: {e}")
    liste = st.session_state.get("n11k_liste")
    if not liste:
        return
    st.caption(f"{len(liste):,} kategori yüklendi.")
    ad = st.text_input("Kategori adı (birden çok kelime yazabilirsiniz)", key="n11k_ara")
    kel = tr_norm(ad).split()
    if not kel:
        return
    bulunan = kategori_siralama([k for k in liste if all(w in tr_norm(k["Kategori"]) for w in kel)], ad)[:100]
    if not bulunan:
        st.warning("Sonuç bulunamadı; daha kısa ya da farklı bir kelime deneyin.")
        return
    st.dataframe(pd.DataFrame(bulunan), hide_index=True)
    secenek = [f"{k['ID']} — {k['Kategori']}" for k in bulunan]
    sec = st.selectbox("Listeden seç", secenek, key="n11k_sec")
    secilen = sec.split(" — ")[0].strip()
    mevcut_vk = pa_al(ayarlar, "n11").get("category_id") or "(boş)"
    st.caption(f"Şu an kayıtlı varsayılan kategori ID: {mevcut_vk}")
    kategoriye_ata_paneli("n11", secilen)
    k1, k2 = st.columns(2)
    if gen(k1.button, "Varsayılan kategori yap", key="n11k_varsayilan"):
        varsayilan_kategori_yaz("n11", secilen)
    if gen(k2.button, "Zorunlu alanları göster", key="n11k_sema"):
        try:
            st.session_state["n11k_sema_sonuc"] = (secilen,) + n11_kategori_sema(ayarlar, secilen)
        except Exception as e:
            st.error(f"Hata: {e}")
    sm = st.session_state.get("n11k_sema_sonuc")
    if sm and sm[0] == secilen:
        st.caption(f"Yanıt: HTTP {sm[1]}")
        j = sm[2] if isinstance(sm[2], dict) else {}
        ozellikler = [x for x in (j.get("categoryAttributes") or []) if isinstance(x, dict)]
        for x in ozellikler:
            etiketler = []
            if x.get("isMandatory"):
                etiketler.append("ZORUNLU")
            if x.get("isVariant"):
                etiketler.append("varyant")
            if not x.get("isCustomValue"):
                etiketler.append("listeden değer seçilmeli")
            eklenti = " - " + ", ".join(etiketler) if etiketler else ""
            st.write(f"- {x.get('attributeName')} (id {x.get('attributeId')}){eklenti}")
        if not ozellikler:
            st.text(sm[3])


def idefix_kategori_bulucu():
    if not pazar_bagli(ayarlar, "idefix"):
        st.caption("Kategori aramak için önce İdefix API bilgilerini kaydedin.")
        return
    st.caption("Önce 'Kategorileri yükle'ye basın, sonra ürün tipini yazıp arayın. Yalnızca 'Uç kategori = evet' olanları seçin.")
    if gen(st.button, "Kategorileri yükle", key="idk_yukle"):
        try:
            with st.spinner("İdefix kategorileri alınıyor..."):
                st.session_state["idk_liste"] = idefix_agac_yukle(ayarlar)
        except Exception as e:
            st.session_state["idk_liste"] = None
            st.error(f"Hata: {e}")
    liste = st.session_state.get("idk_liste")
    if not liste:
        return
    st.caption(f"{len(liste):,} kategori yüklendi.")
    ad = st.text_input("Kategori adı (birden çok kelime yazabilirsiniz)", key="idk_ara")
    kel = tr_norm(ad).split()
    if not kel:
        return
    bulunan = kategori_siralama([k for k in liste if all(w in tr_norm(k["Kategori"]) for w in kel)], ad)[:100]
    if not bulunan:
        st.warning("Sonuç bulunamadı; daha kısa ya da farklı bir kelime deneyin.")
        return
    st.dataframe(pd.DataFrame(bulunan), hide_index=True)
    secenek = [f"{k['ID']} — {k['Kategori']}" for k in bulunan]
    sec = st.selectbox("Listeden seç", secenek, key="idk_sec")
    secilen = sec.split(" — ")[0].strip()
    mevcut_vk = pa_al(ayarlar, "idefix").get("category_id") or "(boş)"
    st.caption(f"Şu an kayıtlı varsayılan kategori ID: {mevcut_vk}")
    kategoriye_ata_paneli("idefix", secilen)
    if gen(st.button, "Varsayılan kategori yap", key="idk_varsayilan"):
        varsayilan_kategori_yaz("idefix", secilen)


def oto_kalan_ozeti(sat, kaydedilen_kategoriler):
    """Kaydedilmeyen kategorilerin özeti (neden eşleşmediğini gösterir)."""
    kalan = [r for r in sat if str(r.get("Tedarikçi kategorisi")) not in kaydedilen_kategoriler]
    if not kalan:
        return ""
    urun = sum(int(r.get("Ürün") or 0) for r in kalan)
    yok = sum(1 for r in kalan if not str(r.get("ID", "")).strip())
    en = sorted(kalan, key=lambda r: -int(r.get("Ürün") or 0))[:12]
    satir = "; ".join(f"{r['Tedarikçi kategorisi']} ({int(r['Ürün'])})" for r in en)
    return (f" Kaydedilmeyen: {len(kalan)} kategori / {urun:,} ürün ({yok} tanesi için pazarda hiç öneri bulunamadı). "
            f"En kalabalık olanlar: {satir}. Bunlar için 'Kelimeyle toplu atama'yı kullanın.")


def _tam_kelime_var(yol, kelimeler):
    """Kategori adındaki her kelime, başlıkta (çekim eki kadar farkla) TAM kelime olarak geçiyor mu? ('Kombine' ≠ 'Kombiler', 'Makara' ≠ 'Makarna')."""
    for w in _kat_ad_norm(str(yol).split(">")[-1]).replace("&", " ").split():
        w = re.sub(r"[^a-z0-9]", "", w)
        if len(w) < 2 or w in ("ve", "ile", "icin", "diger"):
            continue
        if not any(tw == w or (tw.startswith(w) and len(tw) - len(w) <= 2) or (w.startswith(tw) and len(w) - len(tw) <= 2 and len(tw) >= 4) or (len(tw) >= 4 and w.startswith(tw) and w[len(tw):] in ("lar", "ler", "lari", "leri")) for tw in kelimeler):
            return False
    return True


GUCLU_TIP_KOKLERI = {"corap", "kulak", "kupe", "bilek", "bilez", "kolye", "parfu", "gozlu", "saat", "ayakk", "canta", "pantl", "panto", "mont", "kazak", "elbis",
                     "gecel", "sutye", "tshir", "sweat", "yuzuk", "sapka", "eldiv", "kemer", "kulot", "pijam", "etek", "gomle", "ceket", "sort", "terli", "bot", "sandal"}


def tip_celiskisi(d, baslik):
    """KESİN KURAL: başlıkta güçlü bir ürün tipi (çorap, kulaklık, küpe…) varsa, kategori yolunda da güçlü tip varsa ve hiçbiri ortak değilse
    kategori YANLIŞTIR. (Tedarikçi kategorisi 'Parfüm/Bileklik' diye hatalı yazılmış bir ÇORAP, Parfüm'e gidemez.)"""
    try:
        bw = {w[:5] for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(str(baslik).split("|")[0])) if len(w) >= 3} & GUCLU_TIP_KOKLERI
        yw = {w[:5] for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(str(d["yol"]))) if len(w) >= 3} & GUCLU_TIP_KOKLERI
    except Exception:
        return False
    if "corap" in bw and "corap" not in yw:
        _yt = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(str(d["yol"]))))
        if not any(w.startswith(("patik", "tozluk")) for w in _yt):
            return True  # başlığında 'çorap' olan ürün, yolunda 'çorap' geçmeyen hiçbir kategoriye (Boya, Yılbaşı, Kalem Seti, Günlük…) gitmez
    if "corap" in bw and "corap" not in yw and yw:  # çorap ürünü hiçbir zaman başka bir ürün tipi kategorisine (Parfüm, Bileklik…) gitmez; 'Parfümlü çorap' çoraptır
        return True
    return bool(bw and yw and not (bw & yw))


def kitap_kategorisi_mi(d, kat):
    """DAR kural: yolda TAM 'Kitap' düğümü olmalı; yaprak genel olmamalı ('Aksesuarlar', 'Hobi', 'Diğer'); yaprağın adı TEDARİKÇİ KATEGORİSİNDE geçmeli
    (kitap türü: Psikoloji, Felsefe…). Başlıkta ürün tipi aranmaz çünkü kitap adları tür içermez."""
    try:
        if not kat or not d.get("son") or ">>>" in str(kat):  # kitap XML'inin türleri düz adlardır ('Psikoloji'); '>>>' yollu kategoriler (SÜPERMARKET >>> Sağlık…) kitap değildir
            return False
        segs = [_kat_ad_norm(x) for x in str(d["yol"]).split(">")[:-1]]
        if "kitap" not in segs:
            return False
        genel = GENEL_UST_KELIME | {"hobi", "diger", "genel", "kate", "akses", "urunl"}
        if not (d["son"] - genel):
            return False
        # Eğitim/ders kitabı/sınav/dijital dergi dalları: tedarikçi kategorisi bunları açıkça söylemiyorsa roman, felsefe, tarih gibi türler oraya konmaz
        _kw = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(str(kat))))
        _yw = set(re.findall(r"[a-z0-9]+", " ".join(segs)))
        for _z in ("egitim", "ders", "sinav", "dijital", "dergi", "dergiler", "okul", "yabanci"):
            if _z in _yw and _z not in _kw:
                return False
        return d["son"] <= kat_belirtec(str(kat).replace(">>>", " "))
    except Exception:
        return False


def urun_kat_uygun_mu(d, on_j, T, baslik, kat=None):
    """Kayıtlı ürün-kategori eşleşmesi aynı kurallarla (bağlam ya da nadir ad + tam kelime) hâlâ geçerli mi?"""
    if tip_celiskisi(d, baslik):
        return False
    if not (d["son"] - CINSIYET_KELIME - GENEL_UST_KELIME - {"diger", "genel", "kate", "akses", "urunl"}):
        return False  # yaprağın adı yalnızca genel kelimeden ('Aksesuar', 'Diğer') ya da cinsiyet/yaştan ('Çocuk') yalnızca cinsiyet/yaş kelimesi ('Çocuk', 'Kadın'): ürün tipi içermez, kelime eşleşmesi anlamsız
    _kc0, _pc0 = _cinsiyet_kumesi(d.get("tum") or set()), _cinsiyet_kumesi(T)
    if _kc0 and _pc0 and not (_kc0 & _pc0):
        return False  # kategori yolu cinsiyetli ('Kadın > …') ve ürün başka cinsiyette ('Erkek …') → yanlış kategori
    _kel = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(baslik))) | {w for t in T for w in (t,)}
    if kitap_kategorisi_mi(d, kat):
        return True  # kitap türü: tedarikçi kategorisi (Psikoloji, Felsefe…) başlıkta aranmaz
    _yas_k = {"bebek", "cocuk"} & (d.get("tum") or set())
    if _yas_k and not (_yas_k & (T | kat_belirtec(baslik))):
        return False  # kategori yolu bebek/çocuk dalı ('Erkek Bebek > Giyim > Çorap') ama ürün bebek/çocuk ürünü değil → yetişkin ürünü bebek kategorisine gitmez
    try:
        _sert = bool(ayarlar.get("kat_sert_mod", True))
    except Exception:
        _sert = True
    if _sert:  # SIKI MOD: kategori adının tüm kelimeleri ÜRÜN BAŞLIĞINDA geçmeli. Tedarikçinin kategori alanı güvenilmez olabilir
        # ('Mouse' → 'Tablet Aksesuarları', 'Şarj kablosu' → 'Kablosuz Şarj Cihazı'); kategori adı kendi kendini doğrulayamaz.
        _Tt = kat_belirtec(baslik)
        if not ((d["son"] - CINSIYET_KELIME) <= _Tt):
            if not ust_tip_uygun(d, _Tt | _cinsiyet_kumesi(T), set(re.findall(r"[a-z0-9]+", _kat_ad_norm(baslik)))):
                return False
    if not d["son"] <= T:
        return ust_tip_uygun(d, T, _kel)  # 'Bijuteri Küpe' gibi genel alt kategori: adı başlıkta geçmez ama üst düğüm ('Küpe') geçer
    if baglam_uygun(on_j, T):
        return True
    _kel = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(baslik)))
    if on_j[3] and _tam_kelime_var(d["yol"], _kel):
        return True
    return tip_kurali_uygun(d, T, _kel) or ust_tip_uygun(d, T, _kel)


GENEL_ALT_KELIME = {"bijuteri", "diger", "digerleri", "genel", "karisik", "cesitli"}


def ust_tip_uygun(d, T, kel):
    """Ürün tipi 'ara düğüm' ise (HB: Kadın > Küpe > {İnci Küpe, Altın Küpe, Bijuteri Küpe…}) ve başlıkta malzeme belirtilmemişse,
    o düğümün GENEL alt kategorisi ('Bijuteri Küpe', 'Diğer …') kabul edilir. Üst düğüm adı başlıkta tam kelime geçmeli, cinsiyet çelişmemeli."""
    p = [x.strip() for x in str(d["yol"]).split(">")]
    if len(p) < 3:
        return False
    leaf_w = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(p[-1])))
    if not (leaf_w & GENEL_ALT_KELIME):
        return False
    ust = p[-2]
    ust_t = _kat_kelimeler(ust)
    if not ust_t or sum(len(t) for t in ust_t) < 4 or len(ust_t) > 2 or not ust_t <= T:
        return False
    if not _tam_kelime_var(">".join(p[:-1]), kel):
        return False
    pc, kc = _cinsiyet_kumesi(T), _cinsiyet_kumesi(d.get("tum") or set())
    return not (pc and kc and not (pc & kc))


def _cinsiyet_kumesi(T):
    return {t for t in T if t in CINSIYET_KELIME} - {"genel", "unise"}


def tip_kurali_uygun(d, T, kel):
    """ÜRÜN TİPİ kuralı (Metentegre gibi): kategori adı ('Küpe', 'Mont', 'Vida') başlıkta TAM kelime olarak geçiyorsa,
    üst kategorileri başlıkta geçmese de kabul edilir; ancak cinsiyet çelişmemeli (erkek ürünü 'Kadın Takı > Küpe'ye gitmez)."""
    son = d.get("son")
    if not son or not son <= T:
        return False
    if sum(len(t) for t in son) < 4 or not _tam_kelime_var(d["yol"], kel):
        return False
    if len(_kat_kelimeler(str(d["yol"]).split(">")[-1])) > 3:
        return False
    pc, kc = _cinsiyet_kumesi(T), _cinsiyet_kumesi(d.get("tum") or set())
    if pc and kc and not (pc & kc):
        return False
    return True


def urun_basligi_kategori_bul(df, dugumler, gevsek=False):
    """Her ürünün başlığındaki (ve kategorisindeki) kelimelerden en uygun pazar uç kategorisini bulur.
    Kural: pazar kategori adındaki TÜM kelimeler başlıkta geçmeli. Dönüş: DataFrame(barkod, baslik, id, yol)."""
    indeks = {}
    for i, d in enumerate(dugumler):
        if d["son"]:
            for t in d["son"]:
                indeks.setdefault(t, []).append(i)
    satirlar = []
    _on = baglam_onhazirla(dugumler)
    idx_ = {id(d): i for i, d in enumerate(dugumler)}
    _gen_idx = [i for i, d in enumerate(dugumler)
                if set(re.findall(r"[a-z0-9]+", _kat_ad_norm(str(d["yol"]).split(">")[-1]))) & GENEL_ALT_KELIME]
    for barkod, ad, kat in zip(df["barkod"].astype(str), df["urun_adi"].astype(str), df["kategori"].fillna("").astype(str)):
        T = urun_belirtec(ad, kat)
        _kel = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(ad))) | set(re.findall(r"[a-z0-9]+", _kat_ad_norm(kat.split(">>>")[-1])))
        _pc = _cinsiyet_kumesi(T)
        _bw = re.findall(r"[a-z0-9]+", _kat_ad_norm(ad.split("|")[0]))
        def _pos(d, _bw=_bw):  # kategori adının başlıktaki (son) konumu: Türkçe'de ürün tipi ismin SONUNDADIR ('Babet Çorap' = çorap)
            p_ = -1
            for ix, w in enumerate(_bw):
                if any(w == t or w[:5] == t for t in d["son"]):
                    p_ = ix
            return p_
        sayac = {}
        for t in T:
            for i in indeks.get(t, ()):
                sayac[i] = sayac.get(i, 0) + 1
        en, en_puan, en_tip, aday0, _aday_tum = None, -1e9, False, [], []
        for i, c in sayac.items():
            d = dugumler[i]
            if c != len(d["son"]):
                continue
            tip = False
            if not baglam_uygun(_on[i], T):
                if kitap_kategorisi_mi(d, kat):
                    tip = True  # kitap türü kategorisi: tedarikçi kategorisiyle eşleşiyorsa kabul (tip adayı olarak)
                elif ((gevsek and _on[i][2]) or _on[i][3]) and _tam_kelime_var(d["yol"], _kel):
                    pass
                elif tip_kurali_uygun(d, T, _kel):
                    tip = True
                else:
                    continue
            _kc = _cinsiyet_kumesi(d["tum"])
            _yabanci = len({t for a in _on[i][1] for t in a} - T - CINSIYET_KELIME) if not _on[i][0] else 0  # üst kategorilerde ürünle ilgisiz kelimeler (spor, outdoor…)
            puan0 = len(d["son"]) * 10 + len(d["tum"] & T) * 2 + (4 if (_pc and _kc and _pc & _kc) else 0) - (3 if (_kc and not _pc) else 0) - _yabanci
            puan = puan0 - len(d["yol"]) / 1000.0
            if tip:
                aday0.append((puan0, d["yol"]))
            _aday_tum.append((puan, d, tip, _pos(d)))
        if _aday_tum:  # ürün tipi (baş isim) başlıkta en SONDAKİ kategori adıdır; daha öndeki ('Babet', 'Sneaker') sıfat sayılır
            for _mp in sorted({x[3] for x in _aday_tum}, reverse=True):  # önce baş isim (başlıkta en sondaki), geçen yoksa bir öncekine in
                for puan, d, tip, _ps in sorted(_aday_tum, key=lambda x: -x[0]):
                    if _ps == _mp:
                        _ji = idx_.get(id(d))
                        if _ji is not None and not urun_kat_uygun_mu(d, _on[_ji], T, ad, kat):
                            continue  # gönderim kapısının reddedeceği adayı seçme (ör. 'Gecelik' → Müzik > Fantazi)
                        en, en_puan, en_tip = d, puan, tip
                        break
                if en is not None:
                    break
        if en is None:  # ara-düğüm kuralı: 'Küpe' başlıkta var, malzeme yok → 'Bijuteri Küpe' gibi genel alt kategori
            _ad, _a0 = [], -1
            for i in _gen_idx:
                d = dugumler[i]
                if ust_tip_uygun(d, T, _kel):
                    _kc = _cinsiyet_kumesi(d["tum"])
                    pz = len(d["tum"] & T) * 2 + (4 if (_pc and _kc and _pc & _kc) else 0) - (3 if (_kc and not _pc) else 0)
                    _ad.append((pz, d))
            if _ad:
                _mx = max(x for x, _ in _ad)
                _top = [d for x, d in _ad if x == _mx]
                if len({str(d["yol"]).rsplit(">", 1)[0] for d in _top}) == 1:
                    en = sorted(_top, key=lambda d: ("bijuteri" not in _kat_ad_norm(d["yol"]), len(d["yol"])))[0]
        if en is not None and en_tip and aday0:  # eşit güçte adaylar arasında değerli maden/bebek/çocuk dalları (Altın/Gümüş/Mücevher…) başlıkta yazmıyorsa ele
            _mx0 = max(x for x, _ in aday0)
            _top0 = [y for p, y in aday0 if p == _mx0]
            if len(_top0) > 1:
                _ozel = {"altin", "gumus", "pirlanta", "elmas", "mucevher", "degerli", "bebek", "cocuk", "pul", "ithal"}
                _tt = [y for y in _top0 if not ((set(re.findall(r"[a-z0-9]+", _kat_ad_norm(y))) & _ozel) - _kel)]
                if len(_tt) == 1:
                    _dn = next((d for d in dugumler if d["yol"] == _tt[0]), None)
                    _jn = idx_.get(id(_dn)) if _dn is not None else None
                    if _dn is not None and _jn is not None and urun_kat_uygun_mu(_dn, _on[_jn], T, ad, kat):
                        en = _dn
                        aday0 = [(_mx0, _tt[0])]
        if en is not None and en_tip:  # birden çok eşit güçte farklı 'tip' adayı varsa tahmin yürütme, gönderme
            _p0 = [p for p, _ in aday0 if p == max(x for x, _ in aday0)]
            _ust = {y.rsplit(">", 1)[0] for p, y in aday0 if p == max(x for x, _ in aday0)}
            if len(_p0) > 1 and len(_ust) > 1:
                en = None
        if en is not None:
            satirlar.append({"barkod": barkod, "baslik": ad, "id": str(en["ID"]), "yol": en["yol"]})
    return pd.DataFrame(satirlar, columns=["barkod", "baslik", "id", "yol"])


def esleme_denetimi(pid, pa):
    """Kayıtlı kategori eşleştirmelerini (tedarikçi kategorisi → pazar kategorisi ve ürün bazlı) aynı sıkı kuralla denetler."""
    yuk = {"trendruum": trendruum_agac_yukle, "hb": hb_oto_dugumler, "idefix": idefix_oto_dugumler,
           "n11": n11_oto_dugumler, "ptt": ptt_oto_dugumler, "pazarama": pazarama_oto_dugumler}.get(pid)
    if not yuk:
        return
    with st.expander("🔎 Kayıtlı eşleştirmeleri denetle (yanlış kategoriye gidenler var mı?)"):
        st.caption("Daha önce kaydedilen eşleştirmeleri pazar yerinin kategori ağacıyla karşılaştırır. Üst kategorisi ürünle uyuşmayanları 'ŞÜPHELİ' diye işaretler; "
                   "siz onaylayıp silebilirsiniz. Pazar yeri listesinde bulunamayan ID'ler kontrol edilemez, dokunulmaz.")
        bild = st.session_state.pop(f"den_bildirim_{pid}", None)
        if bild:
            st.success(bild)
        if gen(st.button, "🔎 Denetle", key=f"den_btn_{pid}"):
            try:
                with st.spinner("Kategori listesi alınıyor ve eşleştirmeler denetleniyor..."):
                    dug = yuk(ayarlar)
                    on = baglam_onhazirla(dug)
                    idx = {str(d["ID"]): j for j, d in enumerate(dug)}
                    d_ = urunleri_oku()
                    ana = d_["kategori"].fillna("").astype(str).map(lambda k: k.split(">>>")[0].strip())
                    adet = ana[ana != ""].value_counts()
                    sup_k, kontrol_edilemedi, uygun = [], 0, 0
                    for ted, cid in (pa.get("kategori_eslesme") or {}).items():
                        j = idx.get(str(cid))
                        if j is None:
                            kontrol_edilemedi += 1
                            continue
                        t = _kat_kelimeler(ted)
                        if ptt_kategori_uyumu(ted, dug[j]["yol"]) and baglam_uygun(on[j], t):
                            uygun += 1
                        else:
                            sup_k.append({"Tedarikçi kategorisi": ted, "Ürün": int(adet.get(ted, 0)), "ID": str(cid), "Pazar kategorisi": dug[j]["yol"]})
                    sup_u = []
                    ukh = urun_kat_haritasi(pid)
                    if ukh:
                        bil = d_.drop_duplicates("barkod").set_index(d_.drop_duplicates("barkod")["barkod"].astype(str))
                        for b_, cid in ukh.items():
                            j = idx.get(str(cid))
                            if j is None or b_ not in bil.index:
                                continue
                            T = urun_belirtec(str(bil.at[b_, "urun_adi"]), str(bil.at[b_, "kategori"]))
                            if not urun_kat_uygun_mu(dug[j], on[j], T, str(bil.at[b_, "urun_adi"]), str(bil.at[b_, "kategori"])):
                                sup_u.append(b_)
                st.session_state[f"den_{pid}"] = (sup_k, sup_u, uygun, kontrol_edilemedi, len(ukh or {}))
            except Exception as e:
                st.session_state[f"den_{pid}"] = None
                st.error(f"Hata: {e}")
        v = st.session_state.get(f"den_{pid}")
        if not v:
            return
        sup_k, sup_u, uygun, kont, uk_say = v
        st.write(f"Kategori eşleştirmesi: **{uygun}** uygun, **{len(sup_k)}** şüpheli, **{kont}** kontrol edilemedi. "
                 f"Ürün bazlı eşleşme: **{uk_say:,}** kayıttan **{len(sup_u):,}** şüpheli.")
        if sup_k:
            st.dataframe(pd.DataFrame(sup_k).sort_values("Ürün", ascending=False), hide_index=True)
            if gen(st.button, f"🗑️ {len(sup_k)} şüpheli kategori eşleştirmesini sil ({sum(x['Ürün'] for x in sup_k):,} ürün gönderilmez olur)", key=f"den_sil_k_{pid}"):
                esl = dict(pa.get("kategori_eslesme") or {})
                for x in sup_k:
                    esl.pop(x["Tedarikçi kategorisi"], None)
                pa["kategori_eslesme"] = esl
                ayar_yaz(ayarlar)
                st.session_state.pop(f"den_{pid}", None)
                st.session_state[f"den_bildirim_{pid}"] = f"{len(sup_k)} şüpheli eşleştirme silindi."
                st.rerun()
        if sup_u:
            if gen(st.button, f"🗑️ {len(sup_u):,} şüpheli ürün bazlı eşleşmeyi sil", key=f"den_sil_u_{pid}"):
                ukh = dict(urun_kat_haritasi(pid))
                for b_ in sup_u:
                    ukh.pop(b_, None)
                urun_kat_yaz(pid, ukh)
                st.session_state.pop(f"den_{pid}", None)
                st.session_state[f"den_bildirim_{pid}"] = f"{len(sup_u):,} şüpheli ürün bazlı eşleşme silindi."
                st.rerun()


def urun_baslik_esleme(pid, pa):
    pazar_ad = {"trendruum": "Trendruum", "hb": "Hepsiburada", "idefix": "İdefix", "n11": "N11", "ptt": "PTT AVM", "pazarama": "Pazarama"}.get(pid, pid)
    with st.expander("🧠 Ürün başlığına göre otomatik kategori (kategori adı işe yaramayanlar için: marka adı, 'Diğer' vb.)"):
        st.caption(f"Kategorisi eşleşmemiş ürünlerin BAŞLIĞINA bakıp {pazar_ad} kategorisini ürün ürün bulur. "
                   "Kural: pazar kategorisinin adındaki tüm kelimeler başlıkta geçmeli (örn. 'Tavan Boyası' başlıkta varsa 'Tavan Boyası' kategorisi). "
                   "Bulunamayan ürünler yine gönderilmez. Kaydetmeden önce örnek tabloyu kontrol edin.")
        bildirim = st.session_state.pop(f"ub_bildirim_{pid}", None)
        if bildirim:
            st.success(bildirim)
        gevsek_ = st.checkbox("Gevşek mod: tek kelimelik ama pazarda BENZERSİZ kategori adları da başlıkta geçince yeter (daha çok ürün bulur, daha çok hata riski; örnekleri kontrol edin)",
                              key=f"ub_gevsek_{pid}")
        if gen(st.button, "🔍 Kategorisiz ürünleri başlığa göre tara", key=f"ub_tara_{pid}"):
            try:
                with st.spinner("Pazar yeri kategorileri alınıyor ve ürünler taranıyor..."):
                    dugumler = {"trendruum": trendruum_agac_yukle, "hb": hb_oto_dugumler, "idefix": idefix_oto_dugumler,
                                "n11": n11_oto_dugumler, "ptt": ptt_oto_dugumler, "pazarama": pazarama_oto_dugumler}[pid](ayarlar)
                    d_ = urunleri_oku()
                    d_ = d_[d_["stok"] > 0].drop_duplicates("barkod")
                    bos = d_[[not kat_sec(pa, ayarlar, k_, pid, b_) for k_, b_ in zip(d_["kategori"], d_["barkod"])]]
                    sonuc = urun_basligi_kategori_bul(bos, dugumler, gevsek=gevsek_)
                st.session_state[f"ub_sonuc_{pid}"] = (len(bos), sonuc)
                _bul = set(sonuc["barkod"].astype(str))
                st.session_state[f"ub_yok_{pid}"] = [str(x) for b_, x in zip(bos["barkod"].astype(str), bos["urun_adi"].astype(str)) if b_ not in _bul][:4000]
                try:  # bulunamayan ürünler için "pazarda en yakın aday" (kategori yok mu, yoksa kural mı sıkı?)
                    import random as _r2
                    _ornek = _r2.Random(2).sample(st.session_state[f"ub_yok_{pid}"], min(25, len(st.session_state[f"ub_yok_{pid}"])))
                    _ind = {}
                    for _i2, _d2 in enumerate(dugumler):
                        for _t2 in _d2["son"]:
                            _ind.setdefault(_t2, []).append(_i2)
                    _tan = []
                    for _ad2 in _ornek:
                        _T2 = kat_belirtec(_ad2)
                        _say = {}
                        for _t2 in _T2:
                            for _i2 in _ind.get(_t2, ()):
                                _say[_i2] = _say.get(_i2, 0) + 1
                        _en = max(_say.items(), key=lambda kv: (kv[1] / max(len(dugumler[kv[0]]["son"]), 1), kv[1], -len(dugumler[kv[0]]["yol"])), default=None)
                        if _en:
                            _dd = dugumler[_en[0]]
                            _tan.append({"Ürün başlığı": _ad2[:80], "Pazardaki en yakın kategori": _dd["yol"][-90:], "Kelime uyumu": f"{_en[1]}/{len(_dd['son'])}"})
                        else:
                            _tan.append({"Ürün başlığı": _ad2[:80], "Pazardaki en yakın kategori": "— (hiç ortak kelime yok)", "Kelime uyumu": "0"})
                    st.session_state[f"ub_yakin_{pid}"] = _tan
                except Exception:
                    st.session_state[f"ub_yakin_{pid}"] = None
                st.session_state[f"ub_tani_{pid}"] = (len(dugumler), [str(x["yol"]) for x in dugumler[:4]])
            except Exception as e:
                st.session_state[f"ub_sonuc_{pid}"] = None
                st.error(f"Hata: {e}")
        v = st.session_state.get(f"ub_sonuc_{pid}")
        if not v:
            return
        toplam, sonuc = v
        _t = st.session_state.get(f"ub_tani_{pid}")
        if _t:
            st.caption(f"ℹ️ Pazar yerinden okunan uç kategori sayısı: **{_t[0]:,}** · örnekler: " + " | ".join(_t[1]))
            if _t[0] < 50:
                st.error("Pazar yerinden çok az uç kategori okunabildi; kategori ağacı eksik taranmış. Aşağıdaki düğmeyle taramayı baştan başlatıp 🪄 TEK TUŞ'a birkaç kez basın.")
                if pid == "ptt" and gen(st.button, "🔄 PTT kategori taramasını BAŞTAN başlat", key="ptt_tarama_sifirla_b"):
                    ptt_tarama_sifirla()
                    st.success("Tarama sıfırlandı. Şimdi 🪄 TEK TUŞ'a basın.")
        st.write(f"Kategorisiz **{toplam:,}** üründen **{len(sonuc):,}** tanesi için kategori bulundu; **{toplam - len(sonuc):,}** ürün için bulunamadı.")
        _yok = st.session_state.get(f"ub_yok_{pid}")
        if _yok:
            with st.expander(f"❓ Kategori bulunamayan ürünlerden örnekler ({toplam - len(sonuc):,} ürün)"):
                import random as _rnd
                st.caption("Bunlar başlıkta pazar kategorisi adı geçmediği için bulunamadı. Aynı türden çok ürün varsa 'Kelimeyle toplu atama' ile (örn. 'led', 'şarj') tek seferde bağlayabilirsiniz.")
                st.dataframe(pd.DataFrame({"Ürün başlığı": _rnd.Random(1).sample(_yok, min(40, len(_yok)))}), hide_index=True)
        if pid == "hb":
            if gen(st.button, "🧪 Hepsiburada kategori listesi tam mı? (filtre sınaması)", key="hb_filtre_test"):
                _rap = []
                with st.spinner("Üç farklı filtreyle kategori listesi çekiliyor…"):
                    for _ad, _f in (("leaf+ACTIVE+available (şu an kullanılan)", {"leaf": "true", "status": "ACTIVE", "available": "true"}),
                                    ("leaf+ACTIVE", {"leaf": "true", "status": "ACTIVE"}), ("yalnız leaf", {"leaf": "true"})):
                        try:
                            _l = hb_agac_yukle(ayarlar, filtre=_f)
                            _ara = {w: sum(1 for k in _l if w in tr_norm(k["Kategori"])) for w in ("pense", "tornavida", "makas", "sac maşası".replace("ş", "s"))}
                            _rap.append(f"{_ad}: {len(_l):,} kategori · 'pense' geçen {_ara['pense']}, 'tornavida' {_ara['tornavida']}, 'makas' {_ara['makas']}")
                        except Exception as e:
                            _rap.append(f"{_ad}: hata {str(e)[:150]}")
                st.session_state["hb_filtre_rapor"] = _rap
            for _x in (st.session_state.get("hb_filtre_rapor") or []):
                st.write("• " + _x)
        _yk = st.session_state.get(f"ub_yakin_{pid}")
        if _yk:
            with st.expander("🔬 Bulunamayan ürünler için pazardaki EN YAKIN kategori (neden eşleşmediğini gösterir)"):
                st.caption("Kelime uyumu 1/1 ya da 2/2 ise kategori var ama güvenlik kuralı (üst kategori uyumu) yüzünden elendi. 0 ya da 1/3 gibiyse bu ürünün kategorisi pazarın listesinde yok / adı çok farklı.")
                st.dataframe(pd.DataFrame(_yk), hide_index=True)
        if sonuc.empty:
            return
        st.markdown("**Kontrol için rastgele örnekler** (başlık → bulunan kategori):")
        st.dataframe(sonuc.sample(min(40, len(sonuc)), random_state=1)[["baslik", "yol", "id"]].rename(
            columns={"baslik": "Ürün başlığı", "yol": "Bulunan kategori", "id": "ID"}), hide_index=True)
        st.markdown("**En çok ürün giden kategoriler:**")
        st.dataframe(sonuc.groupby(["yol", "id"]).size().reset_index(name="Ürün").sort_values("Ürün", ascending=False).head(25), hide_index=True)
        onay = st.checkbox("Örnekleri kontrol ettim, doğru görünüyor", key=f"ub_onay_{pid}")
        if gen(st.button, f"💾 {len(sonuc):,} ürünün kategorisini kaydet", key=f"ub_kaydet_{pid}", disabled=not onay):
            harita = dict(urun_kat_haritasi(pid))
            harita.update(dict(zip(sonuc["barkod"], sonuc["id"])))
            urun_kat_yaz(pid, harita)
            st.session_state.pop(f"ub_sonuc_{pid}", None)
            st.session_state[f"ub_bildirim_{pid}"] = f"{len(sonuc):,} ürünün kategorisi kaydedildi (ürün bazlı toplam {len(harita):,})."
            st.rerun()
        if urun_kat_haritasi(pid) and gen(st.button, "🗑️ Ürün bazlı kategori kayıtlarını sil", key=f"ub_sil_{pid}"):
            urun_kat_yaz(pid, {})
            st.rerun()


def oto_esleme(pid, pa, adet, mevcut):
    st.markdown("**Otomatik öneri**")
    pazar_ad = {"trendruum": "Trendruum", "hb": "Hepsiburada", "idefix": "İdefix", "n11": "N11", "ptt": "PTT AVM", "pazarama": "Pazarama"}.get(pid, pid)
    st.caption(f"{pazar_ad} kategori listesini çekip tedarikçi kategorilerinize en yakın kategoriyi önerir. "
               "Hiçbir şey kendiliğinden kaydedilmez; işaretlediğiniz satırlar kaydedilir.")
    bildirim = st.session_state.pop(f"oto_bildirim_{pid}", None)
    if bildirim:
        st.success(bildirim)
    tek_tus = gen(st.button, "⚡ Tek tuş: hepsini bul, yüksek güvenlileri kaydet", key=f"oto_tek_{pid}", type="primary")
    if gen(st.button, "Önerileri hazırla (önce ben bakayım)", key=f"oto_hazirla_{pid}") or tek_tus:
        try:
            with st.spinner("Kategori listesi alınıyor..."):
                dugumler = {"trendruum": trendruum_agac_yukle, "hb": hb_oto_dugumler, "idefix": idefix_oto_dugumler, "n11": n11_oto_dugumler, "ptt": ptt_oto_dugumler, "pazarama": pazarama_oto_dugumler}[pid](ayarlar)
            satirlar = []
            for k in adet.index:
                if mevcut.get(k):
                    continue
                i, y, g = kategori_oner(k, dugumler)
                satirlar.append({"Onayla": g == "yuksek", "Tedarikçi kategorisi": k, "Ürün": int(adet[k]),
                                 "Önerilen kategori": y, "Güven": {"yuksek": "Yüksek", "orta": "Orta", "dusuk": "Düşük"}.get(g, "Yok"),
                                 "ID": i})
            if tek_tus:
                yeni_esl = dict(mevcut)
                kayit = 0
                for r in satirlar:
                    if r["Güven"] == "Yüksek" and str(r["ID"]).strip():
                        yeni_esl[str(r["Tedarikçi kategorisi"])] = str(r["ID"])
                        kayit += 1
                pa["kategori_eslesme"] = yeni_esl
                ayar_yaz(ayarlar)
                satirlar = [r for r in satirlar if not (r["Güven"] == "Yüksek" and str(r["ID"]).strip())]
                for r in satirlar:
                    r["Onayla"] = False
                st.session_state[f"oto_bildirim_{pid}"] = (
                    f"{kayit} kategori otomatik eşleştirildi ve kaydedildi. {len(satirlar)} kategori için güveni düşük "
                    "öneri aşağıda; kontrol edip işaretleyin. Büyük kategorileri tabloda mutlaka gözden geçirin.")
                st.session_state[f"oneri_{pid}"] = satirlar
                st.rerun()
            st.session_state[f"oneri_{pid}"] = satirlar
        except Exception as e:
            st.session_state[f"oneri_{pid}"] = None
            st.error(f"Hata: {e}")
    sat = st.session_state.get(f"oneri_{pid}")
    if not sat:
        return
    d = pd.DataFrame(sat).head(300)
    st.caption(f"{len(sat)} eşleşmemiş kategori için öneri hazır. 'Yüksek' güvenliler işaretli geldi; 'Orta/Düşük' olanları kendiniz kontrol edip işaretleyin.")
    sv = f"oto_surum_{pid}"
    b1, b2, b3 = st.columns(3)
    toplu = None
    if gen(b1.button, "☑️ Tümünü işaretle", key=f"oto_tum_{pid}"):
        toplu = "tum"
    if gen(b2.button, "☑️ Orta ve yükseği işaretle", key=f"oto_orta_{pid}"):
        toplu = "orta"
    if gen(b3.button, "⬜ Hiçbirini işaretleme", key=f"oto_hic_{pid}"):
        toplu = "hic"
    if toplu:
        for r in sat:
            var = bool(str(r.get("ID", "")).strip())  # önerisi olmayan satır işaretlenmez
            r["Onayla"] = var and (toplu == "tum" or (toplu == "orta" and r.get("Güven") in ("Yüksek", "Orta")))
        st.session_state[sv] = st.session_state.get(sv, 0) + 1
        st.rerun()
    st.caption("Tablodaki kutulara bakmadan doğrudan kaydetmek için (ID'si olan tüm önerileri, 300 satırla sınırlı kalmadan kaydeder):")
    k1, k2 = st.columns(2)
    dogrudan = None
    if gen(k1.button, "💾 Orta + yüksek güvenlileri HEMEN kaydet", key=f"oto_hk_orta_{pid}"):
        dogrudan = ("Yüksek", "Orta")
    if gen(k2.button, "💾 TÜMÜNÜ (düşük dahil) HEMEN kaydet", key=f"oto_hk_tum_{pid}"):
        dogrudan = ("Yüksek", "Orta", "Düşük")
    if dogrudan:
        yeni_d = dict(mevcut)
        n_d = 0
        kayd = set()
        for r in sat:
            if r.get("Güven") in dogrudan and str(r.get("ID", "")).strip():
                yeni_d[str(r["Tedarikçi kategorisi"])] = str(r["ID"]).strip()
                kayd.add(str(r["Tedarikçi kategorisi"]))
                n_d += 1
        pa["kategori_eslesme"] = yeni_d
        ayar_yaz(ayarlar)
        st.session_state[f"oneri_{pid}"] = None
        st.session_state[f"oto_bildirim_{pid}"] = f"{n_d} kategori eşleştirmesi kaydedildi (toplam {len(yeni_d)})." + oto_kalan_ozeti(sat, kayd)
        st.rerun()
    duz = st.data_editor(d, hide_index=True, key=f"oto_{pid}_{len(d)}_{st.session_state.get(sv, 0)}",
                         disabled=["Tedarikçi kategorisi", "Ürün", "Önerilen kategori", "Güven", "ID"])
    if gen(st.button, "İşaretlenenleri kaydet", key=f"oto_kaydet_{pid}"):
        yeni = dict(mevcut)
        n = 0
        kayd = set()
        for _, r in duz.iterrows():
            if r["Onayla"] and str(r["ID"]).strip():
                yeni[str(r["Tedarikçi kategorisi"])] = str(r["ID"])
                kayd.add(str(r["Tedarikçi kategorisi"]))
                n += 1
        pa["kategori_eslesme"] = yeni
        ayar_yaz(ayarlar)
        st.session_state[f"oneri_{pid}"] = None
        st.session_state[f"oto_bildirim_{pid}"] = f"{n} kategori eşleştirmesi kaydedildi (toplam {len(yeni)})." + oto_kalan_ozeti(sat, kayd)
        st.rerun()
    st.divider()


_KAT_YUKLEYICI = {"trendruum": "trendruum_agac_yukle", "hb": "hb_oto_dugumler", "idefix": "idefix_oto_dugumler",
                  "n11": "n11_oto_dugumler", "ptt": "ptt_oto_dugumler", "pazarama": "pazarama_oto_dugumler"}


def kategori_tek_tus(pid):
    """Bir pazar için kategorileri baştan, sıkı kuralla düzeltir. Dönüş: özet sözlüğü.
    1) Şüpheli kayıtlı eşleştirmeleri (tedarikçi kategorisi ve ürün bazlı) siler.
    2) Eşleşmemiş tedarikçi kategorilerini YALNIZCA sıkı uyumla eşler.
    3) Hâlâ kategorisiz ürünleri başlığına bakarak ürün bazlı eşler (sıkı mod).
    Bulunamayanlar gönderilmez (yanlış kategoriye ürün gitmez)."""
    pa = pa_al(ayarlar, pid)
    dug = globals()[_KAT_YUKLEYICI[pid]](ayarlar)
    on = baglam_onhazirla(dug)
    idx = {str(d["ID"]): j for j, d in enumerate(dug)}
    d_ = urunleri_oku()
    ozet = {"silinen_k": 0, "silinen_u": 0, "yeni_k": 0, "yeni_u": 0, "bulunamayan": 0, "toplam_kategorisiz": 0}
    _agac_tam = True  # PTT ağacı dal dal taranır; eksik ağaçla 'ağaçta yok' diye eşleşme SİLİNMEZ
    if pid == "ptt":
        _dur = st.session_state.get("ptt_tarama_durum") or {}
        _agac_tam = bool(_dur.get("tamam")) and len(dug) >= 200
        ozet["agac_tam"], ozet["agac_yaprak"], ozet["agac_kalan"] = _agac_tam, len(dug), len(_dur.get("kuyruk") or [])
    if d_.empty:
        return ozet
    ana = d_["kategori"].fillna("").astype(str).map(lambda k: k.split(">>>")[0].strip())
    adet = ana[ana != ""].value_counts()
    # 1) şüpheli kayıtlar
    _amb = cinsiyet_belirsizligi(dug)
    _cins_map = kat_cinsiyet_haritasi()
    esl = dict(pa.get("kategori_eslesme") or {})
    for ted, cid in list(esl.items()):
        j = idx.get(str(cid))
        if j is None:  # pazarın güncel ağacında (satışa açık uç kategoriler) artık yok → eski/geçersiz ID, sil
            if len(dug) > 100 and _agac_tam:
                esl.pop(ted)
                ozet["silinen_k"] += 1
            continue
        if ">>>" in ted:
            if (not ted_kat_makul(ted, dug[j], _amb)) or tr_norm(ted.split(">>>")[0].strip()) in _cins_map:  # alt yol eşleşmesi de ürün tipi/cinsiyet kuralından geçmeli
                esl.pop(ted)
                ozet["silinen_k"] += 1
            continue
        if not (ptt_kategori_uyumu(ted, dug[j]["yol"]) and baglam_uygun(on[j], _kat_kelimeler(ted)) and ted_kat_makul(ted, dug[j], _amb)):
            esl.pop(ted)
            ozet["silinen_k"] += 1
        elif tr_norm(ted.strip()) in _cins_map:  # cinsiyeti elle verilen kategori: ürün bazlı (cinsiyetli) eşleşir
            esl.pop(ted)
            ozet["silinen_k"] += 1
    ukh = dict(urun_kat_haritasi(pid) or {})
    if ukh:
        bil = d_.drop_duplicates("barkod").copy()
        bil["barkod"] = bil["barkod"].astype(str)
        bil = bil.set_index("barkod")
        for b_, cid in list(ukh.items()):
            j = idx.get(str(cid))
            if j is None:
                if len(dug) > 100 and _agac_tam:  # güncel ağaçta olmayan ID: geçersiz
                    ukh.pop(b_)
                    ozet["silinen_u"] += 1
                continue
            if b_ not in bil.index:
                continue
            T = urun_belirtec(str(bil.at[b_, "urun_adi"]), str(bil.at[b_, "kategori"]))
            if not urun_kat_uygun_mu(dug[j], on[j], T, str(bil.at[b_, "urun_adi"]), str(bil.at[b_, "kategori"])):
                ukh.pop(b_)
                ozet["silinen_u"] += 1
    # 2) eşleşmemiş tedarikçi kategorileri: yalnızca sıkı uyum
    for k in adet.index:
        if esl.get(k) or tr_norm(str(k).strip()) in _cins_map:
            continue
        i_, y_, g_ = kategori_oner(k, dug)
        j = idx.get(str(i_))
        if i_ and g_ == "yuksek" and j is not None and ptt_kategori_uyumu(k, dug[j]["yol"]) and baglam_uygun(on[j], _kat_kelimeler(k)) and ted_kat_makul(k, dug[j], _amb):
            esl[k] = str(i_)
            ozet["yeni_k"] += 1
    # 2b) ALT KATEGORİ YOLLARI: tedarikçinin her tam kategori yolu (ör. 'ELEKTRONİK>>>Cep Telefonu>>>Oto Aksesuarları') için tek karar
    yollar = Counter(yol_anahtari(k) for k in d_["kategori"].fillna("").astype(str) if k.count(">>>") >= 1)
    yeni_yol = [y for y in yollar if y and y not in esl and tr_norm(y.split(">>>")[0].strip()) not in _cins_map]
    if yeni_yol:
        pdf = pd.DataFrame({"barkod": yeni_yol, "urun_adi": [y.replace(">>>", " ") for y in yeni_yol], "kategori": ""})
        sy = urun_basligi_kategori_bul(pdf, dug)
        for b_, cid in zip(sy["barkod"], sy["id"]):
            _jy = idx.get(str(cid))
            if _jy is None or not ted_kat_makul(str(b_), dug[_jy], _amb):
                continue
            esl[str(b_)] = str(cid)
            ozet["yeni_k"] += 1
    pa["kategori_eslesme"] = esl
    urun_kat_yaz(pid, ukh)
    ayar_yaz(ayarlar)
    # 3) kategorisiz ürünler: başlığa göre
    _AGAC_ONB[pid] = (time.time(), (dug, on, idx))  # taze ağacı önbelleğe koy
    _UA_ONB["t"] = 0
    s_ = d_[d_["stok"] > 0].drop_duplicates("barkod")
    bos = s_[[not kat_sec(pa, ayarlar, k_, pid, b_) for k_, b_ in zip(s_["kategori"], s_["barkod"])]]
    ozet["toplam_kategorisiz"] = len(bos)
    _kayitli = s_[s_["barkod"].astype(str).isin(set(str(x) for x in ukh))]  # kayıtlı ürün-bazlı eşleşmeler de yeni kurallarla yeniden hesaplanır
    bos = pd.concat([bos, _kayitli]).drop_duplicates("barkod")
    if len(bos):
        sonuc = urun_basligi_kategori_bul(bos, dug)
        _bulundu = set(sonuc["barkod"].astype(str))
        for _b in _kayitli["barkod"].astype(str):  # yeni kurallarla artık bulunamayan eski kayıt (ör. 'Babet Çorap' → Babet ayakkabı) silinir
            if _b not in _bulundu and _b in ukh:
                ukh.pop(_b)
                ozet["silinen_u"] += 1
        if len(sonuc):
            ukh.update(dict(zip(sonuc["barkod"], sonuc["id"])))
        urun_kat_yaz(pid, ukh)
        ozet["yeni_u"] = len(sonuc)
        ozet["bulunamayan"] = len(bos) - len(sonuc)
    # 4) sonuç: stoklu ürünlerden kategorisi doğrulanamayanlar (gönderilmez) ve örnekleri
    _UA_ONB["t"] = 0
    ornek, elenen = [], 0
    ukh_ = urun_kat_haritasi(pid)
    _gk = {}  # stoklu ve GÖNDERİLEMEYEN ürünler: tedarikçi ana kategorisine göre {kat: [toplam, elenen, [örnek başlıklar]]}
    _toplam_stoklu = 0
    for k_, b_, a_ in zip(s_["kategori"], s_["barkod"], s_["urun_adi"]):
        _toplam_stoklu += 1
        if kat_sec(pa, ayarlar, k_, pid, b_):
            continue
        _kk = str(k_).split(">>>")[0].strip() or "(kategorisiz)"
        _g = _gk.setdefault(_kk, [0, 0, [], ""])
        _g[0] += 1
        if len(_g[2]) < 3:
            _g[2].append(str(a_)[:60])
        _cid0 = kategori_id(pa, ayarlar, k_, pid) or ukh_.get(str(b_))
        if _cid0:
            _g[1] += 1
            elenen += 1
            if not _g[3]:
                _j0 = idx.get(str(_cid0))
                _g[3] = (str(dug[_j0]["yol"])[-70:] if _j0 is not None else str(_cid0)) + " ← " + str(a_)[:40]
            if len(ornek) < 60:
                cid = kategori_id(pa, ayarlar, k_, pid) or ukh_.get(str(b_))
                j = idx.get(str(cid))
                ornek.append({"Ürün": str(a_)[:80], "Atanmış kategori": dug[j]["yol"][-80:] if j is not None else str(cid)})
    ozet["elenen"] = elenen
    ozet["stoklu"] = _toplam_stoklu
    st.session_state[f"gonderilemeyen_{pid}"] = [
        {"Tedarikçi kategorisi": k, "Gönderilemeyen ürün": v[0], "Güvenlik kapısı eledi": v[1], "Bulunamayan": v[0] - v[1], "Elenenin atandığı kategori ← ürün": v[3], "Örnek ürünler": " | ".join(v[2])}
        for k, v in sorted(_gk.items(), key=lambda kv: -kv[1][0])[:40]]
    st.session_state[f"dogrula_ornek_{pid}"] = ornek
    return ozet


def yanlis_kategori_bul(ayar, pid):
    """Pazara daha önce gönderilmiş (pazar_durum 'ok') ama şu an gönderim kapısından GEÇEMEYEN (kategori verilmeyen) ürünler."""
    if pazar_agac(pid) is None:
        raise RuntimeError("Pazar kategori ağacı alınamadı; güvenli karar verilemez. Biraz sonra tekrar deneyin.")
    pa = pa_al(ayar, pid)
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
    with closing(baglan()) as c:
        gonderilen = {str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM pazar_durum WHERE pazar = ? AND durum = 'ok'", (pid,))}
    gonderilen = set(gonderilmis_barkodlar(ayar, pid))
    d_ = urunleri_oku()
    d_ = d_[d_["barkod"].astype(str).isin(gonderilen)]
    sat = []
    for b_, ad_, kat_ in zip(d_["barkod"].astype(str), d_["urun_adi"].astype(str), d_["kategori"].fillna("").astype(str)):
        if not str(kat_sec(pa, ayar, kat_, pid, b_) or "").strip():
            sat.append({"Barkod": b_, "Ürün": ad_[:110], "Tedarikçi kategorisi": kat_[:60]})
    return pd.DataFrame(sat, columns=["Barkod", "Ürün", "Tedarikçi kategorisi"])


def gonderilmis_barkodlar(ayar, pid):
    """Bu pazara 'ok' olarak gönderilmiş ürünlerin PANEL barkodları (HB ön eki atılır)."""
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
    with closing(baglan()) as c:
        g = {str(r[0]) for r in c.execute("SELECT DISTINCT barkod FROM pazar_durum WHERE pazar = ? AND durum = 'ok'", (pid,))}
    liste = {(k[len(onek):] if (onek and k.startswith(onek)) else k) for k in g}
    try:  # başka entegratörün yönettiği ('dokunma' listesindeki) tedarikçilerin ürünlerine DOKUNMA (ör. Metentegre'deki Colezium)
        hrc = {str(x) for x in ((ayar.get("pazar_ted_haric") or {}).get(pid) or [])}
        if hrc:
            d_ = urunleri_oku()
            yasak = set(d_.loc[d_["tedarikci"].astype(str).isin(hrc), "barkod"].astype(str))
            liste -= yasak
    except Exception:
        pass
    return sorted(liste)


def pazar_excel_yetim_bul(ayar, pid, dosya):
    """Pazar yerinin 'Excel ile indir' dosyasından: pazarda STOKLU görünen ama sistemimizde stoklu olmayan ürünleri bulur.
    'dokunma' listesindeki tedarikçilerin ürünleri (Metentegre vb.) asla yetim sayılmaz. Dönüş: (DataFrame, kolon_adi_kod, kolon_adi_stok)."""
    import zipfile
    ad = str(getattr(dosya, "name", "")).lower()
    if ad.endswith(".zip"):  # N11 dışa aktarımı .zip olarak gelebilir: içindeki ilk xlsx/csv alınır
        z = zipfile.ZipFile(dosya)
        ic = [n for n in z.namelist() if n.lower().endswith((".xlsx", ".xlsm", ".csv", ".txt")) and not n.startswith("__MACOSX")]
        if not ic:
            raise ValueError("Zip içinde .xlsx/.csv dosyası bulunamadı: " + ", ".join(z.namelist()[:5]))
        import io as _io
        dosya = _io.BytesIO(z.read(ic[0]))
        ad = ic[0].lower()
    if ad.endswith((".csv", ".txt")):
        raw = pd.read_csv(dosya, dtype=str, sep=None, engine="python", encoding="utf-8-sig")
    else:
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError("Excel okumak için 'openpyxl' paketi gerekli: GitHub'daki requirements.txt dosyasına 'openpyxl' satırını ekleyin, uygulama yenilenince tekrar deneyin.")
        wb = openpyxl.load_workbook(dosya, read_only=True, data_only=True)  # satır satır okur: 40 bin ürünlük dosya belleği doldurmaz
        baslik, satir_it = None, iter(())
        _kodlar_ = ("stokkodu", "stockcode", "saticistokkodu", "merchantsku", "sku", "barkod", "barcode")
        for ws in wb.worksheets:  # birden çok sayfa varsa stok kodu sütunu olan sayfayı seç
            try:
                ws.reset_dimensions()  # N11 dosyalarında boyut bilgisi bozuk olabilir (yalnızca ilk satır okunur); tüm satırları oku
            except Exception:
                pass
            it = ws.iter_rows(values_only=True)
            for _n, ilk in enumerate(it):
                if _n > 15:
                    break
                if ilk and any(str(x or "").strip() for x in ilk):
                    cand = [str(x or "").strip() for x in ilk]
                    if any(tr_norm(c).replace(" ", "") in _kodlar_ for c in cand):
                        baslik, satir_it = cand, it
                        break
            if baslik:
                break
        if not baslik:
            raise ValueError("Excel'de 'Stok Kodu' / 'Barkod' başlığı bulunamadı (ilk 15 satıra bakıldı).")
        _ad = lambda x: tr_norm(x).replace(" ", "")
        _kod_ad = ["stokkodu", "stockcode", "saticistokkodu", "merchantsku", "sku", "barkod", "barcode"]
        _stok_ad = ["stok", "stokadedi", "stokmiktari", "adet", "miktar", "quantity", "mevcutstok"]
        def _ix(adlar):
            for a_ in adlar:
                for i, c in enumerate(baslik):
                    if _ad(c) == a_:
                        return i
            for a_ in adlar:
                for i, c in enumerate(baslik):
                    if a_ in _ad(c):
                        return i
            return None
        ik, isk = _ix(_kod_ad), _ix(_stok_ad)
        if ik is None:
            raise ValueError("Dosyada 'Stok Kodu' / 'Barkod' sütunu bulunamadı. Sütunlar: " + ", ".join(baslik[:15]))
        kayit = []
        for r_ in satir_it:
            if not r_ or ik >= len(r_):
                continue
            kayit.append((r_[ik], r_[isk] if (isk is not None and isk < len(r_)) else None))
        wb.close()
        raw = pd.DataFrame({baslik[ik]: [("" if k is None else str(k)) for k, _ in kayit]})
        if isk is not None:
            raw[baslik[isk]] = [("0" if v is None else str(v)) for _, v in kayit]
    raw.columns = [str(c).strip() for c in raw.columns]
    def _bul(adaylar):
        for a_ in adaylar:
            for c in raw.columns:
                if tr_norm(c).replace(" ", "") == tr_norm(a_).replace(" ", ""):
                    return c
        for a_ in adaylar:
            for c in raw.columns:
                if tr_norm(a_).replace(" ", "") in tr_norm(c).replace(" ", ""):
                    return c
        return None
    kod_c = _bul(["Stok Kodu", "stockCode", "Satıcı Stok Kodu", "Merchant SKU", "SKU", "Barkod", "Barcode"])
    stok_c = _bul(["Stok", "Stok Adedi", "Stok Miktarı", "Adet", "Miktar", "Quantity", "Mevcut Stok"])
    if not kod_c:
        raise ValueError("Dosyada 'Stok Kodu' / 'Barkod' sütunu bulunamadı. Sütunlar: " + ", ".join(raw.columns[:15]))
    d_ = urunleri_oku()
    hrc = {str(x) for x in ((ayar.get("pazar_ted_haric") or {}).get(pid) or [])}
    stoklu = pd.to_numeric(d_["stok"], errors="coerce").fillna(0) > 0
    koru = d_["tedarikci"].astype(str).isin(hrc) if hrc else pd.Series(False, index=d_.index)
    bilinen = {str(b).strip() for b in d_.loc[stoklu | koru, "barkod"].astype(str)}
    uret = bool(pa_al(ayar, pid).get("gecici_barkod", True)) if pid in ("ptt", "hb", "n11", "idefix") else False
    for b in list(bilinen):  # pazarda üretilmiş barkod biçimleri de 'bilinen' sayılır
        try:
            x = sabit_barkod(b, uret)
            if x:
                bilinen.add(str(x))
        except Exception:
            pass
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
    satirlar = []
    ist = {"Dosyadaki satır": 0, "Pazarda stoklu": 0, "Sistemde stoklu (bilinen)": 0, "'dokunma' ile korunan": 0, "Sistemde hiç yok / stoksuz": 0}
    _koruk = {str(b).strip() for b in d_.loc[koru, "barkod"].astype(str)}
    _ornek = []
    for _, r in raw.iterrows():
        kod = str(r.get(kod_c) or "").strip()
        if not kod or kod.lower() == "nan":
            continue
        ist["Dosyadaki satır"] += 1
        if len(_ornek) < 5:
            _ornek.append(f"{kod} (stok {r.get(stok_c) if stok_c else '?'})")
        pst = _i(str(r.get(stok_c) or "0").replace(",", ".").split(".")[0]) if stok_c else None
        if stok_c and (pst or 0) <= 0:
            continue  # pazarda zaten stoğu yok
        ist["Pazarda stoklu"] += 1
        ham = kod[len(onek):] if (onek and kod.startswith(onek)) else kod
        if ham in bilinen or kod in bilinen:
            if ham in _koruk or kod in _koruk:
                ist["'dokunma' ile korunan"] += 1
            else:
                ist["Sistemde stoklu (bilinen)"] += 1
            continue
        ist["Sistemde hiç yok / stoksuz"] += 1
        satirlar.append({"Stok kodu": ham, "Pazardaki stok": pst if stok_c else "?"})
    ist["Örnek satırlar"] = "; ".join(_ornek)
    return pd.DataFrame(satirlar, columns=["Stok kodu", "Pazardaki stok"]), kod_c, stok_c, ist


def barkod_coz(metin):
    """Yapıştırılan barkodları (panel kodu HS… ya da pazardaki rakamlı barkod) panel barkoduna çevirir. Dönüş: (bulunan, bulunamayan)."""
    mevcut = {str(b) for b in urunleri_oku()["barkod"].astype(str)}
    bul, yok = [], []
    for ham in re.split(r"[\s,;]+", str(metin or "")):
        x = ham.strip()
        if not x:
            continue
        for a in (x, "HS" + x, x.upper()):
            if a in mevcut:
                bul.append(a)
                break
        else:
            yok.append(x)
    return sorted(set(bul)), yok


def yanlis_kategori_sifirla(ayar, pid, barkodlar, ilerleme=None, kalici=True):
    """Verilen ürünlerin stoğunu pazar yerinde 0'lar ve kalıcı 'kategori temizliği' listesine ekler (otomatik senkron stoğu geri açmaz)."""
    if pid not in GUNCELLEYICI or not pazar_bagli(ayar, pid):
        raise RuntimeError("Pazar yeri bağlı değil.")
    barkodlar = [str(b) for b in barkodlar]
    if not barkodlar:
        return 0, 0
    df = pd.DataFrame({"barkod": barkodlar, "stok": 0, "satis_fiyati": 0.0})
    ok, hata, loglar = GUNCELLEYICI[pid](ayar, df, ilerleme)
    log_yaz(PAZAR_AD.get(pid, pid), "OK" if hata == 0 else "KISMİ", f"Kategori temizliği: {len(barkodlar)} ürünün stoğu 0'landı: {ok} gönderildi, {hata} hata.")
    if ok > 0 and kalici:  # kalici=False: yalnızca stok 0 gönder; ürün sonra tedarikçide yeniden stoklanırsa otomatik senkron açabilsin
        d = dict(ayar.get("pazar_kat_sifir") or {})
        d[pid] = sorted(set(map(str, d.get(pid) or [])) | set(barkodlar))
        ayar["pazar_kat_sifir"] = d
        ayar_yaz(ayar)
    return ok, hata


def hb_listing_sil(ayar, barkodlar, ilerleme=None, en_fazla_sn=200):
    """Hepsiburada'da merchantSku ile ilanı (listing) siler: DELETE /listings/merchantid/{m}/sku/{sku}. GERİ ALINAMAZ.
    Dönüş: (silinen, hata, ilk_hata_metni, işlenen_barkodlar). Süre sınırı aşılırsa kalanları işlemez (sonra devam edilir)."""
    m = kimlik(ayar, "hb_merchant_id")
    onek = str(pa_al(ayar, "hb").get("sku_prefix", "") or "")
    h = hb_header(ayar)
    sil, hata, ilk, islenen = 0, 0, "", []
    t0 = time.time()
    for i, b in enumerate(barkodlar):
        if time.time() - t0 > en_fazla_sn:
            break
        sku = urllib.parse.quote(onek + str(b).strip(), safe="")
        r = http("DELETE", f"{HB_BASE}/listings/merchantid/{m}/sku/{sku}", headers=h, timeout=30, tries=2)
        if r.status_code in (200, 202, 204):  # 404 başarı SAYILMAZ (adres yanlış olabilir)
            sil += 1
            islenen.append(str(b))
        else:
            hata += 1
            if not ilk:
                ilk = f"HTTP {r.status_code}: {(r.text or '')[:300]}"
            if hata >= 5 and sil == 0:
                break  # ilk denemeler hep hata veriyorsa dur
        if ilerleme and i % 10 == 0:
            try:
                ilerleme(min(1.0, (i + 1) / len(barkodlar)))
            except Exception:
                pass
        time.sleep(0.15)
    log_yaz("Hepsiburada", "OK" if hata == 0 else "KISMİ", f"Toplu silme: {sil} ilan silindi, {hata} hata. {ilk}")
    return sil, hata, ilk, islenen


def onay_adaylari(pid, kat, ornek_df, dug):
    """Bir tedarikçi kategorisi için aday pazar kategorileri: (yol, ID, açıklama) listesi. Örnek ürün başlıklarının oylaması + kategori adı eşleşmesi."""
    sayac = {}
    try:
        bul = urun_basligi_kategori_bul(ornek_df.assign(kategori=kat), dug)
        for _, r in bul.iterrows():
            k = (str(r["yol"]), str(r["id"]))
            sayac[k] = sayac.get(k, 0) + 1
    except Exception:
        pass
    adaylar = [(y, i, f"{n}/{len(ornek_df)} örnek ürün başlığı buraya gidiyor") for (y, i), n in sorted(sayac.items(), key=lambda x: -x[1])[:6]]
    gorulen = {i for _, i, _ in adaylar}
    try:
        T = kat_belirtec(str(kat).split(">>>")[-1])
        if T:
            ad_ = [(len(d["son"]), d) for d in dug if d["son"] and d["son"] <= T and str(d["ID"]) not in gorulen]
            for _, d in sorted(ad_, key=lambda x: -x[0])[:4]:
                adaylar.append((str(d["yol"]), str(d["ID"]), "kategori adıyla eşleşiyor"))
    except Exception:
        pass
    return adaylar


def kat_onay_excel(pid, hazir, d_, dug, idx, oy_tum, oy):
    """Toplu kategori onayı: tüm tedarikçi kategorilerini aday önerileriyle Excel'e yazar; kullanıcı KARAR sütununu doldurup yükler."""
    with st.expander("📑 TOPLU ONAY: Excel ile (yüzlerce kategoriyi tek seferde karara bağla)", expanded=False):
        st.caption("1) Excel'i indirin. 2) KARAR sütununa yazın: 1 = Öneri 1'i onayla, 2 = Öneri 2, G = Gönderme, B = Başlığa göre, ya da doğrudan pazarın kategori ID'si. "
                   "Boş bırakılan satırlar atlanır. 3) Doldurduğunuz dosyayı yükleyin. Yalnızca KARAR dolu satırlar kaydedilir.")
        if gen(st.button, "🌳 Pazarın kategori ağacını Excel olarak hazırla (ID + tam yol)", key=f"kex_agac_{pid}"):
            import io as _io2
            _b2 = _io2.BytesIO()
            pd.DataFrame([{"ID": str(d["ID"]), "Kategori yolu": str(d["yol"])} for d in dug]).to_excel(_b2, index=False, sheet_name="Kategori ağacı")
            st.session_state[f"kex_agac_dosya_{pid}"] = _b2.getvalue()
        if st.session_state.get(f"kex_agac_dosya_{pid}"):
            st.download_button("⬇️ Kategori ağacı Excel'i", st.session_state[f"kex_agac_dosya_{pid}"], file_name=f"kategori_agaci_{pid}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"kex_agac_indir_{pid}")
        kat_say = st.number_input("En fazla kaç kategori (ürün sayısı çoktan aza)", 10, 3000, 400, 50, key=f"kex_n_{pid}")
        if gen(st.button, "📥 Excel'i hazırla", key=f"kex_hazirla_{pid}"):
            satirlar = []
            ilerle = st.progress(0.0, text="Öneriler hesaplanıyor...")
            liste = [(k, n) for k, n in hazir if k not in oy][:int(kat_say)]
            for i, (kat, n) in enumerate(liste):
                ornek = d_[d_["kategori"] == kat].drop_duplicates("urun_adi").head(12)
                try:
                    ad_ = onay_adaylari(pid, kat, ornek, dug)
                except Exception:
                    ad_ = []
                row = {"Tedarikçi kategorisi": kat, "Ürün sayısı": n, "Örnek ürünler": " | ".join(ornek["urun_adi"].astype(str).str[:60].head(3))}
                for j in range(3):
                    y, c, ac = ad_[j] if j < len(ad_) else ("", "", "")
                    row[f"Öneri {j+1} (kategori yolu)"] = y
                    row[f"Öneri {j+1} ID"] = c
                    row[f"Öneri {j+1} neden"] = ac
                row["KARAR"] = ""
                satirlar.append(row)
                if i % 10 == 0:
                    ilerle.progress((i + 1) / max(len(liste), 1), text=f"{i + 1}/{len(liste)} kategori")
            ilerle.empty()
            import io as _io
            bio = _io.BytesIO()
            pd.DataFrame(satirlar).to_excel(bio, index=False, sheet_name="Kategori onay")
            st.session_state[f"kex_dosya_{pid}"] = (bio.getvalue(), satirlar)
        _d = st.session_state.get(f"kex_dosya_{pid}")
        if _d:
            st.download_button(f"⬇️ Kategori onay Excel'i ({len(_d[1])} kategori)", _d[0], file_name=f"kategori_onay_{pid}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"kex_indir_{pid}")
        _km = st.session_state.get(f"kex_mesaj_{pid}")
        if _km:
            st.success("✅ " + _km[0])
            if _km[1]:
                st.warning(_km[1])
        yuk = st.file_uploader("Doldurulmuş Excel'i yükleyin", type=["xlsx"], key=f"kex_yukle_{pid}")
        if yuk is not None and gen(st.button, "✅ Kararları kaydet", key=f"kex_kaydet_{pid}"):
            try:
                t = pd.read_excel(yuk, dtype=str).fillna("")
            except Exception as e:
                st.error(f"Excel okunamadı: {e}")
                return
            if "Tedarikçi kategorisi" not in t.columns or "KARAR" not in t.columns:
                st.error("Beklenen sütunlar bulunamadı (Tedarikçi kategorisi, KARAR). Hazırladığımız Excel'i kullanın.")
                return
            ok_, gec_, hatali = 0, 0, []
            for _, r in t.iterrows():
                kat = str(r["Tedarikçi kategorisi"]).strip()
                k = str(r["KARAR"]).strip()
                if not kat or not k:
                    gec_ += 1
                    continue
                ku = k.upper().replace("İ", "I").replace("Ğ", "G").replace("Ş", "S").replace("Ö", "O").replace("Ü", "U").replace("Ç", "C")
                if ku in ("G", "GONDERME"):
                    deger = ""
                elif ku in ("B", "BASLIK"):
                    deger = "@baslik"
                elif ku in ("1", "2", "3"):
                    deger = str(r.get(f"Öneri {ku} ID", "") or "").strip()
                    if not deger:
                        hatali.append(f"{kat[:50]}: Öneri {ku} boş")
                        continue
                else:
                    deger = k.split(".")[0] if re.fullmatch(r"\d+\.0", k) else k
                if deger and deger != "@baslik" and deger not in idx:
                    hatali.append(f"{kat[:50]}: ID {deger} pazarda yok")
                    continue
                oy[kat] = deger
                ok_ += 1
            oy_tum[pid] = oy
            ayarlar["kat_onayli"] = oy_tum
            ayar_yaz(ayarlar)
            # mesaj rerun'da kaybolmasın diye oturuma yazılır, yenilenen sayfada gösterilir
            st.session_state[f"kex_mesaj_{pid}"] = (
                f"{ok_} kategori kaydedildi, {gec_} satır boş olduğu için atlandı, {len(hatali)} satır hatalı.",
                "Hatalı satırlar:\n" + "\n".join(hatali[:30]) if hatali else "")
            st.rerun()
        kati = st.checkbox("🔒 Katı mod: yalnızca onaylı kategorilerdeki ürünler gönderilsin (önerilir)", value=bool(ayarlar.get("kat_sadece_onayli")), key=f"kati_{pid}",
                           help="Açıkken onaylanmamış tedarikçi kategorilerinin ürünleri hiçbir pazara gitmez. Yanlış kategoriye ürün gitme riskini sıfırlar. Tüm pazarlar için geçerlidir.")
        if bool(kati) != bool(ayarlar.get("kat_sadece_onayli")):
            ayarlar["kat_sadece_onayli"] = bool(kati)
            ayar_yaz(ayarlar)
            st.rerun()


def kategori_onay_sihirbazi(pid):
    """Tedarikçi kategorilerini (ürün sayısı çoktan aza) tek tek insan onayından geçirir. Onaylanan eşleşme güvenlidir ve sıkı kontrolü atlar."""
    ag = pazar_agac(pid)
    if ag is None:
        st.error("Pazar kategori ağacı alınamadı; biraz sonra tekrar deneyin.")
        return
    dug = ag[0]
    oy_tum = dict(ayarlar.get("kat_onayli") or {})
    oy = dict(oy_tum.get(pid) or {})
    hazir = st.session_state.get(f"onay_liste_{pid}")
    if gen(st.button, "📋 Listeyi hazırla / yenile", key=f"onay_hazirla_{pid}") or hazir is None:
        d_ = urunleri_oku()
        d_ = d_[pd.to_numeric(d_["stok"], errors="coerce").fillna(0) > 0]
        hrc = {str(x) for x in ((ayarlar.get("pazar_ted_haric") or {}).get(pid) or [])}
        if hrc and "tedarikci" in d_.columns:
            d_ = d_[~d_["tedarikci"].astype(str).isin(hrc)]
        d_ = d_.assign(kategori=d_["kategori"].fillna("").astype(str))
        g = d_.groupby("kategori").size().sort_values(ascending=False)
        hazir = [(str(k), int(v)) for k, v in g.items() if str(k).strip()]
        st.session_state[f"onay_liste_{pid}"] = hazir
        st.session_state[f"onay_gec_{pid}"] = []
        st.session_state[f"onay_df_{pid}"] = d_
    d_ = st.session_state.get(f"onay_df_{pid}")
    if d_ is None:
        return
    gec = set(st.session_state.get(f"onay_gec_{pid}") or [])
    toplam_urun = sum(n for _, n in hazir) or 1
    onayli_urun = sum(n for k, n in hazir if k in oy)
    st.progress(min(1.0, onayli_urun / toplam_urun), text=f"Onaylanan kategoriler ürünlerin %{100 * onayli_urun // toplam_urun}'ini kapsıyor ({sum(1 for k, _ in hazir if k in oy)}/{len(hazir)} kategori karara bağlandı)")
    kat_onay_excel(pid, hazir, d_, dug, ag[2], oy_tum, oy)
    kalan = [(k, n) for k, n in hazir if k not in oy and k not in gec]
    if not kalan:
        st.success("Bekleyen kategori kalmadı. Şimdi TEK TUŞ ve Denetim ile sonucu görebilirsiniz.")
        return
    kat, n = kalan[0]
    _ara = st.text_input("🔎 Belirli bir tedarikçi kategorisine git (ör. Kazak, İslam, Diğer)", key=f"onay_git_{pid}")
    if _ara.strip():
        _q = [w for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(_ara)) if len(w) > 1]
        _bul = [(k_, n_) for k_, n_ in kalan if all(w in _kat_ad_norm(k_) for w in _q)][:30]
        if _bul:
            _sec = st.selectbox("Bulunan tedarikçi kategorileri", [f"{k_}  ({n_:,} ürün)" for k_, n_ in _bul], key=f"onay_git_sec_{pid}")
            kat, n = _bul[[f"{k_}  ({n_:,} ürün)" for k_, n_ in _bul].index(_sec)]
        else:
            st.warning("Bekleyen kategoriler arasında bu ad yok (daha önce karara bağlanmış olabilir).")
    st.markdown(f"### {kat}")
    st.caption(f"{n:,} stoklu ürün · sıradaki {len(kalan):,} kategoriden ilki")
    ornek = d_[d_["kategori"] == kat].drop_duplicates("urun_adi").head(40)
    st.write("**Örnek ürünler:** " + " | ".join(ornek["urun_adi"].astype(str).str[:60].head(6)))
    adaylar = onay_adaylari(pid, kat, ornek, dug)
    anah = f"{pid}_{abs(hash(kat)) % 10**8}"
    secenek = {f"{y}  —  {a}": i for y, i, a in adaylar}
    sorgu = st.text_input("Başka kategori ara (kelimeleri yazın)", key=f"onay_ara_{anah}")
    if sorgu.strip():
        q = [w for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(sorgu)) if len(w) > 1]
        bulunan = [d for d in dug if all(w in _kat_ad_norm(d["yol"]) for w in q)][:25]
        for d in bulunan:
            secenek[f"{d['yol']}  —  arama sonucu"] = str(d["ID"])
        if not bulunan:
            st.warning("Aramayla eşleşen kategori yok.")
    if secenek:
        etiket = st.radio("Bu tedarikçi kategorisi pazarda hangi kategoriye gitsin?", list(secenek.keys()), key=f"onay_sec_{anah}")
    else:
        etiket = None
        st.info("Otomatik aday bulunamadı. Yukarıdan kategori arayın ya da 'Gönderme' / 'Başlığa göre' seçeneğini kullanın.")
    c1, c2, c3, c4 = st.columns(4)

    def kaydet(deger):
        oy[kat] = deger
        oy_tum[pid] = oy
        ayarlar["kat_onayli"] = oy_tum
        ayar_yaz(ayarlar)
        st.rerun()
    if c1.button("✅ Onayla", key=f"onay_ok_{anah}", disabled=etiket is None, use_container_width=True):
        kaydet(secenek[etiket])
    if c2.button("🚫 Gönderme", key=f"onay_atla_{anah}", use_container_width=True, help="Bu tedarikçi kategorisindeki ürünler bu pazara gitmesin"):
        kaydet("")
    if c3.button("🔤 Başlığa göre", key=f"onay_bas_{anah}", use_container_width=True, help="Karışık bir kategori ('Diğer' gibi): her ürün başlığına göre ayrı karar versin (sıkı kontrol)"):
        kaydet("@baslik")
    if c4.button("⏭️ Şimdilik geç", key=f"onay_gec_btn_{anah}", use_container_width=True):
        st.session_state[f"onay_gec_{pid}"] = list(gec | {kat})
        st.rerun()
    if oy:
        with st.expander(f"Onaylanan kararlar ({len(oy)})"):
            st.dataframe(pd.DataFrame([{"Tedarikçi kategorisi": k[:70], "Karar": ("Gönderme" if not v else ("Başlığa göre" if v == "@baslik" else v))} for k, v in list(oy.items())[-200:]]), hide_index=True, use_container_width=True)
            _qa = st.text_input("🔎 Karar listesinde ara (ör. Kazak)", key=f"onay_kara_ara_{pid}")
            _ks = [k for k in oy if all(w in _kat_ad_norm(k) for w in [w for w in re.findall(r"[a-z0-9]+", _kat_ad_norm(_qa)) if len(w) > 1])] if _qa.strip() else []
            if _qa.strip():
                if not _ks:
                    st.info("Karar verilmiş kategoriler arasında bu ad yok.")
                for _k in _ks[:20]:
                    _v = oy[_k]
                    st.write(f"**{_k[:80]}** → {'Gönderme' if not _v else ('Başlığa göre' if _v == '@baslik' else _v)}")
                _gs = st.multiselect("Kararı silinecek kategoriler (listeye yeniden gelir)", _ks[:20], key=f"onay_kara_sec_{pid}")
                if _gs and gen(st.button, f"↩️ {len(_gs)} kararı sil", key=f"onay_kara_sil_{pid}"):
                    for _k in _gs:
                        oy.pop(_k, None)
                    oy_tum[pid] = oy
                    ayarlar["kat_onayli"] = oy_tum
                    ayar_yaz(ayarlar)
                    st.rerun()
            if st.checkbox("Tüm onayları sil", key=f"onay_sil_ok_{pid}") and gen(st.button, "🗑️ Sil", key=f"onay_sil_{pid}"):
                oy_tum[pid] = {}
                ayarlar["kat_onayli"] = oy_tum
                ayar_yaz(ayarlar)
                st.rerun()


def kategori_denetim(pid):
    """GÖNDERİLECEK kategorilerin denetimi: stoklu her ürün için şu an gönderim kapısından geçen kategoriyi bulur, kategori tam yoluna göre gruplar.
    Başlıkla kategori yolu arasında hiç ortak kelime yoksa 'şüpheli' diye işaretler. Dönüş: (tablo DataFrame, şüpheli ürün listesi DataFrame, gönderilemeyen sayısı)."""
    pa = pa_al(ayarlar, pid)
    ag = pazar_agac(pid)
    if ag is None:
        raise RuntimeError("Pazar kategori ağacı alınamadı.")
    dug, on, idx = ag
    d_ = urunleri_oku()
    d_ = d_[pd.to_numeric(d_["stok"], errors="coerce").fillna(0) > 0]
    gruplar, supheli, yok = {}, [], 0
    _sk = {}  # (tedarikçi kategorisi, gideceği kategori) → şüpheli ürün sayısı
    _ted = d_["tedarikci"].astype(str) if "tedarikci" in d_.columns else pd.Series([""] * len(d_), index=d_.index)
    _haric = {str(x) for x in ((ayarlar.get("pazar_ted_haric") or {}).get(pid) or [])}
    _ozet = {}  # tedarikçi → [gidecek, gidemeyecek]
    for b_, ad_, kat_, ted_ in zip(d_["barkod"].astype(str), d_["urun_adi"].astype(str), d_["kategori"].fillna("").astype(str), _ted):
        if ted_ in _haric:  # 'dokunma' listesindeki (başka entegratörün yönettiği) tedarikçiler bu denetime girmez
            continue
        cid = str(kat_sec(pa, ayarlar, kat_, pid, b_) or "").strip()
        j = idx.get(cid) if cid else None
        _o = _ozet.setdefault(ted_ or "?", [0, 0])
        if j is None:
            yok += 1
            _o[1] += 1
            continue
        _o[0] += 1
        yol = str(dug[j]["yol"])
        T = kat_belirtec(ad_)
        Y = kat_belirtec(" ".join(yol.split(">")[-3:])) - GENEL_UST_KELIME - CINSIYET_KELIME
        sup = not (T & Y)
        if sup:
            _sk[(kat_, yol)] = _sk.get((kat_, yol), 0) + 1
        g = gruplar.setdefault(yol, {"Kategori (tam yol)": yol, "Ürün": 0, "Şüpheli": 0, "Örnek ürünler": []})
        g["Ürün"] += 1
        if sup:
            g["Şüpheli"] += 1
            if len(supheli) < 3000:
                supheli.append({"Ürün": ad_[:110], "Barkod": b_, "Gideceği kategori": yol[-90:], "Tedarikçi kategorisi": kat_[:50]})
        if len(g["Örnek ürünler"]) < 3:
            g["Örnek ürünler"].append(ad_[:55])
    satir = []
    for g in gruplar.values():
        g = dict(g)
        g["Örnek ürünler"] = " | ".join(g["Örnek ürünler"])
        satir.append(g)
    tablo = pd.DataFrame(satir, columns=["Kategori (tam yol)", "Ürün", "Şüpheli", "Örnek ürünler"])
    if len(tablo):
        tablo = tablo.sort_values(["Şüpheli", "Ürün"], ascending=False)
    _ot = pd.DataFrame([{"Tedarikçi": k, "Gidecek ürün": v[0], "Gönderilemeyen": v[1]} for k, v in _ozet.items()], columns=["Tedarikçi", "Gidecek ürün", "Gönderilemeyen"])
    st.session_state[f"denetim_sk_{pid}"] = pd.DataFrame([{"Tedarikçi kategorisi": k[0], "Şüpheli ürün": n, "Gideceği kategori": k[1], "Onaylı mı": "evet" if k[0] in ((ayarlar.get("kat_onayli") or {}).get(pid) or {}) else "hayır"}
                                                          for k, n in sorted(_sk.items(), key=lambda x: -x[1])[:150]], columns=["Tedarikçi kategorisi", "Şüpheli ürün", "Gideceği kategori", "Onaylı mı"])
    st.session_state[f"denetim_ted_{pid}"] = _ot.sort_values("Gidecek ürün", ascending=False) if len(_ot) else _ot
    return tablo, pd.DataFrame(supheli, columns=["Ürün", "Barkod", "Gideceği kategori", "Tedarikçi kategorisi"]), yok


def kategori_tani(pid, barkod):
    """Bir ürünün bu pazara hangi kategoriyle, NEDEN gideceğini adım adım açıklar."""
    pa = pa_al(ayarlar, pid)
    d_ = urunleri_oku()
    q = str(barkod).strip()
    r = d_[d_["barkod"].astype(str) == q]
    if r.empty:  # panel kodu 'HS7858928138' iken pazar yerindeki barkod '7858928138' ya da üretilmiş '869…' olabilir
        r = d_[d_["barkod"].astype(str).str.upper().isin([q.upper(), "HS" + q])]
    if r.empty and q.isdigit():
        r = d_[d_["barkod"].astype(str).str.endswith(q)]
    if r.empty and q.isdigit():
        merchant = kimlik(ayarlar, "hb_merchant_id")
        uret_ = pa_al(ayarlar, "hb")
        hb_b = d_["barkod"].astype(str).map(lambda k: hb_barkod(k, uret_, merchant, True) or "")
        r = d_[hb_b == q]
        if r.empty:
            gb = d_["barkod"].astype(str).map(lambda k: sabit_barkod(k, True) or "")
            r = d_[gb == q]
    if r.empty:
        r = d_[d_["urun_adi"].astype(str).str.contains(q, case=False, regex=False)].head(1)
    if r.empty:
        return ["Bu barkod/ad sistemde bulunamadı."]
    r = r.iloc[0]
    kat = str(r["kategori"] or "")
    b_ = str(r["barkod"])
    out = [f"Ürün: {r['urun_adi']}", f"Barkod: {b_}", f"Tedarikçi kategorisi (tam yol): {kat or '—'}"]
    em = pa.get("kategori_eslesme") or {}
    p = [x.strip() for x in kat.split(">>>") if x.strip()]
    bulunan = None
    for n in range(len(p), 0, -1):
        k = ">>>".join(p[:n])
        if em.get(k):
            bulunan = (k, em[k])
            break
    out.append(f"Tedarikçi-kategori eşleşmesi: {bulunan[0]} → ID {bulunan[1]}" if bulunan else "Tedarikçi-kategori eşleşmesi: YOK")
    u = urun_kat_haritasi(pid).get(b_)
    out.append(f"Başlığa göre ürün-bazlı eşleşme: ID {u}" if u else "Başlığa göre ürün-bazlı eşleşme: YOK")
    v_ = str(kategori_id(pa, ayarlar, kat, pid) or "")
    ad_t = str(r["urun_adi"])
    for etiket, cid in (("Ürün-bazlı (başlıktan)", u), ("Tedarikçi-kategori", v_)):
        if cid:
            d_k = kat_dogru(pid, cid, ad_t, kat)
            _ag = pazar_agac(pid)
            _yok = bool(_ag) and str(cid) not in _ag[2]
            out.append(f"Canlı doğrulama — {etiket} ID {cid}: " + ("UYUYOR" if d_k else ("DOĞRULANAMADI (ağaç alınamadı)" if d_k is None else
                       ("UYMUYOR: bu ID pazarın güncel ağacında YOK (eski/geçersiz kayıt; 🪄 TEK TUŞ siler ve yenisini bulur)" if _yok else "UYMUYOR (kullanılmaz)"))))
    son = kat_sec(pa, ayarlar, kat, pid, b_)
    ad = ""
    if son:
        try:
            for d in globals()[_KAT_YUKLEYICI[pid]](ayarlar):
                if str(d["ID"]) == str(son):
                    ad = d["yol"]
                    break
        except Exception:
            pass
    try:  # panelde bu ürün için kayıtlı açıklama / ek görsel (pazara giden içeriğin kaynağı)
        _ac = aciklamalari_getir([r.get("barkod")]).get(str(r.get("barkod")), "")
        _gz = ek_gorselleri_getir([r.get("barkod")]).get(str(r.get("barkod")), "")
        out.append(f"İÇERİK: tedarikçi={r.get('tedarikci')} | kayıtlı açıklama: {len(_ac)} karakter {'(YOK → pazara ürün adı gider; tedarikçiyi senkronlayın)' if len(_ac) < 10 else ''} | ek görsel: {len([u for u in _gz.split('|') if u])} adet")
    except Exception as e:
        out.append(f"İçerik bilgisi okunamadı: {e}")
    out.append(f"GİDECEĞİ KATEGORİ: {son or 'YOK (gönderilmeyecek)'} {('— ' + ad) if ad else ''}")
    if not son and pid in _KAT_YUKLEYICI:
        try:
            out.append(f"Stok: {r.get('stok')} (tek tuş yalnızca stoğu 0'dan büyük ürünleri tarar)")
            dug_ = globals()[_KAT_YUKLEYICI[pid]](ayarlar)
            out.append(f"Pazar kategori ağacı: {len(dug_):,} uç kategori yüklü.")
            on_ = baglam_onhazirla(dug_)
            T_ = urun_belirtec(ad_t, kat)
            kel_ = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(ad_t))) | set(re.findall(r"[a-z0-9]+", _kat_ad_norm(kat.split(">>>")[-1])))
            sonkel = _kat_ad_norm(p[-1]) if p else ""
            adaylar = [(j, d) for j, d in enumerate(dug_) if sonkel and sonkel in _kat_ad_norm(str(d["yol"]).split(">")[-1])]
            out.append(f"Adında '{sonkel}' geçen pazar kategorisi: {len(adaylar)} adet. İlk 8'i ve neden olmadığı:")
            for j, d in adaylar[:8]:
                out.append(f"   – {d['yol'][-80:]} | adı⊆başlık: {d['son'] <= T_} | bağlam: {baglam_uygun(on_[j], T_)} | nadir: {bool(on_[j][3])} | "
                           f"tip kuralı: {tip_kurali_uygun(d, T_, kel_)} | cinsiyet: {_cinsiyet_kumesi(d['tum'])}")
            # Stoksuz ürün TEK TUŞ'ta taranmaz; bu ürün stoklu olsaydı başlığa göre nereye giderdi?
            try:
                _cn = urun_basligi_kategori_bul(pd.DataFrame([{"barkod": b_, "urun_adi": ad_t, "kategori": kat}]), dug_)
                if _cn is not None and len(_cn):
                    _y = str(_cn.iloc[0].get("yol") or "")
                    out.append("Başlığa göre CANLI hesap (stoksuz da olsa): " + (f"ID {_cn.iloc[0].get('id')} — {_y}" if _y else "kategori BULUNAMADI"))
                else:
                    out.append("Başlığa göre CANLI hesap (stoksuz da olsa): kategori BULUNAMADI")
                # başlıktaki ürün tipine en yakın pazar kategorileri (kelime örtüşmesi)
                _kt = set(re.findall(r"[a-z0-9]+", _kat_ad_norm(ad_t)))
                _yak = sorted(((len(_kt & set(re.findall(r"[a-z0-9]+", _kat_ad_norm(str(d["yol"]).split(">")[-1])))), d["yol"]) for d in dug_), key=lambda x: -x[0])[:5]
                out.append("Başlığa kelime olarak en yakın 5 pazar kategorisi: " + " || ".join(f"{y[-60:]} ({n})" for n, y in _yak if n))
            except Exception as e2:
                out.append(f"Canlı hesap alınamadı: {e2}")
        except Exception as e:
            out.append(f"Ayrıntılı teşhis alınamadı: {e}")
    if pid == "hb" and son:
        try:
            kod_, j_, ham_ = hb_kategori_sema(ayarlar, son)
            out.append(f"HB kategori özellik şeması (kategori {son}): HTTP {kod_}")
            veri_ = j_.get("data", j_) if isinstance(j_, dict) else None
            if isinstance(veri_, dict):
                for g_ in ("baseAttributes", "attributes", "variantAttributes"):
                    for it_ in (veri_.get(g_) or []):
                        if isinstance(it_, dict):
                            out.append(f"   [{g_}] {it_.get('name')} (id {it_.get('id')}) zorunlu={it_.get('mandatory')} çokDeğerli={it_.get('multiValue')} tip={it_.get('type')}")
            else:
                out.append("   Yanıt: " + str(ham_)[:400])
        except Exception as e:
            out.append(f"HB şeması alınamadı: {e}")
    if pid == "hb":
        try:
            liste, atl = hb_urun_listesi(pd.DataFrame([r]), ayarlar)
            if liste:
                u = liste[0]
                out.append("Hepsiburada'ya GİDECEK ham veri → categoryId: " + str(u["categoryId"]) + " | barkod: " + str(u["attributes"].get("Barcode")) +
                           " | merchantSku: " + str(u["attributes"].get("merchantSku")))
                out.append("Gönderilecek özellikler: " + json.dumps({k: v for k, v in u["attributes"].items() if k not in ("UrunAciklamasi", "Image1")}, ensure_ascii=False)[:900])
            else:
                out.append("Hepsiburada listesine ALINMADI (görsel/fiyat/barkod/kategori/marka eksik ya da canlı doğrulama onaylamadı) → bu ürün gönderilmez.")
        except Exception as e:
            out.append(f"Ham veri hazırlanamadı: {e}")
    return out


_KAT_ADET_ONB = _P("_KAT_ADET_ONB", lambda: {"imza": None, "adet": None})


def kategori_esleme_editoru(pid):
    pa = pa_al(ayarlar, pid)
    df = urunleri_oku()
    if df.empty or "kategori" not in df.columns:
        st.caption("Kategori eşleştirmesi için önce tedarikçi senkronizasyonu yapın.")
        return
    mevcut = pa.get("kategori_eslesme") or {}
    _imza_k = _urun_tablo_imzasi()
    if imza_ok := (_imza_k is not None and _KAT_ADET_ONB["imza"] == _imza_k):
        adet = _KAT_ADET_ONB["adet"]
    else:
        ana = df["kategori"].dropna().astype(str).str.split(">>>", n=1, regex=False).str[0].str.strip()
        adet = ana[ana != ""].value_counts()
        _KAT_ADET_ONB["imza"], _KAT_ADET_ONB["adet"] = _imza_k, adet
    st.caption(f"{len(adet)} farklı tedarikçi kategorisi var; eşleşmemiş ürünler (varsayılan kapalıyken) gönderilmez.")
    if pa.get("varsayilan_kategori_kullan"):
        st.error("⚠️ 'Eşleşmesi olmayan ürünleri de varsayılan kategoriye koy' AÇIK: ID'si girilmemiş her kategori "
                 f"({pa.get('category_id') or 'varsayılan'}) kategorisine gider. Bunu kapatın (Genel Ayarlar); eşleşmeyenler gönderilmeden atlanır.")
    ad_ = PAZAR[pid]["ad"]
    sonuc_ = st.session_state.pop(f"tek_tus_{pid}", None)
    if sonuc_:
        st.success(f"✅ {ad_}: {sonuc_['silinen_k'] + sonuc_['silinen_u']:,} şüpheli eşleşme silindi · {sonuc_['yeni_k']} kategori + {sonuc_['yeni_u']:,} ürün yeni eşleşti · "
                   f"kategorisi bulunamayan {sonuc_['bulunamayan']:,} ürün gönderilmeyecek · güvenlik kapısı {sonuc_.get('elenen', 0):,} ürünü daha ELEDİ (yanlış kategori riski).")
        if sonuc_.get("agac_tam") is False:
            st.warning(f"⚠️ PTT kategori ağacı henüz TAM taranmadı: şu ana kadar {sonuc_.get('agac_yaprak', 0):,} uç kategori bulundu, {sonuc_.get('agac_kalan', 0):,} dal sırada. "
                       "Bu yüzden çok ürünün kategorisi 'bulunamadı' görünüyor. 🪄 TEK TUŞ'a tekrar tekrar basın (her basışta tarama kaldığı yerden devam eder, "
                       "'sırada' sayısı 0 olunca ağaç tamamdır; ağaç tamam görünüp uç kategori sayısı çok azsa aşağıdaki sıfırlama düğmesini kullanın) ve sonra sonucu değerlendirin.")
            if gen(st.button, "🔄 PTT kategori taramasını BAŞTAN başlat", key=f"ptt_tarama_sifirla_{pid}"):
                ptt_tarama_sifirla()
                st.success("Tarama sıfırlandı. Şimdi 🪄 TEK TUŞ'a basın; birkaç kez basmanız gerekebilir.")
        _gn = st.session_state.get(f"gonderilemeyen_{pid}")
        if sonuc_.get("stoklu") is not None:
            _gt = sum(x["Gönderilemeyen ürün"] for x in (_gn or []))
            st.info(f"📊 Stoğu olan {sonuc_['stoklu']:,} ürünün {sonuc_['stoklu'] - sonuc_['bulunamayan'] - sonuc_.get('elenen', 0):,} kadarı kategoriyle gönderilebilir; "
                    f"gönderilemeyenlerin kategoriye göre dökümü aşağıda (en kalabalık 40 kategori, toplam {_gt:,}).")
        if _gn:
            with st.expander("📋 Stoklu ama GÖNDERİLEMEYEN ürünler: hangi kategoriden kaç tane?", expanded=True):
                st.dataframe(pd.DataFrame(_gn), hide_index=True, use_container_width=True)
        _eo = st.session_state.get(f"dogrula_ornek_{pid}")
        if _eo:
            with st.expander("🛡️ Güvenlik kapısının elediği ürünlerden örnekler (bunlar bu pazara gönderilmez)"):
                st.dataframe(pd.DataFrame(_eo), hide_index=True)
    with st.expander("👕 Başlığında cinsiyet yazmayan kategoriler (T-Shirt, Mont, Kazak, Ceket…): varsayılan cinsiyet"):
        st.caption("Hepsiburada'da 'Erkek T-Shirt' / 'Kadın T-Shirt' ayrı kategori. Başlıkta cinsiyet yoksa ürün gönderilemez. Bir tedarikçi kategorisinin tüm ürünleri aynı cinsiyetteyse "
                   "buraya her satıra 'Kategori=Erkek' yazın (Kadın, Erkek, Bebek, Çocuk). Başlığında cinsiyet yazan ürünler kendi cinsiyetiyle gider. "
                   "Cinsiyetleri karışık olan kategoriyi YAZMAYIN: yanlış kategoriye gider.")
        _cm = st.text_area("Kategori=Cinsiyet (her satıra bir tane)", value=str(ayarlar.get("kat_cinsiyet_metin", "") or ""), key=f"kat_cins_metin_{pid}", height=110,
                           placeholder="T-Shirt=Erkek\nMont=Kadın")
        if gen(st.button, "Kaydet (sonra TEK TUŞ'a basın)", key=f"kat_cins_kaydet_{pid}"):
            ayarlar["kat_cinsiyet_metin"] = _cm
            ayar_yaz(ayarlar)
            st.success("Kaydedildi.")
    t1, t2 = st.columns(2)
    if gen(t1.button, f"🪄 TEK TUŞ: {ad_} kategorilerini otomatik düzelt", key=f"tek_tus_btn_{pid}", type="primary",
           help="Şüpheli eşleşmeleri siler, güvenle eşleşenleri kaydeder, kalan ürünleri başlığına göre eşler. Emin olmadığı ürünü bırakır; yanlış kategoriye ürün göndermez."):
        try:
            with st.spinner("Kategori ağacı alınıyor, eşleşmeler denetleniyor ve ürünler taranıyor… (birkaç dakika sürebilir)"):
                st.session_state[f"tek_tus_{pid}"] = kategori_tek_tus(pid)
            st.rerun()
        except Exception as e:
            st.error(f"Hata: {e}")
    if gen(t2.button, "🪄 Tüm bağlı pazarlar için aynısını yap", key=f"tek_tus_hepsi_{pid}"):
        raporlar = []
        with st.spinner("Tüm pazarlar işleniyor… (uzun sürebilir)"):
            for p_ in [x for x in _KAT_YUKLEYICI if pazar_bagli(ayarlar, x)]:
                try:
                    o_ = kategori_tek_tus(p_)
                    raporlar.append(f"{PAZAR[p_]['ad']}: {o_['yeni_k']} kategori + {o_['yeni_u']:,} ürün eşleşti, {o_['silinen_k'] + o_['silinen_u']:,} şüpheli silindi, {o_['bulunamayan']:,} ürün bulunamadı")
                except Exception as e:
                    raporlar.append(f"{PAZAR[p_]['ad']}: hata ({str(e)[:120]})")
        st.session_state["tek_tus_rapor"] = raporlar
        st.rerun()
    for r_ in (st.session_state.pop("tek_tus_rapor", None) or []):
        st.write("• " + r_)
    if st.toggle("🔬 Tanı: bir ürün bu pazara hangi kategoriyle ve neden gidiyor?", key=f"tani_ac_{pid}"):
        _bq = st.text_input("Ürün barkodu ya da adından bir parça", key=f"tani_q_{pid}")
        if _bq.strip() and pid in _KAT_YUKLEYICI:
            try:
                for _l in kategori_tani(pid, _bq):
                    st.write("• " + _l)
            except Exception as e:
                st.error(f"Hata: {e}")
    if st.toggle("✅ Kategori onay sihirbazı (ÖNERİLEN): tedarikçi kategorilerini siz onaylayın, sistem güvenle göndersin", key=f"onay_ac_{pid}") and pid in _KAT_YUKLEYICI:
        st.caption("Ürün sayısı en çok olan tedarikçi kategorisinden başlar. Sistem önerir, siz doğrusunu seçip Onayla'ya basarsınız. Onaylanan kategori o pazarda güvenle gönderilir "
                   "(başlık kontrolü aranmaz; yalnızca açık ürün tipi çelişkisi engeller). Karışık kategoriler ('Diğer' gibi) için 'Başlığa göre' seçin.")
        kategori_onay_sihirbazi(pid)
    _sm = st.checkbox("🛡️ Sıkı mod (önerilen): kategori adı ürün BAŞLIĞINDA geçmiyorsa ürün o kategoriye gönderilmez", value=bool(ayarlar.get("kat_sert_mod", True)), key=f"sert_mod_{pid}",
                      help="Tedarikçinin kategori alanı hatalı olabilir (ör. mouse 'Tablet Aksesuarları' yazar). Açıkken yalnızca başlıkla doğrulanan kategoriler gönderilir. Tüm pazarlar için geçerlidir.")
    if _sm != bool(ayarlar.get("kat_sert_mod", True)):
        ayarlar["kat_sert_mod"] = _sm
        ayar_yaz(ayarlar)
        st.rerun()
    if st.toggle("🧾 Denetim: stoklu ürünler hangi kategorilere gidecek? (şüphelileri göster)", key=f"denetim_ac_{pid}") and pid in _KAT_YUKLEYICI:
        st.caption("Stoku olan her ürün için şu an gönderilecek kategoriyi hesaplar (gönderim kapısından geçenler). Başlıkla kategori adı arasında ortak kelime yoksa 'şüpheli' sayılır. Hiçbir şey gönderilmez.")
        if gen(st.button, "🧾 Denetimi çalıştır", key=f"denetim_btn_{pid}"):
            try:
                with st.spinner("Ürünler tek tek kontrol ediliyor…"):
                    st.session_state[f"denetim_{pid}"] = kategori_denetim(pid)
            except Exception as e:
                st.error(f"Hata: {e}")
        _dn = st.session_state.get(f"denetim_{pid}")
        if _dn:
            _tb, _sp, _yok = _dn
            st.info(f"{int(_tb['Ürün'].sum()) if len(_tb) else 0:,} ürün bir kategoriye gidecek ({len(_tb):,} farklı kategori) · {_yok:,} ürün kategorisi bulunamadığı için gönderilmeyecek · {len(_sp):,} ürün şüpheli.")
            _ot = st.session_state.get(f"denetim_ted_{pid}")
            if _ot is not None and len(_ot):
                st.markdown("**Tedarikçiye göre** ('dokunma' listesindekiler hariç):")
                st.dataframe(_ot, use_container_width=True, hide_index=True)
            _skd = st.session_state.get(f"denetim_sk_{pid}")
            if _skd is not None and len(_skd):
                st.markdown("**Şüpheli ürünler hangi tedarikçi kategorisinden geliyor?** (hatalı bir ONAY bu listede görünür; onayını geri alıp doğrusunu seçin):")
                st.dataframe(_skd, use_container_width=True, hide_index=True, height=300)
                _onayli = [k for k in _skd["Tedarikçi kategorisi"].tolist() if k in ((ayarlar.get("kat_onayli") or {}).get(pid) or {})]
                if _onayli:
                    _geri = st.multiselect("Onayını geri almak istediğiniz tedarikçi kategorileri", _onayli, key=f"onay_geri_{pid}")
                    if _geri and gen(st.button, f"↩️ {len(_geri)} kategorinin onayını geri al", key=f"onay_geri_btn_{pid}"):
                        _t = dict(ayarlar.get("kat_onayli") or {})
                        _o = dict(_t.get(pid) or {})
                        for _k in _geri:
                            _o.pop(_k, None)
                        _t[pid] = _o
                        ayarlar["kat_onayli"] = _t
                        ayar_yaz(ayarlar)
                        st.success("Onaylar geri alındı. Onay sihirbazında bu kategoriler yeniden sorulacak (listeyi yenileyin).")
            if len(_sp):
                st.markdown("**Şüpheli ürünler** (başlıkta kategori adıyla ortak kelime yok; yanlış olabilir):")
                st.dataframe(_sp, use_container_width=True, hide_index=True, height=320)
            st.markdown("**Kategoriye göre döküm** (şüpheli sayısı çok olan üstte):")
            st.dataframe(_tb, use_container_width=True, hide_index=True, height=420)
    if st.toggle("🧹 Temizlik: pazara gönderilmiş ama kategorisi artık geçersiz ürünler", key=f"temizlik_ac_{pid}") and pid in _KAT_YUKLEYICI:
        st.caption("Bu pazara daha önce gönderilmiş ürünlerden, güncel kurallara göre kategorisi doğrulanamayanları bulur. Onaylarsanız bunların stoğu pazar yerinde 0 yapılır "
                   "(satılmaz; silinmez). Otomatik senkron bunları yeniden açmaz. Doğru kategoriyle yeniden gönderip aşağıdan listeden çıkarabilirsiniz.")
        _kl = [str(x) for x in ((ayarlar.get("pazar_kat_sifir") or {}).get(pid) or [])]
        st.write(f"Temizlik listesinde şu an **{len(_kl):,}** ürün var (stoğu 0 tutuluyor).")
        if gen(st.button, "🔎 Bul", key=f"temizlik_bul_{pid}"):
            try:
                with st.spinner("Gönderilmiş ürünler kontrol ediliyor…"):
                    st.session_state[f"temizlik_{pid}"] = yanlis_kategori_bul(ayarlar, pid)
            except Exception as e:
                st.error(f"Hata: {e}")
        _tz = st.session_state.get(f"temizlik_{pid}")
        if _tz is not None:
            _yeni = _tz[~_tz["Barkod"].isin(_kl)]
            st.info(f"{len(_tz):,} gönderilmiş ürünün kategorisi doğrulanamadı ({len(_yeni):,} tanesi henüz temizlenmedi).")
            if len(_yeni):
                st.dataframe(_yeni.head(300), use_container_width=True, hide_index=True, height=300)
                _n = int(st.number_input("Kaç ürünün stoğu 0'lansın? (önce küçük sayıyla deneyin)", 1, max(1, len(_yeni)), min(100, len(_yeni)), key=f"temizlik_n_{pid}"))
                if st.checkbox("Evet, bu ürünlerin pazar yerindeki stoğunu 0'lamak istiyorum", key=f"temizlik_onay_{pid}") and gen(st.button, f"🧹 İlk {_n} ürünün stoğunu 0'la", key=f"temizlik_btn_{pid}"):
                    try:
                        _ok, _ht = yanlis_kategori_sifirla(ayarlar, pid, _yeni["Barkod"].head(_n).tolist())
                        st.success(f"{_ok} ürün gönderildi, {_ht} hata. Pazar yeri panelinde birkaç dakika sonra kontrol edin.")
                        st.session_state.pop(f"temizlik_{pid}", None)
                    except Exception as e:
                        st.error(f"Hata: {e}")
        st.markdown("**Elle liste:** Hepsiburada panelinde yanlış kategorili gördüğünüz ürünlerin barkodlarını (ya da Stok Kodu / HS… kodlarını) buraya yapıştırın, her satıra bir tane.")
        st.caption("Not: 'Bul' yalnızca GÜNCEL kurallara göre kategori verilemeyenleri listeler. Daha önce eski kurallarla yanlış kategoriye gitmiş ama bugün doğru kategoriyi bulabildiğimiz ürünleri BULAMAZ "
                   "(Hepsiburada ilanın kategorisini bize geri bildirmiyor). Bu ürünler için elle liste ya da aşağıdaki 'tümünü al' seçeneği kullanılır.")
        _em = st.text_area("Barkodlar", key=f"temizlik_elle_{pid}", height=110, placeholder="HS6620912373\n9195086678\n…")
        if _em.strip():
            _bl, _yk = barkod_coz(_em)
            st.write(f"Bulunan: **{len(_bl)}** · bulunamayan: {len(_yk)}" + (f" ({', '.join(_yk[:8])}…)" if _yk else ""))
            if _bl and st.checkbox("Evet, bu ürünlerin stoğunu 0'lamak istiyorum", key=f"temizlik_elle_onay_{pid}") and gen(st.button, f"🧹 Bu {len(_bl)} ürünün stoğunu 0'la", key=f"temizlik_elle_btn_{pid}"):
                try:
                    _ok, _ht = yanlis_kategori_sifirla(ayarlar, pid, _bl)
                    st.success(f"{_ok} ürün gönderildi, {_ht} hata. Pazar yerinde işlenmesi 5-30 dk sürebilir.")
                except Exception as e:
                    st.error(f"Hata: {e}")
        with st.expander("📥 Pazar yeri Excel'inden: pazarda stoklu görünen ama sistemde olmayan ürünleri bul ve 0'la"):
            st.caption(f"{PAZAR_AD.get(pid, pid)} satıcı panelinde ürün listesini **Excel ile indirin** ve buraya yükleyin. Pazarda stoğu olan ama sistemimizde stoklu görünmeyen ürünler listelenir. "
                       "'dokunma' listesindeki tedarikçilerin (Metentegre'deki Colezium vb.) ürünlerine dokunulmaz.")
            _ex = st.file_uploader("Pazar yeri ürün listesi (xlsx / csv)", type=["xlsx", "xlsm", "csv", "txt", "zip"], key=f"yetim_ex_{pid}")
            if _ex is not None and gen(st.button, "🔎 Dosyayı tara", key=f"yetim_ex_btn_{pid}"):
                try:
                    st.session_state[f"yetim_ex_{pid}_sonuc"] = pazar_excel_yetim_bul(ayarlar, pid, _ex)
                except Exception as e:
                    st.session_state[f"yetim_ex_{pid}_sonuc"] = None
                    st.error(f"Hata: {e}")
            _yr = st.session_state.get(f"yetim_ex_{pid}_sonuc")
            if _yr:
                _ydf, _kc, _sc, _ist = _yr
                st.write(f"Okunan sütunlar → kod: **{_kc}** · stok: **{_sc or 'bulunamadı (hepsi aday sayıldı)'}**")
                st.caption(" · ".join(f"{k}: {v}" for k, v in _ist.items()))
                st.info(f"Pazarda stoklu ama sistemimizde stoklu olmayan: **{len(_ydf):,}** ürün.")
                if len(_ydf):
                    st.dataframe(_ydf.head(300), use_container_width=True, hide_index=True, height=260)
                    _yn = int(st.number_input("Kaç ürünün stoğu 0'lansın? (önce 5–20 ile deneyin)", 1, len(_ydf), min(20, len(_ydf)), key=f"yetim_ex_n_{pid}"))
                    if st.checkbox("Listeyi kontrol ettim, bu ürünlerin pazardaki stoğunu 0'lamak istiyorum", key=f"yetim_ex_onay_{pid}") and gen(st.button, f"🧹 İlk {_yn} ürünün stoğunu 0'la", key=f"yetim_ex_sifir_{pid}"):
                        try:
                            _ok, _ht = yanlis_kategori_sifirla(ayarlar, pid, _ydf["Stok kodu"].head(_yn).tolist(), kalici=False)
                            st.success(f"{_ok} ürün gönderildi, {_ht} hata. Pazar yerinde 5-30 dk içinde işlenir.")
                        except Exception as e:
                            st.error(f"Hata: {e}")
        with st.expander("⚠️ Bu pazara gönderilmiş TÜM ürünleri temizlik listesine al (yeniden doğru kategoriyle göndermek için)"):
            _gb = gonderilmis_barkodlar(ayarlar, pid) if st.toggle("Listeyi yükle (birkaç saniye sürer)", key=f"temizlik_tum_ac_{pid}") else []
            st.write(f"Bu pazara gönderilmiş **{len(_gb):,}** ürün var. Hepsinin stoğu 0 olur; sonra pazar yerinde silip yeni kurallarla yeniden gönderebilirsiniz.")
            if _gb and st.checkbox(f"Evet, {len(_gb):,} ürünün tamamını 0'la", key=f"temizlik_tum_onay_{pid}") and gen(st.button, "🧹 Tümünü 0'la", key=f"temizlik_tum_btn_{pid}"):
                try:
                    _ok, _ht = yanlis_kategori_sifirla(ayarlar, pid, _gb)
                    st.success(f"{_ok} ürün gönderildi, {_ht} hata.")
                except Exception as e:
                    st.error(f"Hata: {e}")
        if pid == "hb":
            with st.expander("🗑️ Hepsiburada'dan ilanları TOPLU SİL (geri alınamaz)"):
                if not st.toggle("Silme aracını aç (ürün listesini yükler, birkaç saniye sürer)", key=f"hbsil_ac_{pid}"):
                    _bar = []
                else:
                    if "hb_sil_liste" not in st.session_state:
                        st.session_state["hb_sil_liste"] = gonderilmis_barkodlar(ayarlar, pid)
                    _silinmis = set(map(str, st.session_state.get("hb_silinen") or []))
                    _bar = [b_ for b_ in st.session_state["hb_sil_liste"] if b_ not in _silinmis]
                st.warning("Yalnızca bizim gönderdiğimiz ürünler silinir. 'dokunma' listesindeki tedarikçiler (Colezium/Metentegre) kapsam DIŞINDA. Silinen ilan geri gelmez; ürünleri doğru kategoriyle yeniden göndermeniz gerekir.")
                if _bar:
                    st.write(f"Silinebilecek ürün: **{len(_bar):,}**")
                _sn = int(st.number_input("Kaç ürün silinsin? (ÖNCE 5 ile deneyin, Hepsiburada panelinde silindiğini görün)", 1, max(1, len(_bar)), min(5, max(1, len(_bar))), key=f"hbsil_n_{pid}")) if _bar else 0
                _yz = st.text_input("Onay için SİL yazın", key=f"hbsil_yaz_{pid}")
                if _bar and _yz.strip().upper() in ("SIL", "SİL") and gen(st.button, f"🗑️ {_sn:,} ilanı SİL", key=f"hbsil_btn_{pid}"):
                    _pb = st.progress(0.0, text="Siliniyor…")
                    try:
                        _s, _h, _ik, _isl = hb_listing_sil(ayarlar, _bar[:_sn], ilerleme=lambda x: _pb.progress(x))
                        st.session_state["hb_silinen"] = list(_silinmis | set(_isl))
                        if _s:
                            st.success(f"{_s} ilan silindi, {_h} hata. Hepsiburada panelinde birkaç dakika sonra kontrol edin." + (" Süre dolduysa düğmeye tekrar basın, kalanlar devam eder." if len(_isl) < _sn and not _h else ""))
                        if _h:
                            st.error(f"{_h} hata. İlk hata: {_ik}")
                    except Exception as e:
                        st.error(f"Hata: {e}")
        if _kl:
            if st.checkbox("Listedeki ürünleri DOĞRU kategoriyle yeniden gönderdim/oluşturdum; listeden çıkar", key=f"temizlik_cikar_onay_{pid}") and gen(st.button, f"↩️ {len(_kl):,} ürünü listeden çıkar", key=f"temizlik_cikar_{pid}"):
                _d = dict(ayarlar.get("pazar_kat_sifir") or {})
                _d[pid] = []
                ayarlar["pazar_kat_sifir"] = _d
                ayar_yaz(ayarlar)
                st.success("Liste temizlendi. Bu ürünlerin stoğu bir sonraki senkronda normale döner.")
    if st.toggle("🧹 Baştan başla: bu pazarın TÜM kategori eşleşmelerini sil", key=f"sifirla_ac_{pid}"):
        st.warning("Tedarikçi-kategori eşleşmeleri, başlığa göre ürün eşleşmeleri ve güvenlik kapısı onayları silinir. Sonra 🪄 TEK TUŞ ile temiz kurallarla yeniden kurulur. Pazar yerindeki ilanlara dokunulmaz.")
        if st.checkbox("Evet, silmek istiyorum", key=f"sifirla_onay_{pid}") and gen(st.button, "🧹 Tüm kategori eşleşmelerini sil", key=f"sifirla_btn_{pid}"):
            pa["kategori_eslesme"] = {}
            ayar_yaz(ayarlar)
            urun_kat_yaz(pid, {})
            for _k in ("kat_red", "kat_ok"):
                kv_yaz(f"{_k}:{pid}", [] if _k == "kat_ok" else {})
            _KR_ONBELLEK.pop(pid, None)
            _KO_ONBELLEK.pop(pid, None)
            st.success("Silindi. Şimdi 🪄 TEK TUŞ'a basın.")
    esl_k = [k for k in adet.index if mevcut.get(k)]
    bos_k = [k for k in adet.index if not mevcut.get(k)]
    m1, m2, m3 = st.columns(3)
    m1.metric("Eşleşmiş kategori", f"{len(esl_k):,}", f"{int(sum(adet[k] for k in esl_k)):,} ürün")
    m2.metric("Kategori düzeyinde eşleşmemiş", f"{len(bos_k):,}", f"{int(sum(adet[k] for k in bos_k)):,} ürün (stoksuzlar ve başlıkla eşleşenler dahil)", delta_color="off")
    m3.metric("Toplam kategori", f"{len(adet):,}")
    st.info("**Tek yol:** 🪄 TEK TUŞ'a basın. Sonra 🔬 Tanı ile bir ürünü kontrol edin. Eski araçlar 'Gelişmiş araçlar'ın içinde.")
    if bos_k:
        st.markdown("**Kategori düzeyinde eşleşmemiş olanlar** (başlıkla tek tek eşleşen ürünler bu listede de görünür; gerçek durum için TEK TUŞ sonrası çıkan döküme bakın)")
        st.dataframe(pd.DataFrame({"Tedarikçi kategorisi": bos_k[:15], "Ürün": [int(adet[k]) for k in bos_k[:15]]}), hide_index=True, use_container_width=True)
    if not st.toggle("🧰 Gelişmiş araçlar (başlıkla eşleme, kelimeyle toplu atama, elle tablo)", key=f"kat_gelismis_{pid}"):
        return
    if pid in ("trendruum", "hb", "idefix", "n11", "ptt", "pazarama"):
        oto_esleme(pid, pa, adet, mevcut)
        esleme_denetimi(pid, pa)
        urun_baslik_esleme(pid, pa)
    st.markdown("**Kelimeyle toplu atama** (çok sayıda kategoriyi tek seferde aynı pazar kategorisine bağlar)")
    st.caption("Örnek: kutuya 'çorap' yazın, PTT'deki çorap kategorisinin ID'sini girin; adında çorap geçen tüm kategoriler o ID'ye gider. "
               "Birden fazla kelimeyi virgülle ayırabilirsiniz (çorap, patik). Yalnızca henüz ID'si girilmemiş kategoriler değişir.")
    tk1, tk2 = st.columns([3, 2])
    kelimeler = [tr_norm(x).strip() for x in tk1.text_input("Kategori adında geçen kelime(ler)", key=f"toplu_kel_{pid}").split(",") if x.strip()]
    toplu_id = tk2.text_input("Pazar yeri kategori ID", key=f"toplu_id_{pid}").strip()
    if kelimeler:
        esl = [k for k in adet.index if not mevcut.get(k) and any(w in tr_norm(k) for w in kelimeler)]
        st.write(f"Eşleşen kategori: **{len(esl)}** · ürün: **{int(sum(adet[k] for k in esl)):,}**")
        if esl:
            with st.expander("Hangi kategoriler?"):
                st.dataframe(pd.DataFrame({"Kategori": esl[:200], "Ürün": [int(adet[k]) for k in esl[:200]]}), hide_index=True)
        gecerli = bool(toplu_id) and (objectid_mi(toplu_id) if pid == "trendruum" else (guid_mi(toplu_id) if pid == "pazarama" else (toplu_id.isdigit() if pid == "ptt" else True)))
        if toplu_id and not gecerli:
            st.warning("ID biçimi bu pazar yeri için geçersiz" + (" (PTT'de sayı olmalı)." if pid == "ptt" else "."))
        if esl and gecerli and gen(st.button, f"✅ {len(esl)} kategoriyi {toplu_id} ID'sine ata", key=f"toplu_ata_{pid}"):
            yeni_t = dict(mevcut)
            for k in esl:
                yeni_t[k] = toplu_id
            pa["kategori_eslesme"] = yeni_t
            ayar_yaz(ayarlar)
            st.session_state[f"oto_bildirim_{pid}"] = f"{len(esl)} kategori {toplu_id} ID'sine atandı (toplam {len(yeni_t)})."
            st.rerun()
    st.markdown("**Elle eşleştirme**")
    ara = st.text_input("Kategori ara (filtre)", key=f"kat_ara_{pid}")
    liste = [k for k in adet.index if not ara.strip() or tr_norm(ara) in tr_norm(k)]
    sadece_bos = st.checkbox("Sadece ID'si girilmemişleri göster", key=f"kat_bos_{pid}")
    if sadece_bos:
        liste = [k for k in liste if not mevcut.get(k)]
    liste = liste[:300]
    tablo = pd.DataFrame({
        "Tedarikçi kategorisi": liste,
        "Ürün sayısı": [int(adet[k]) for k in liste],
        "Pazar yeri kategori ID": [str(mevcut.get(k, "")) for k in liste],
    })
    duz = st.data_editor(tablo, hide_index=True, disabled=["Tedarikçi kategorisi", "Ürün sayısı"], key=f"kat_edit_{pid}_{ara}_{sadece_bos}")
    if gen(st.button, "Eşleştirmeyi kaydet", key=f"kat_kaydet_{pid}"):
        yeni = dict(mevcut)  # filtrede görünmeyen eşleştirmeler korunur
        for _, r in duz.iterrows():
            k, v = str(r["Tedarikçi kategorisi"]), str(r["Pazar yeri kategori ID"]).strip()
            if v:
                yeni[k] = v
            else:
                yeni.pop(k, None)
        if pid == "trendruum":
            gecersiz = [k for k, v in yeni.items() if not objectid_mi(v)]
            if gecersiz:
                st.error(f"Trendruum kategori ID'si 24 karakterlik olmalı. Hatalı: {', '.join(gecersiz[:5])}")
                return
        pa["kategori_eslesme"] = yeni
        ayar_yaz(ayarlar)
        st.success(f"Toplam {len(yeni)} kategori eşleştirmesi kayıtlı.")


def varsayilan_kategori_yaz(pid, cid):
    """Varsayilan kategori ID'sini kaydeder; formun yeni degeri gostermesi icin sayfayi yeniler."""
    pa_al(ayarlar, pid)["category_id"] = str(cid).strip()
    ayar_yaz(ayarlar)
    st.session_state[f"vk_bilgi_{pid}"] = str(cid).strip()
    st.rerun()


def pazar_ayar_formu(pid):
    pa = pa_al(ayarlar, pid)
    bilgi = st.session_state.pop(f"vk_bilgi_{pid}", None)
    if bilgi:
        st.success(f"Varsayılan kategori ID kaydedildi: {bilgi}")
    mb = st.session_state.pop(f"marka_bilgi_{pid}", None)
    if mb:
        st.success(f"Marka ID kaydedildi: {mb}")
    with st.form(f"ayar_form_{pid}"):
        st.markdown("**Fiyat kuralları (bu pazar yeri için)**")
        c1, c2, c3 = st.columns(3)
        marj = c1.number_input("Kâr marjı % (0 = tedarikçi değeri)", 0.0, 500.0, _f(pa.get("kar_marji")), 1.0)
        kargo = c2.number_input("Sabit kargo TL (0 = tedarikçi değeri)", 0.0, 5000.0, _f(pa.get("sabit_kargo")), 5.0)
        artis = c3.number_input("Ek fiyat artışı % (komisyon vb.)", 0.0, 200.0, _f(pa.get("fiyat_artis")), 0.5)
        yeni = {"kar_marji": marj, "sabit_kargo": kargo, "fiyat_artis": artis}
        hata = None
        if pid == "n11":
            yeni["yasakli_kelimeler"] = st.text_area("Yasaklı kelimeler (N11 başlık/açıklamadan çıkarılır; virgülle ayırın)", value=str(pa.get("yasakli_kelimeler", "") or ""), help="N11 'Bu kelimeler yasaklıdır. Kelimeler: …' diyorsa o kelimeleri buraya ekleyin. Varsayılan: hızlandırır, uykusuzluk, stres, kas ağrısı, ağrısını hafifletmek, çözüm sunar, mantar")
        if pid == "hb":
            yeni["sku_prefix"] = st.text_input("Merchant SKU öneki (varsa)", value=str(pa.get("sku_prefix", "") or ""))
            yeni["barkod_tuz"] = st.text_input("Barkod tuzu (yeni ürün kartı açtırmak için; boş = eski barkodlar)", value=str(pa.get("barkod_tuz", "") or ""), help="Gerçek (geçerli) barkodu olmayan ürünlere üretilen barkodu değiştirir. Hepsiburada ürün kartını barkoda göre bağladığı için, yanlış kategorili eski kartlara yapışmamak için SKU önekiyle birlikte değiştirin.")
            yeni["baslik_kod_sil"] = st.checkbox("Ürün adının sonundaki '-(5775)' gibi kod ekini sil (Hepsiburada'ya giden başlık)", value=bool(pa.get("baslik_kod_sil", False)), help="HB eski karta başlıkla eşleşiyorsa başlığı değiştirir; yeni kart açılması için dener.")
            yeni["baslik_sonek"] = st.text_input("Başlığa eklenecek ek (isteğe bağlı, yalnızca HB)", value=str(pa.get("baslik_sonek", "") or ""))
        if pid in ("n11", "idefix", "trendruum", "ptt", "hb", "pazarama"):
            st.markdown("**Ürün oluşturma ayarları**")
            c1, c2, c3 = st.columns(3)
            yeni["category_id"] = c1.text_input("Varsayılan kategori ID", value=str(pa.get("category_id", "") or ""),
                                                key=f"vk_alan_{pid}_{pa.get('category_id', '')}")
            yeni["varsayilan_kategori_kullan"] = st.checkbox(
                "Eşleşmesi olmayan ürünleri de varsayılan kategoriye koy",
                value=bool(pa.get("varsayilan_kategori_kullan", False)),
                help="Kapalıyken (önerilen) yalnızca 'Kategori eşleştirme'de ID'si girilmiş ürünler gönderilir; "
                     "diğerleri atlanır. Açıkken tüm ürünler varsayılan kategoriye düşer.")
            if pid in ("idefix", "trendruum", "pazarama"):
                yeni["brand_id"] = c2.text_input("Marka ID", value=str(pa.get("brand_id", "") or (kimlik(ayarlar, "trendruum_brand") if pid == "trendruum" else "")),
                                                 key=f"marka_alan_{pid}_{pa.get('brand_id', '')}")
            kdv_liste = [20, 10, 1, 0]
            kdv_now = _i(pa.get("kdv"), 20)
            yeni["kdv"] = c3.selectbox("KDV %", kdv_liste, index=kdv_liste.index(kdv_now) if kdv_now in kdv_liste else 0)
        if pid == "pazarama":
            c1, c2 = st.columns(2)
            yeni["desi"] = c1.number_input("Desi", 0.1, 500.0, _f(pa.get("desi"), 1.0) or 1.0, 0.5, key="pz_desi")
            yeni["ozellik_notr"] = c2.checkbox("Zorunlu özellik başlıkta bulunamazsa 'Diğer/Standart' gibi nötr değeri kullan", value=bool(pa.get("ozellik_notr", True)))
        if pid == "n11":
            c1, c2 = st.columns(2)
            yeni["shipment_template"] = c1.text_input("Kargo şablonu adı", value=str(pa.get("shipment_template", "") or ""))
            yeni["preparing_day"] = int(c2.number_input("Hazırlık süresi (gün)", 1, 30, _i(pa.get("preparing_day"), 3) or 3))
        if pid == "idefix":
            c1, c2 = st.columns(2)
            yeni["teslim_suresi"] = int(c1.number_input("Teslim süresi (gün)", 1, 30, _i(pa.get("teslim_suresi"), 3) or 3))
            yeni["stok_kodu_barkod"] = c2.checkbox("Geçerli barkodu olmayan ürünlerde stok kodunu barkod yerine kullan", value=bool(pa.get("stok_kodu_barkod")))
        if pid == "hb":
            yeni["urun_endpoint"] = st.text_input("Ürün oluşturma adresi (tam https URL, Hepsiburada dokümanından)", value=str(pa.get("urun_endpoint", "") or ""),
                                                  help="https://….hepsiburada.com/… biçiminde; boşsa ürün oluşturma kapalı kalır.")
            yeni["marka"] = st.text_input("Marka adı", value=str(pa.get("marka", "") or ""))
        if pid == "ptt":
            c1, c2, c3 = st.columns(3)
            yeni["marka"] = c1.text_input("Marka adı (isteğe bağlı)", value=str(pa.get("marka", "") or ""))
            yeni["desi"] = c2.number_input("Desi", 0.1, 500.0, _f(pa.get("desi"), 1.0) or 1.0, 0.5)
            yeni["kargo_profil"] = c3.text_input("Kargo profil ID (isteğe bağlı)", value=str(pa.get("kargo_profil", "") or ""))
            yeni["aktif_gonder"] = st.checkbox("Ürünleri aktif (satışta) olarak gönder", value=bool(pa.get("aktif_gonder", False)),
                                               help="Kapalıyken ürünler pasif oluşturulur; PTT panelinden kontrol edip aktifleştirebilirsiniz (önerilen).")
        if pid in ("trendruum", "ptt", "hb"):
            yeni["gecici_barkod"] = st.checkbox("Geçerli barkodu olmayan ürünlere kalıcı geçici barkod üret (869…)", value=bool(pa.get("gecici_barkod", True)))
        if pid == "hb":
            yeni["barkod_benzersiz"] = st.checkbox("Geçerli barkodu olmayan ürünlere SATICIYA ÖZEL barkod üret (önerilir)", value=bool(pa.get("barkod_benzersiz", True)),
                                                   help="Hepsi Bayi/Colezium kodlarından üretilen barkodlar tüm bayilerde aynı olur; Hepsiburada ürününüzü başka bayinin (yanlış kategorili) kartına bağlayabilir. Açıkken barkodlar size özel olur ve yeni, doğru kategorili kart açılır.")
            h1, h2 = st.columns(2)
            yeni["garanti"] = int(h1.number_input("Garanti süresi (ay)", 0, 120, _i(pa.get("garanti"), 24)))
            yeni["kg"] = h2.number_input("Ağırlık (kg)", 0.01, 500.0, _f(pa.get("kg"), 1.0) or 1.0, 0.1)
            ek_metin = st.text_area("Ek ürün özellikleri (JSON nesnesi; kategorinin istediği alanlar)",
                                    value=json.dumps(pa.get("ek_ozellik") or {}, ensure_ascii=False),
                                    help='Örnek: {"renk_variant_property": "Siyah"}. Kategorinin zorunlu alanlarını kategori bulucudaki "Zorunlu alanları göster" ile görebilirsiniz.')
            try:
                ek = json.loads(ek_metin.strip() or "{}")
                if not isinstance(ek, dict):
                    raise ValueError("nesne olmalı")
                yeni["ek_ozellik"] = ek
            except ValueError as e:
                hata = f"Ek özellikler geçerli bir JSON nesnesi olmalı: {e}"
        if pid == "n11":
            yeni["ozellik_oto"] = st.checkbox("Zorunlu özellikleri kategoriye göre OTOMATİK doldur (önerilen)", value=bool(pa.get("ozellik_oto", True)),
                                              help="Her N11 kategorisinin zorunlu özelliklerini (Materyal, Ölçü, Beden...) N11'den okur ve ürün başlığından doldurur. "
                                                   "Açıkken aşağıdaki sabit liste kullanılmaz (yanlış kategoriye ait değerler 'Beden özellik değeri kategoride bulunmamaktadır' hatası veriyordu).")
            yeni["ozellik_notr"] = st.checkbox("Başlıkta bulunamazsa 'Diğer / Standart / Belirtilmemiş' gibi nötr değeri kullan", value=bool(pa.get("ozellik_notr", True)))
            yeni["barkod_uret"] = st.checkbox("🧪 TEST: Gerçek barkodu olmayan ürünlere benzersiz (geçerli EAN-13) barkod gönder", value=bool(pa.get("barkod_uret", False)),
                                              help="Açıkken N11'e barkodsuz ürün yerine panel koduna göre üretilmiş benzersiz barkod gider. Amaç: N11'in ürünü kendi kataloğundaki başka bir ürünle "
                                                   "başlık/görselden eşleştirip kategoriyi değiştirmesini (Hatalı Eşleşen Kategori) engellemek. Önce 20 ürünle deneyin. Stok/fiyat güncellemesi stok koduyla yapıldığı için etkilenmez.")
            yeni["barkod_tuz"] = st.text_input("Üretilen barkod tuzu (değişirse barkodlar değişir; boş bırakılabilir)", value=str(pa.get("barkod_tuz", "") or ""), key="n11_barkod_tuz")
            yeni["n11_baslik_on"] = st.text_input("🧪 TEST: N11 başlığının BAŞINA eklenecek kelime (örn. IRMAK)", value=str(pa.get("n11_baslik_on", "") or ""), key="n11_baslik_on",
                                                  help="N11 ürünü başlığına bakarak kendi kataloğundaki ürünle eşleştirip kategoriyi değiştiriyor olabilir. Başlık değişirse eşleşme kırılabilir. Boş = kapalı. Önce 5 ürünle deneyin.")
            yeni["n11_baslik_son"] = st.text_input("🧪 TEST: N11 başlığının SONUNA eklenecek ifade (örn. - Irmak Market)", value=str(pa.get("n11_baslik_son", "") or ""), key="n11_baslik_son")
        if pid in ("n11", "idefix"):
            atr_metin = st.text_area("Zorunlu özellikler (JSON listesi, boş bırakılabilir)",
                                     value=json.dumps(pa.get("attributes") or [], ensure_ascii=False))
            try:
                atr = json.loads(atr_metin.strip() or "[]")
                if not isinstance(atr, list):
                    raise ValueError("liste olmalı")
                yeni["attributes"] = atr
            except ValueError as e:
                hata = f"Özellikler geçerli bir JSON listesi olmalı: {e}"
        if gen(st.form_submit_button, "💾 Ayarları kaydet", type="primary"):
            if hata:
                st.error(hata)
            else:
                pa.update(yeni)
                ayar_yaz(ayarlar)
                st.success("Kaydedildi.")


# --------------------------------------------------------------------------
# Sayfalar
# --------------------------------------------------------------------------
def tedarikci_sayfasi():
    tedarikciler = ayarlar["tedarikciler"]
    with st.expander("➕ Yeni Tedarikçi Ekle", expanded=not tedarikciler):
        t_ad = st.text_input("Tedarikçi Adı")
        t_link = st.text_input("XML İndirme Linki (URL)")
        if st.button("Kaydet", type="primary"):
            if not t_ad.strip() or not t_link.strip():
                st.error("Ad ve link zorunlu.")
            else:
                try:
                    url_guvenli(t_link.strip())
                except ValueError as e:
                    st.error(str(e))
                else:
                    tedarikciler[t_ad.strip()] = {"link": t_link.strip(), "harita": {}, "marj": 30.0, "sabit_ek": 0.0}
                    ayar_yaz(ayarlar)
                    st.rerun()

    if not tedarikciler:
        return

    st.markdown("---")
    st.markdown("### ⏱️ Otomatik Güncelleme")
    dk = st.number_input("Senkronizasyon aralığı (dakika)", 5, 1440, int(senkron_dk_degeri(ayarlar)))
    st.caption("Her turda tedarikçi XML'i yenilenir ve stok/fiyat pazar yerlerine gönderilir. Aralık değişikliği bir sonraki döngüde geçerli olur. Çok kısa aralık pazar yerinde sınır aşımına yol açabilir.")
    ust = st.number_input("Stok üst sınırı (0 = sınırsız; tedarikçinin stoğu aynen gider)", 0, 1000000, stok_ust_degeri(ayarlar))
    pay = st.number_input("Güvenlik payı (pazar yerine giden stoktan düşülecek adet)", 0, 100, _i(ayarlar.get("stok_guvenlik_payi")),
                          help="Tedarikçide 3 varsa ve pay 2 ise pazar yerine 1 gider; stok payın altına düşünce 0 gider. Stoksuz satış riskini azaltır.")
    tavan = st.number_input("Pazar yerinde en fazla gösterilecek stok (0 = sınırsız)", 0, 100000, _i(ayarlar.get("pazar_stok_tavani")),
                            help="Tedarikçide 100 olsa da pazar yerinde en fazla bu kadar görünür. Tedarikçi stoğu aniden biterse en fazla bu kadar stoksuz satış olur.")
    oto = st.toggle(f"🤖 Otomatik senkronizasyon ({int(dk)} dakikada bir)", value=ayarlar.get("oto_senkron", True))
    if (oto, int(dk), int(ust), int(pay), int(tavan)) != (ayarlar.get("oto_senkron", True), int(senkron_dk_degeri(ayarlar)), stok_ust_degeri(ayarlar), _i(ayarlar.get("stok_guvenlik_payi")), _i(ayarlar.get("pazar_stok_tavani"))):
        ayarlar.update({"oto_senkron": oto, "senkron_dk": int(dk), "stok_ust_sinir": int(ust), "stok_guvenlik_payi": int(pay), "pazar_stok_tavani": int(tavan)})
        ayar_yaz(ayarlar)

    st.caption("ℹ️ 'Tümünü Şimdi Senkronla' yalnızca TEDARİKÇİ verisini (XML → panel veritabanı) yeniler, pazar yerlerine göndermez. "
               "Pazara göndermek için ilgili pazarın İşlemler sayfasında '🔢 Tüm Stok/Fiyatları Güncelle'ye basın. Otomatik turda pazarlara gönderim, o pazarın "
               "'her senkronizasyondan sonra otomatik güncelle' düğmesi açıksa yapılır.")
    b1_, b2_ = st.columns(2)
    if b1_.button("🔄 Tümünü Şimdi Senkronla", type="primary"):
        with st.spinner("Güncelleniyor..."):
            for ad, ok, msg in tumunu_senkronla(oto=False):
                (st.success if ok else st.error)(f"{ad}: {msg}")
    if b2_.button("⚠️ Düşüşü kabul et ve senkronla", help="Koruma 'şüpheli XML' dediyse ve tedarikçi gerçekten ürün/stok azalttıysa kullanın."):
        with st.spinner("Güncelleniyor (koruma devre dışı)..."):
            for ad, ok, msg in tumunu_senkronla(oto=False, zorla=True):
                (st.success if ok else st.error)(f"{ad}: {msg}")

    st.markdown("---")
    for ad, bilgi in list(tedarikciler.items()):
        with st.expander(f"🏢 {ad}"):
            st.text(f"Link: {bilgi['link'][:70]}{'...' if len(bilgi['link']) > 70 else ''}")
            t1_, t2_ = st.columns(2)
            _tek = None
            if t1_.button("🔄 Yalnızca bunu senkronla", key=f"tek_sync_{ad}"):
                _tek = False
            if t2_.button("⚠️ Düşüşü kabul et, yalnızca bunu senkronla", key=f"tek_sync_z_{ad}",
                          help="Kod alanını değiştirdiyseniz ya da tedarikçi gerçekten ürün azalttıysa; koruma devre dışı."):
                _tek = True
            if _tek is not None:
                with st.spinner(f"{ad} güncelleniyor..."):
                    for ad_, ok_, msg_ in tumunu_senkronla(oto=False, zorla=_tek, sadece=ad):
                        (st.success if ok_ else st.error)(f"{ad_}: {msg_}")
            c1, c2 = st.columns(2)
            if c1.button("📥 XML'i yedek olarak hazırla", key=f"xml_indir_{ad}"):
                try:
                    st.session_state[f"xml_yedek_{ad}"] = indir(bilgi["link"], _f(bilgi.get("zaman_asimi"), 300.0))
                except Exception as e:
                    st.error(f"İndirilemedi: {e}")
            if f"xml_yedek_{ad}" in st.session_state:
                st.download_button("💾 XML Kaydet", data=st.session_state[f"xml_yedek_{ad}"], file_name=f"{ad}_yedek.xml", mime="application/xml", key=f"xml_kaydet_{ad}")
            with c2:
                onay = st.checkbox("Silmeyi onayla", key=f"sil_onay_{ad}")
                if st.button("🗑️ Tedarikçiyi Sil", key=f"sil_{ad}", disabled=not onay):
                    tedarikciler.pop(ad, None)
                    ayar_yaz(ayarlar)
                    with closing(baglan()) as c:
                        c.execute("DELETE FROM urunler WHERE tedarikci=?", (ad,))
                        c.commit()
                    st.rerun()
            zs = st.number_input("XML bekleme süresi (sn)", 30, 1800, int(_f(bilgi.get("zaman_asimi"), 300.0)), 30, key=f"{ad}_zs",
                                 help="Yavaş yanıt veren tedarikçiler için artırın.")
            if float(zs) != _f(bilgi.get("zaman_asimi"), 300.0):
                bilgi["zaman_asimi"] = float(zs)
                ayar_yaz(ayarlar)
            st.markdown("**🏷️ Bu tedarikçinin ürünleri hangi markayla gitsin?**")
            st.caption("Boş bırakılan alan için pazar yerinin genel markası kullanılır. Yalnızca YENİ ürün oluşturmada geçerlidir; pazarda zaten açılmış ürünün markası değişmez.")
            mk_eski = bilgi.get("markalar") or {}
            mk_yeni = {}
            mc = st.columns(2)
            for i_m, (pid_m, alan_m, etk_m) in enumerate(MARKA_ALANLARI):
                mevcut_m = str(((mk_eski.get(pid_m) or {}).get(alan_m)) or "")
                v_m = mc[i_m % 2].text_input(etk_m, value=mevcut_m, key=f"{ad}_mk_{pid_m}").strip()
                if v_m:
                    mk_yeni.setdefault(pid_m, {})[alan_m] = v_m
            if mk_yeni != {k: v for k, v in mk_eski.items() if v}:
                bilgi["markalar"] = mk_yeni
                ayar_yaz(ayarlar)
                st.success("Marka ayarı kaydedildi. Yeni ürün gönderiminden itibaren geçerli.")
            with st.expander("📉 Bu tedarikçinin ürünlerini satıştan kaldır (stok sıfırla ve kilitle)"):
                st.caption("Tedarikçinin TÜM ürünlerinin stoğu 0 yapılır ve kilitlenir (senkron stoğu geri açmaz). Seçtiğin pazar yerlerine 0 stok hemen gönderilir; ürünler satışa kapanır ama silinmez. "
                           "Geri açmak için 'Kilidi kaldır' düğmesini kullan.")
                with closing(baglan()) as c_t:
                    t_bk = [str(r_[0]) for r_ in c_t.execute("SELECT DISTINCT barkod FROM urunler WHERE tedarikci=?", (ad,))]
                kilit_t = stok_sifir_kume(ayarlar)
                bagli_p = [pid for pid in GUNCELLEYICI if pazar_bagli(ayarlar, pid)]
                sec_p = st.multiselect("Hangi pazar yerlerinde sıfırlansın?", bagli_p, default=[p_ for p_ in ("hb",) if p_ in bagli_p],
                                       format_func=lambda x: PAZAR_AD.get(x, x), key=f"{ad}_sifir_pazar")
                st.write(f"Etkilenecek ürün: **{len(t_bk):,}**")
                t_onay = st.checkbox(f"{len(t_bk):,} ürünün stoğunu sıfırlamayı onaylıyorum", key=f"{ad}_sifir_onay")
                z1, z2 = st.columns(2)
                if z1.button("🔒 Hepsini sıfırla ve kilitle", key=f"{ad}_sifir_btn", disabled=not (t_onay and sec_p and t_bk)):
                    with st.spinner("Sıfırlanıyor ve pazar yerlerine gönderiliyor..."):
                        _ayr_t = sifir_ayrinti_al(t_bk)
                        sonuc_t = stok_sifirla(ayarlar, t_bk, True, sec_p)
                    sifir_sonuc_kart(_ayr_t, sonuc_t)
                kilitli_t = [b for b in t_bk if b in kilit_t]
                if z2.button(f"🔓 Kilidi kaldır ({len(kilitli_t):,})", key=f"{ad}_kilit_btn", disabled=not kilitli_t):
                    n_k = stok_kilidi_kaldir(ayarlar, kilitli_t)
                    st.success(f"{n_k:,} ürünün kilidi kaldırıldı. 'Tümünü Şimdi Senkronla'ya bas; stoklar tedarikçiden geri gelir ve pazar yerine gider.")
            st.markdown("**💱 Fiyat / Para Birimi**")
            kdv_e = st.checkbox("Fiyata KDV ekle (XML'deki KDV alanından, yoksa %20)", bool(bilgi.get("kdv_ekle")), key=f"{ad}_kdv_ekle")
            dv_k = st.checkbox("Para birimi kontrolü (urun_doviz: TL / USD)", bool(bilgi.get("doviz_kontrol")), key=f"{ad}_dvk",
                               help="Açıkken USD ürünler dolar kuruyla TL'ye çevrilir. TL/USD dışı ya da boş para birimli ürünler gönderilmez.")
            kur_g = st.number_input("Dolar kuru (TL)", 0.0, 1000.0, _f(bilgi.get("usd_kuru")), 0.05, key=f"{ad}_kur",
                                    help="Elle girin ve düzenli güncelleyin.")
            usd_b = st.checkbox("USD ürün bekleniyor (hiç gelmezse senkronizasyonu durdur)", bool(bilgi.get("usd_bekle")), key=f"{ad}_usdb")
            yeni_d = {"kdv_ekle": kdv_e, "doviz_kontrol": dv_k, "usd_kuru": float(kur_g), "usd_bekle": usd_b}
            if any(bilgi.get(k) != v for k, v in yeni_d.items()):
                bilgi.update(yeni_d)
                ayar_yaz(ayarlar)
                st.success("Kaydedildi. Senkronizasyondan sonra fiyatlara uygulanır.")
            st.markdown("**🧹 Ürün süzgeci (boş bırakılan koşul uygulanmaz)**")
            st.caption("Koşulu sağlamayan ürünler sisteme alınmaz. Daha önce pazara gönderilmişlerse stokları 0'lanır. Kategori kutularına virgülle ayrılmış kelimeler yazın (kategori yolunda geçmesi yeterli).")
            _f1, _f2 = st.columns(2)
            f_alis = _f1.number_input("En az alış fiyatı (TL)", 0.0, 100000.0, _f(bilgi.get("f_min_alis")), 10.0, key=f"{ad}_f_alis")
            f_stok = _f2.number_input("En az stok", 0, 100000, _i(bilgi.get("f_min_stok")), 1, key=f"{ad}_f_stok")
            f_haric = st.text_input("Hariç tutulacak kategori kelimeleri", str(bilgi.get("f_haric_kat") or ""), key=f"{ad}_f_haric", placeholder="ör: Cep Telefonu Aksesuarları, Akıllı Saatler")
            f_dahil = st.text_input("Yalnızca bu kategori kelimeleri (boş = hepsi)", str(bilgi.get("f_dahil_kat") or ""), key=f"{ad}_f_dahil", placeholder="ör: Yapı Market, Ev Dekorasyon")
            yeni_f = {"f_min_alis": float(f_alis), "f_min_stok": int(f_stok), "f_haric_kat": f_haric.strip(), "f_dahil_kat": f_dahil.strip()}
            if any(bilgi.get(k) != v for k, v in yeni_f.items() if not (v in (0, 0.0, "") and bilgi.get(k) in (None, 0, 0.0, ""))):
                bilgi.update(yeni_f)
                ayar_yaz(ayarlar)
                st.success("Süzgeç kaydedildi. Bir sonraki senkronizasyonda uygulanır.")
            oz = DOVIZ_SON.get(ad)
            if oz:
                st.dataframe(pd.DataFrame([{"TL": oz["tl"], "USD": oz["usd"], "Belirsiz (gönderilmez)": oz["bilinmeyen"]}]), hide_index=True)
                if oz["bilinmeyen_degerler"]:
                    st.warning(f"Belirsiz para birimi değerleri: {oz['bilinmeyen_degerler']}")
                for o in oz.get("ornek_usd") or []:
                    st.caption(f"USD örnek: {o}")
                if oz["usd"] == 0:
                    st.warning("Hiç USD ürün yok. Tedarikçi para birimi alanını henüz düzeltmemiş olabilir.")
            onizleme = st.session_state.get(f"onizleme_{ad}")
            if gen(st.button, "🔍 XML alanlarını yükle / yenile", key=f"onizle_{ad}"):
                try:
                    with st.spinner("XML indiriliyor ve analiz ediliyor..."):
                        df_t = xml_onizleme(bilgi["link"], float(zs))
                    onizleme = {"kolonlar": list(df_t.columns), "ornek": df_t.head(5)}
                    st.session_state[f"onizleme_{ad}"] = onizleme
                except Exception as e:
                    st.warning(f"XML analiz edilemedi: {e}")
            if not onizleme:
                st.caption("Alan eşleştirmesini düzenlemek için yukarıdaki düğmeyle XML'i yükleyin. Kayıtlı eşleştirme senkronizasyonda aynen kullanılır.")
                continue
            st.caption("XML'deki tüm alanlar: " + ", ".join(str(k) for k in onizleme["kolonlar"]))
            marka_alani = [k for k in onizleme["kolonlar"] if any(w in str(k).lower() for w in ("brand", "marka", "manufactur", "vendor", "uretici"))]
            if marka_alani:
                st.success("Marka alanı bulundu: " + ", ".join(str(k) for k in marka_alani))
            else:
                st.warning("Bu XML'de marka/brand adında bir alan görünmüyor.")
            with st.expander("Ham XML önizleme (ilk 5 ürün)"):
                st.dataframe(onizleme["ornek"])
            kolonlar = ["(yok)"] + onizleme["kolonlar"]
            eski = bilgi.get("harita", {})

            def sec(lbl, anah, aid, ad=ad, kolonlar=kolonlar, eski=eski, kol_adlari=onizleme["kolonlar"]):
                v = eski.get(aid)
                if v not in kolonlar:
                    v = tahmin(kol_adlari, anah)
                return st.selectbox(lbl, kolonlar, index=kolonlar.index(v), key=f"{ad}_{aid}")

            harita = {
                "kod": sec("Barkod / SKU", ["barkod", "barcode", "sku", "stokkod", "kod", "id"], "kod"),
                "ad": sec("Ürün Adı", ["urunadi", "ürünadı", "name", "title", "ad", "baslik"], "ad"),
                "stok": sec("Stok", ["stok", "stock", "quantity", "adet", "miktar"], "stok"),
                "fiyat": sec("Alış Fiyatı", ["bayi", "toptan", "dealer", "wholesale", "alis", "alış", "fiyat", "price"], "fiyat"),
                "gorsel": sec("Görsel", ["image_1", "resim", "image", "gorsel", "görsel", "picture", "foto"], "gorsel"),
                "kategori": sec("Kategori", ["kategori", "category", "cat", "tur", "grup", "maincategory"], "kategori"),
                "beden": sec("Beden / Numara (isteğe bağlı; ürün adına 'Beden: X' diye eklenir)", ["beden", "size", "numara", "olcu"], "beden"),
                "aciklama": sec("Ürün açıklaması (isteğe bağlı; pazar yerlerinde ürün açıklaması olarak gider)", ["detail", "detay", "longdescription", "long_description", "aciklama", "açıklama", "description"], "aciklama"),
            }
            marj = st.number_input("Kâr Marjı (%)", 0.0, 500.0, float(bilgi.get("marj", 30.0)), 1.0, key=f"{ad}_marj")
            sabit = st.number_input("Sabit Ek / Kargo (TL)", 0.0, 5000.0, float(bilgi.get("sabit_ek", 0.0)), 5.0, key=f"{ad}_sabit")
            if harita != eski or marj != bilgi.get("marj") or sabit != bilgi.get("sabit_ek"):
                fiyat_degisti = marj != bilgi.get("marj") or sabit != bilgi.get("sabit_ek")
                bilgi.update({"harita": harita, "marj": marj, "sabit_ek": sabit})
                ayar_yaz(ayarlar)
                if fiyat_degisti:
                    n_f = fiyat_yeniden_hesapla(ad, bilgi)
                    st.success(f"Kaydedildi. {n_f:,} ürünün satış fiyatı yeni marj/kargo ile yeniden hesaplandı. Pazar yerlerine göndermek için 'Tüm Stok/Fiyatları Güncelle'ye basın.")
                else:
                    st.success("Kaydedildi. Alan eşleştirmesi bir sonraki senkronizasyonda uygulanır.")
            st.markdown("**📊 Kademeli kâr marjı (alış fiyatına göre)**")
            kad_a = st.checkbox("Kademeli marjı kullan (açıkken yukarıdaki tek marj yerine geçer)", bool(bilgi.get("kademe_aktif")), key=f"{ad}_kad_a")
            mevcut = kademe_temizle(bilgi.get("kademe")) or [list(r) for r in VARSAYILAN_KADEME]
            tablo = pd.DataFrame([{"Alış fiyatı bu TL'ye kadar (boş = üstü hepsi)": r[0], "Marj %": r[1]} for r in mevcut])
            duz = st.data_editor(tablo, num_rows="dynamic", hide_index=True, key=f"{ad}_kad_t")
            yeni_k = kademe_temizle([[(None if r.iloc[0] != r.iloc[0] else r.iloc[0]), r.iloc[1]] for _, r in duz.iterrows()])
            if kad_a != bool(bilgi.get("kademe_aktif")) or yeni_k != kademe_temizle(bilgi.get("kademe")):
                bilgi.update({"kademe_aktif": kad_a, "kademe": yeni_k or [list(r) for r in VARSAYILAN_KADEME]})
                ayar_yaz(ayarlar)
                n_f = fiyat_yeniden_hesapla(ad, bilgi)
                st.success(f"Kademe kaydedildi. {n_f:,} ürünün satış fiyatı yeniden hesaplandı. Pazar yerlerine göndermek için 'Tüm Stok/Fiyatları Güncelle'ye basın.")
            if kad_a:
                ozet_k = ", ".join(("üstü" if r[0] is None else f"{int(r[0])} TL'ye kadar") + f" %{r[1]:g}" for r in kademe_temizle(bilgi.get("kademe")))
                st.caption("Örnek: " + ozet_k)

            st.markdown("**🎯 Hedef net kâr ile fiyatlama (zarar etmeden)**")
            st.caption("Komisyon, kargo ve vergiler düşüldükten sonra cebinizde kalacak NET kârı siz belirlersiniz; satış fiyatı buna göre hesaplanır. Açıkken yukarıdaki marj ve kademe yerine geçer. Alış fiyatı KDV dahil kabul edilir; XML fiyatı KDV hariçse 'Fiyata KDV ekle'yi açın.")
            h_aktif = st.checkbox("Hedef net kâr ile fiyatla", bool(bilgi.get("hedef_aktif")), key=f"{ad}_h_aktif")
            hc1, hc2, hc3 = st.columns(3)
            h_kargo = hc1.number_input("Kargo maliyeti (TL)", 0.0, 3000.0, _f(bilgi.get("h_kargo"), 150.0), 5.0, key=f"{ad}_h_kargo")
            h_bayi = hc2.number_input("Bayi kargo/işlem (TL)", 0.0, 1000.0, _f(bilgi.get("h_bayi_kargo"), 15.0), 1.0, key=f"{ad}_h_bayi")
            h_ek = hc3.number_input("Paketleme vb. gider (TL)", 0.0, 1000.0, _f(bilgi.get("h_ek_gider"), 0.0), 1.0, key=f"{ad}_h_ek")
            hd1, hd2, hd3 = st.columns(3)
            h_kom = hd1.number_input("Komisyon % (KDV dahil)", 0.0, 60.0, _f(bilgi.get("h_komisyon"), 20.0), 0.5, key=f"{ad}_h_kom")
            h_kdv = hd2.number_input("Satış KDV %", 0.0, 40.0, _f(bilgi.get("h_kdv"), 20.0), 1.0, key=f"{ad}_h_kdv")
            h_ver = hd3.number_input("Kâr vergisi %", 0.0, 60.0, _f(bilgi.get("h_vergi"), 0.0), 1.0, key=f"{ad}_h_ver",
                                     help="Kâr üzerinden ödenecek gelir/kurumlar vergisi. Muhasebecinize sorun; 0 yazarsanız hesaba katılmaz.")
            hmev = kademe_temizle(bilgi.get("hedef_kademe")) or [list(r) for r in VARSAYILAN_HEDEF]
            htablo = pd.DataFrame([{"Alış fiyatı bu TL'ye kadar (boş = üstü hepsi)": r[0], "Hedef net kâr (TL)": r[1]} for r in hmev])
            hduz = st.data_editor(htablo, num_rows="dynamic", hide_index=True, key=f"{ad}_h_t")
            h_kad = kademe_temizle([[(None if r.iloc[0] != r.iloc[0] else r.iloc[0]), r.iloc[1]] for _, r in hduz.iterrows()])
            yeni_h = {"hedef_aktif": h_aktif, "h_kargo": h_kargo, "h_bayi_kargo": h_bayi, "h_ek_gider": h_ek,
                      "h_komisyon": h_kom, "h_kdv": h_kdv, "h_vergi": h_ver,
                      "hedef_kademe": h_kad or [list(r) for r in VARSAYILAN_HEDEF]}
            if any(bilgi.get(k) != v for k, v in yeni_h.items() if k != "hedef_kademe") or kademe_temizle(bilgi.get("hedef_kademe")) != kademe_temizle(yeni_h["hedef_kademe"]):
                eski_aktif = bool(bilgi.get("hedef_aktif"))
                bilgi.update(yeni_h)
                ayar_yaz(ayarlar)
                if h_aktif or eski_aktif:
                    n_f = fiyat_yeniden_hesapla(ad, bilgi)
                    st.success(f"Kaydedildi. {n_f:,} ürünün satış fiyatı yeniden hesaplandı. Pazar yerlerine göndermek için 'Tüm Stok/Fiyatları Güncelle'ye basın.")
                else:
                    st.success("Kaydedildi (hedef net kâr yöntemi kapalı).")
            ornek_alis = pd.Series([50.0, 100.0, 300.0, 1000.0, 5000.0, 20000.0])
            if bilgi.get("hedef_aktif"):
                ornek_satis = hedef_fiyat(ornek_alis, bilgi)
                yontem = "Hedef net kâr"
            else:
                ornek_marj = kademeli_marj(ornek_alis, bilgi.get("kademe") if bilgi.get("kademe_aktif") else None, _f(bilgi.get("marj"), 30.0))
                ornek_satis = (ornek_alis * (1 + ornek_marj / 100) + _f(bilgi.get("sabit_ek"))).round(2)
                yontem = "Şu anki marj/kargo"
            ornek_net = net_kar_hesapla(ornek_satis, ornek_alis, bilgi)
            st.caption(f"Örnek hesap ({yontem} yöntemi). Net kâr: komisyon, kargo, KDV ve vergi düşüldükten sonra kalan tutar.")
            st.dataframe(pd.DataFrame({"Alış (TL)": ornek_alis, "Satış (TL)": ornek_satis, "Net kâr (TL)": ornek_net}), hide_index=True)
            if (ornek_net < 0).any():
                st.error("Bazı alış fiyatlarında bu ayarla ZARAR ediyorsunuz (Net kâr negatif). Hedef net kâr yöntemini açın ya da marjı artırın.")

            if gen(st.button, "💲 Fiyatları şimdi yeniden hesapla", key=f"{ad}_fiyat_hesapla",
                   help="Kayıtlı alış fiyatlarından, yukarıdaki güncel marj/kargo/kademe ile satış fiyatlarını yeniden hesaplar. XML indirmez, hızlıdır."):
                n_f = fiyat_yeniden_hesapla(ad, bilgi)
                st.success(f"{n_f:,} ürünün satış fiyatı güncel ayarla yeniden hesaplandı. Pazar yerlerine göndermek için pazar yerinin işlemler sayfasında 'Tüm Stok/Fiyatları Güncelle'ye basın.")


def ayarlari_geri_yukle(veri_y):
    if not isinstance(veri_y, dict):
        raise ValueError("Dosya bir JSON nesnesi olmalı.")
    for k in VARSAYILAN:  # yalnızca bilinen alanlar geri yüklenir
        if k == "kimlik" and isinstance(veri_y.get(k), dict):
            for ka in KIMLIK_ALANLARI:
                if isinstance(veri_y[k].get(ka), str) and veri_y[k][ka].strip():
                    ayarlar["kimlik"][ka] = veri_y[k][ka]
        elif k in veri_y and isinstance(veri_y[k], type(VARSAYILAN[k])):
            ayarlar[k] = veri_y[k]
    ayar_yaz(ayarlar)


def yedek_isaretle():
    ayarlar["son_yedek"] = simdi_tr().strftime("%Y-%m-%d %H:%M")
    ayar_yaz(ayarlar)


def fiyat_sistemi_paneli():
    st.subheader("💰 Fiyatlandırma (tüm pazar yerleri)")
    fs = dict(FIYAT_VARSAYILAN, **(ayarlar.get("fiyat_sistemi") or {}))
    st.caption("Satış fiyatı = (alış + sabit gider + net kâr) ÷ (1 − komisyon). Net kâr, kargo, komisyon ve diğer masraflar çıktıktan sonra cebinde kalan paradır. "
               "Alış fiyatı belirli bir sınıra kadar yüzde ile, sınırın üstünde aşağıdaki tablodaki net kâr ile hesaplanır; tablodaki noktaların arası otomatik doldurulur. "
               "Açıkken tüm pazarlara bu hesapla fiyat gider.")
    aktif = st.checkbox("Bu fiyat sistemini kullan", value=bool(fs.get("aktif")), key="fs_aktif")
    c1, c2, c3 = st.columns(3)
    gider = c1.number_input("Sabit gider ₺ (kargo + diğer masraflar)", 0.0, 3000.0, _f(fs.get("gider"), 140.0), 5.0, key="fs_gider")
    yuzde = c2.number_input("Net kâr % (alış fiyatının)", 0.0, 300.0, _f(fs.get("net_kar_yuzde"), 30.0), 1.0, key="fs_yuzde")
    siniri = c3.number_input("Yüzde şu alış fiyatına kadar geçerli ₺", 1.0, 100000.0, _f(fs.get("yuzde_siniri"), 1000.0), 100.0, key="fs_sinir")
    st.markdown(f"**{siniri:,.0f} ₺ üstündeki ürünler için net kâr tablosu** (alış fiyatı → cebe kalacak net kâr; satır ekleyip silebilirsin)")
    tb = pd.DataFrame(ust_kademe_temizle(fs.get("ust_kademe")) or UST_KADEME_VARSAYILAN, columns=["Alış fiyatı ₺", "Net kâr ₺"])
    tb = st.data_editor(tb, num_rows="dynamic", hide_index=True, key="fs_ust", use_container_width=True)
    ust_k = ust_kademe_temizle(tb.values.tolist())
    st.markdown("**Tedarikçiye göre net kâr %** (boş bırakılan genel yüzdeyi kullanır)")
    ted_ad = sorted((ayarlar.get("tedarikciler") or {}).keys())
    yz_eski = fs.get("tedarikci_yuzde") or {}
    td = st.data_editor(pd.DataFrame({"Tedarikçi": ted_ad, "Net kâr %": [(_f(yz_eski[t]) if t in yz_eski else None) for t in ted_ad]}),
                        hide_index=True, disabled=["Tedarikçi"], key="fs_ted", use_container_width=True)
    st.markdown("**Pazar yerine göre komisyon** (kampanya olan pazarda kâr çarpanını düşür; 100 = olduğu gibi)")
    pz_eski = fs.get("pazar") or {}
    pids = list(PAZAR.keys())
    pd_ = st.data_editor(pd.DataFrame({"Pazar": [PAZAR_AD.get(p_, p_) for p_ in pids],
                                       "Komisyon %": [_f((pz_eski.get(p_) or {}).get("komisyon"), 25.0 if p_ == "ptt" else 20.0) for p_ in pids],
                                       "Kâr çarpanı %": [_f((pz_eski.get(p_) or {}).get("carpan"), 100.0) for p_ in pids]}),
                         hide_index=True, disabled=["Pazar"], key="fs_pazar", use_container_width=True)
    yeni = {"aktif": aktif, "gider": gider, "net_kar_yuzde": yuzde, "yuzde_siniri": siniri, "ust_kademe": ust_k,
            "tedarikci_yuzde": {str(r["Tedarikçi"]): float(r["Net kâr %"]) for _, r in td.iterrows() if pd.notna(r["Net kâr %"])},
            "pazar": {p_: {"komisyon": float(pd_.iloc[i]["Komisyon %"]), "carpan": float(pd_.iloc[i]["Kâr çarpanı %"])} for i, p_ in enumerate(pids)}}
    st.markdown("**Hesap tablosu** (seçtiğin pazar için; kaydetmeden önce kontrol et)")
    sec_p = st.selectbox("Pazar", pids, format_func=lambda x: PAZAR_AD.get(x, x), key="fs_ornek_pazar")
    ornek = sorted(set([50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000] + [int(r[0]) for r in ust_k] + [1500, 2500]))
    sat, net = fiyat_sistemi_hesapla(ornek, None, sec_p, yeni)
    kom_oran = _f(((yeni["pazar"].get(sec_p)) or {}).get("komisyon"), 20.0)
    st.dataframe(pd.DataFrame({"Alış ₺": ornek, "Net kâr ₺": net.round(0).values, "Kargo+gider ₺": [gider] * len(ornek),
                               "Komisyon ₺": (sat * kom_oran / 100).round(0).values, "Satış ₺": sat.values,
                               "Satış / alış": (sat / pd.Series(ornek, dtype=float)).round(2).values}), hide_index=True)
    zk = st.checkbox("🛡️ Zarar koruması: satış fiyatı alış (bayi) fiyatına yakın ya da altındaysa o ürünün stoğunu 0 gönder",
                     value=bool(ayarlar.get("zarar_korumasi", True)), key="fs_zarar")
    if st.button("💾 Fiyat sistemini kaydet", key="fs_kaydet", type="primary"):
        ayarlar["fiyat_sistemi"] = yeni
        ayarlar["zarar_korumasi"] = bool(zk)
        ayar_yaz(ayarlar)
        kv_yaz("fiyat_sistemi_yedek", yeni)
        st.success("Kaydedildi. Aşağıdaki düğmeyle tüm pazarlara hemen gönderebilirsin.")
    toplu_stok_fiyat_paneli("fiyat")
    st.divider()


def genel_ayarlar(sifre):
    fiyat_sistemi_paneli()
    st.subheader("🔔 Bildirim (Telegram)")
    st.caption("Stoksuz satış riski, şüpheli XML ve siparişte stok sorunu için telefona anında haber verir. Telegram'da @BotFather ile bot "
               "oluşturup token'ı, bota bir mesaj atıp chat ID'nizi girin. Alternatif: TELEGRAM_TOKEN ve TELEGRAM_CHAT ortam değişkenleri.")
    with st.form("telegram_form"):
        tk_ = st.text_input("Bot token", value=ayarlar["kimlik"].get("telegram_token", ""), type="password")
        ch_ = st.text_input("Chat ID", value=ayarlar["kimlik"].get("telegram_chat", ""))
        if gen(st.form_submit_button, "💾 Kaydet", type="primary"):
            ayarlar["kimlik"]["telegram_token"] = tk_.strip()
            ayarlar["kimlik"]["telegram_chat"] = ch_.strip()
            ayar_yaz(ayarlar)
            st.success("Kaydedildi.")
    if gen(st.button, "📨 Test bildirimi gönder", key="tg_test"):
        if bildir("Test bildirimi: ŞahEntegre bildirimleri çalışıyor."):
            st.success("Gönderildi.")
        else:
            st.error("Gönderilemedi. Token ve Chat ID'yi kontrol edin (önce bota bir mesaj atmış olmalısınız).")
    st.divider()
    st.subheader("🚫 Kara liste")
    st.caption("Her satıra bir kelime. Adı, kategorisi veya barkodu bu kelimeyi içeren ürünler yeni ürün olarak HİÇBİR pazara gönderilmez; "
               "pazarda zaten varsa stok/fiyat güncellemesinde stoğu 0 yapılır (satıştan kalkar).")
    kl = st.text_area("Yasaklı kelimeler", value=str(ayarlar.get("kara_liste", "") or ""), height=120, key="kara_liste_alan")
    if gen(st.button, "💾 Kara listeyi kaydet", key="kara_kaydet"):
        ayarlar["kara_liste"] = kl
        ayar_yaz(ayarlar)
        st.success("Kara liste kaydedildi.")
    st.divider()

    st.subheader("💾 Yedekleme")
    if ayarlar.get("son_yedek"):
        st.caption(f"Son indirilen yedek: {ayarlar['son_yedek']}")
    else:
        st.warning("Henüz yedek almadınız. Sunucu yeniden başlarsa ayarlarınız/anahtarlarınız silinebilir; yedek indirip güvenli bir yerde saklayın.")
    if bulut_yedek_ayari():
        st.success("☁️ Otomatik bulut yedeği AÇIK: ayarlar ve kategori eşleştirmeleri her kayıtta ve her senkronda şifreli olarak özel gist'e yedeklenir; sunucu sıfırlanırsa kendiliğinden geri yüklenir.")
        if gen(st.button, "☁️ Şimdi bulut yedeği al", key="bulut_yedek_simdi"):
            if bulut_yedek_gonder(zorla=True):
                st.success("Yedeklendi.")
            else:
                st.error("Yedeklenemedi (ayrıntı aşağıda).")
        _bd = _BULUT_DURUM
        if _bd.get("ok") is True:
            st.caption(f"Son başarılı yedek: {_bd['zaman']} · {_bd['kb']:,} KB · {_bd['kv']:,} kayıt (kategori/eşleşme/durum)")
        elif _bd.get("ok") is False:
            st.error(f"Son yedek BAŞARISIZ ({_bd['zaman']}): HTTP {_bd.get('kod')} {_bd.get('hata')}")
        else:
            st.caption("Bu oturumdan beri henüz yedek denenmedi; 'Şimdi bulut yedeği al'a basarak sınayın.")
        if _yerel_ayar_bos():
            st.warning("Bu sunucuda yerel ayarlar boş görünüyor. Bulut yedeği YEDEK_PAROLA ile şifrelidir; yedek alınırken kullanılan ESKİ parola Secrets'ta olmalı. "
                       "Gerekirse YEDEK_PAROLA'yı geçici olarak eski değere döndürüp geri yükleyin, sonra yeni parolaya geçip yeniden yedek alın.")
            if gen(st.button, "♻️ Bulut yedeğinden geri yükle", key="bulut_geri_simdi"):
                _ok2, _m2 = bulut_yedek_geri_yukle()
                (st.success if _ok2 else st.error)(_m2)
                if _ok2:
                    st.rerun()
    else:
        st.warning("☁️ Otomatik bulut yedeği KAPALI: Streamlit Cloud'da Reboot/yeni yüklemede ayarlar silinir. "
                   "Streamlit Secrets'a YEDEK_GITHUB_TOKEN, YEDEK_GIST_ID, YEDEK_PAROLA ekleyerek açın (adımlar sohbette).")
    st.markdown("**🔐 Şifreli TAM yedek (API anahtarları, tedarikçiler, kategori eşleştirmeleri, tüm ayarlar)**")
    try:
        import cryptography  # noqa: F401
        sifreleme_var = True
    except ImportError:
        sifreleme_var = False
        st.error("Şifreli yedek için 'cryptography' paketi gerekli (requirements.txt içinde var; sunucuyu yeniden başlatın).")
    if sifreleme_var:
        p1 = st.text_input("Yedek parolası (en az 8 karakter)", type="password", key="yedek_p1")
        p2 = st.text_input("Yedek parolası (tekrar)", type="password", key="yedek_p2")
        if p1 and (len(p1) < 8 or p1 != p2):
            st.info("Parola en az 8 karakter olmalı ve iki alan aynı olmalı.")
        elif p1:
            st.download_button("⬇️ Şifreli yedeği indir", yedek_sifrele(ayarlar, p1),
                               f"sahentegre_sifreli_yedek_{simdi_tr():%Y%m%d}.json", "application/json",
                               on_click=yedek_isaretle)
            st.caption("Parolayı kaybederseniz yedek açılamaz; parola bu dosyada saklanmaz.")
    guvenli = {k: v for k, v in ayarlar.items() if k != "kimlik"}
    guvenli["kimlik"] = {}
    st.download_button("📄 Yedek (API anahtarları HARİÇ, şifresiz)", json.dumps(guvenli, ensure_ascii=False, indent=2).encode("utf-8"),
                       "sahentegre_yedek.json", "application/json")

    yuklenen = st.file_uploader("♻️ Yedek dosyasını geri yükle (.json — şifreli veya düz)", type="json", key="yedek_yukle")
    geri_parola = st.text_input("Şifreli yedekse parolası", type="password", key="yedek_geri_parola")
    if yuklenen is not None and st.button("Geri Yükle", key="yedek_btn"):
        try:
            ham = yuklenen.getvalue()
            veri_y = json.loads(ham.decode("utf-8"))
            if isinstance(veri_y, dict) and veri_y.get("sahentegre_yedek"):
                if not geri_parola:
                    raise ValueError("Bu yedek şifreli; parolayı girin.")
                veri_y = yedek_coz(ham, geri_parola)
            ayarlari_geri_yukle(veri_y)
            st.success("Geri yüklendi.")
            st.rerun()
        except Exception as e:
            st.error(f"Hata: {e}")


def gunluk_sayfasi():
    with closing(baglan()) as c:
        lg = pd.read_sql("SELECT zaman, tedarikci, durum, mesaj FROM senkron_log ORDER BY id DESC LIMIT 200", c)
    if lg.empty:
        st.info("Kayıt yok.")
    else:
        gen(st.dataframe, lg, hide_index=True)


def atlama_nedenleri(df, pid):
    """Gonderilemeyen urunlerin nedenlerini sayar (kullaniciya gostermek icin)."""
    pa = pa_al(ayarlar, pid)
    say = {}

    def ekle(k):
        say[k] = say.get(k, 0) + 1

    for r in kayit_listesi(df):
        if not str(r.get("gorsel", "")).strip():
            ekle("görseli yok")
        elif not str(r.get("gorsel", "")).strip().lower().startswith("http"):
            ekle("görsel adresi geçersiz (http/https değil)")
        if _f(r.get("satis_fiyati")) <= 0:
            ekle("fiyatı 0")
        cat = kat_sec(pa, ayarlar, r.get("kategori"), pid, r.get("barkod"))
        if not cat:
            ekle("kategorisi eşleştirilmemiş (varsayılan kategori kapalı)")
        elif pid == "trendruum" and not objectid_mi(cat):
            ekle("kategori ID geçersiz (24 karakter olmalı)")
        if pid == "trendruum":
            _b = tedarikci_marka(ayarlar, r.get("tedarikci"), "trendruum", "brand_id", trendruum_ayar(ayarlar)[0])
            if not objectid_mi(_b) and not objectid_mi(trendruum_ayar(ayarlar)[0]):
                ekle("marka ID geçersiz/boş")
            if not sabit_barkod(str(r.get("barkod", "")).strip(), trendruum_ayar(ayarlar)[2]):
                ekle("barkodu yok (geçici barkod kapalı)")
        if pid == "idefix":
            if not idefix_barkod(str(r.get("barkod", "")).strip(), ayarlar):
                ekle("geçerli barkodu yok (8-14 haneli rakam değil; 'stok kodunu barkod yerine kullan' ayarı kapalı)")
            if cat and not str(cat).strip().isdigit():
                ekle("kategori ID sayı değil (İdefix kategori ID'si rakamdır)")
            _bi = _i(tedarikci_marka(ayarlar, r.get("tedarikci"), "idefix", "brand_id", pa.get("brand_id")))
            if _bi <= 0:
                ekle("Marka ID boş (İdefix ayarlarında Marka ID girilmemiş)")
        if pid == "pazarama":
            _bp = tedarikci_marka(ayarlar, r.get("tedarikci"), "pazarama", "brand_id", pa.get("brand_id"))
            if not guid_mi(_bp) and not guid_mi(pa.get("brand_id")):
                ekle("Marka ID boş/geçersiz (Pazarama ayarlarında Marka ID girilmemiş)")
            if cat and not guid_mi(cat):
                ekle("kategori ID geçersiz (Pazarama kategori ID'si uzun kimlik kodu olmalı)")
    return ", ".join(f"{k}: {v}" for k, v in say.items())


def ilk_gonderilebilir(df, pid, uretici, en_fazla=500):
    """Test modunda listenin ilk degil, gonderilebilen ilk urununu bulur."""
    for i in range(min(len(df), en_fazla)):
        satir = df.iloc[[i]]
        liste, _ = uretici(satir, ayarlar)
        if liste:
            return satir, i
    return None, -1


def kategori_secimi_uygula(pid, df, varsayilan_isaret=True):
    """Gonderilecek kategorileri alt alta isaretlettirir; df'yi buna gore suzer."""
    if df.empty or "kategori" not in df.columns:
        return df
    pa = pa_al(ayarlar, pid)
    esl = pa.get("kategori_eslesme") or {}
    varsayilan = bool(pa.get("varsayilan_kategori_kullan"))
    ana = df["kategori"].fillna("").astype(str).map(lambda k: k.split(">>>")[0].strip())
    adet = ana[ana != ""].value_counts()
    gosterilen = [k for k in adet.index if varsayilan or esl.get(k)]
    eslesmeyen = [k for k in adet.index if k not in gosterilen]
    if eslesmeyen:
        st.caption(f"{len(eslesmeyen)} kategori ({int(adet[eslesmeyen].sum())} ürün) pazar yeri kategorisine eşleştirilmediği için listede yok ve gönderilmez.")
    if not gosterilen:
        st.warning("Eşleştirilmiş kategori yok. Genel Ayarlar > Kategori eşleştirme bölümünden eşleştirin.")
        return df.iloc[0:0]
    st.markdown("**Gönderilecek kategoriler**")
    tumu = st.checkbox("Tüm kategorileri işaretle", value=varsayilan_isaret, key=f"{pid}_kat_tumu_{varsayilan_isaret}")
    tablo = pd.DataFrame({
        "Gönder": [bool(tumu)] * len(gosterilen),
        "Kategori": gosterilen,
        "Ürün": [int(adet[k]) for k in gosterilen],
        "Eşleşme": ["Kayıtlı" if esl.get(k) else "Varsayılan" for k in gosterilen],
    })
    duz = st.data_editor(tablo, hide_index=True, height=min(420, 40 + 35 * len(tablo)),
                         disabled=["Kategori", "Ürün", "Eşleşme"], key=f"{pid}_kat_ed_{bool(tumu)}")
    secilen = set(duz.loc[duz["Gönder"], "Kategori"])
    st.caption(f"{len(secilen)}/{len(gosterilen)} kategori işaretli. Yalnızca işaretlenenler gönderilir.")
    if not secilen:
        st.info("Göndermek istediğiniz kategorilerin 'Gönder' kutusunu işaretleyin.")
    return df[ana.isin(secilen).values]


CINSIYET_KELIME = {"kadin", "erkek", "cocuk", "unise", "bebek", "bayan", "genel", "kiz", "genc"}


def _kat_kelimeler(t):
    t = html.unescape(str(t or "")).replace("&", " ")
    return kat_belirtec(t) - {"amp"}


_CINS_ONB = {}
_CINS_ANLAM = {"kadin": "kadin", "bayan": "kadin", "kadın": "kadin", "erkek": "erkek", "bay": "erkek", "bebek": "bebek", "cocuk": "cocuk", "çocuk": "cocuk", "kiz": "kiz", "kız": "kiz"}


def kat_cinsiyet_haritasi():
    """Ayarlar'daki 'T-Shirt=Erkek' satırlarından {tedarikçi ana kategorisi(küçük harf): cinsiyet kökü}. Başlıkta cinsiyet yazmayan kategoriler için."""
    try:
        metin = str(ayarlar.get("kat_cinsiyet_metin", "") or "")
    except Exception:
        return {}
    if metin in _CINS_ONB:
        return _CINS_ONB[metin]
    h = {}
    for satir in metin.splitlines():
        if "=" not in satir:
            continue
        k, v = satir.rsplit("=", 1)
        g = _CINS_ANLAM.get(tr_norm(v.strip()).translate(str.maketrans("ç", "c")))
        if k.strip() and g:
            h[tr_norm(k.strip())] = g
    _CINS_ONB.clear()
    _CINS_ONB[metin] = h
    return h


def urun_belirtec(ad, kat):
    """Ürünün başlık+kategori kelime kümesi. Başlıkta/kategoride cinsiyet yoksa ve o kategori için varsayılan cinsiyet tanımlıysa ona eklenir."""
    kat = str(kat or "")
    _tk = kat_belirtec(ad)
    T = _tk | kat_belirtec(kat.replace(">>>", " "))
    if "soket" in T and "soket" not in _tk and (_tk & {"kulot", "tayt", "konc", "termal", "dizal", "dizus", "dizal"}):
        T = T - {"soket"}  # başlık külotlu/tayt/konç diyorsa, kategoriden gelen 'çorap→soket' varsayımı uygulanmaz
    h = kat_cinsiyet_haritasi()
    if h and not _cinsiyet_kumesi(T):
        g = h.get(tr_norm(kat.split(">>>")[0].strip()))
        if g:
            T = T | {g}
    return T


def ted_kat_makul(ted, d, belirsiz):
    """Tedarikçi KATEGORİSİ → pazar yaprağı eşleşmesi makul mü? (1) Yaprak cinsiyetliyse ve aynı adlı kardeş yapraklar farklı cinsiyetteyse
    (Erkek/Kadın/Bebek Mont) cinsiyet belli olmadan seçilemez. (2) Tedarikçi kategorisinin SON kelimesi (ürün tipi) yaprak adında olmalı
    ('Fantazi Gecelik' → 'Fantazi' müzik türü olamaz)."""
    ted = str(ted)
    parca = ted.split(">>>")
    Tk = kat_belirtec(ted.replace(">>>", " "))
    g = kat_cinsiyet_haritasi().get(tr_norm(parca[0].strip()))
    if g and not _cinsiyet_kumesi(Tk):
        Tk = Tk | {g}
    kc, pc = _cinsiyet_kumesi(d.get("tum") or set()), _cinsiyet_kumesi(Tk)
    if kc:
        if pc and not (pc & kc):
            return False
        if not pc and len(belirsiz.get(frozenset(d["son"] - CINSIYET_KELIME), ())) > 1:
            return False
    kel = html.unescape(parca[-1]).replace("&", " ").split()
    if kel:
        bas = kat_belirtec(kel[-1])  # 'T-Shirt' tek kelime olarak kalır
        if bas and not (bas & d["son"]):
            return False
    return True


def cinsiyet_belirsizligi(dug):
    h = {}
    for d in dug:
        kc = _cinsiyet_kumesi(d.get("tum") or set())
        if kc:
            h.setdefault(frozenset(d["son"] - CINSIYET_KELIME), set()).add(frozenset(kc))
    return h


_BAGLAM_ONB = _P("_BAGLAM_ONB", lambda: {})
GENEL_UST_KELIME = {"giyim", "akses", "urunl", "genel", "kate"}  # her yerde geçen, ayırt edici olmayan üst kategori kelimeleri (5 harfli kök)


def _kat_ad_norm(t):
    m = tr_norm(html.unescape(str(t or ""))).translate(str.maketrans("çğöşü", "cgosu")).strip()
    m = re.sub(r"\bt\s*[-/]?\s*shirt", "tshirt", m)  # 'T-Shirt', 'T shirt', 'T/ shirt'
    m = re.sub(r"\bfantezi", "fantazi", m)
    m = re.sub(r"\bcorab(?=[a-z]*\b)", "corap", m)
    m = re.sub(r"\b(?:parfumlu|kokulu|bilekli)\b", " ", m)
    m = re.sub(r"\btriko\b", "kazak", m)
    m = m.replace("tisort", "tshirt")  # Tişört = T-Shirt (tam kelime kontrolleri için tek yazım)
    return m.replace("sweat shirt", "sweatshirt")


def baglam_onhazirla(dugumler):
    """Her uç kategori için: (serbest_mi, [üst kategori kelime kümeleri]).
    Tek kelimelik ya da birden çok yerde geçen adlar ('Aksesuarlar', 'Kamera', 'Çorap') başlıkta/kategoride geçse bile TEK BAŞINA yetmez;
    üst kategorilerinden biri de metinde geçmeli. Yalnızca özgül (benzersiz, en az 2 kelimeli) adlar tek başına yeter."""
    k = (id(dugumler), len(dugumler), str(dugumler[0].get("ID")) if dugumler else "", str(dugumler[-1].get("ID")) if dugumler else "")
    o = _BAGLAM_ONB.get("k")
    if o and o[0] == k:
        return o[1]
    say = Counter(_kat_ad_norm(str(d["yol"]).split(">")[-1]) for d in dugumler)
    df_ = Counter(t for d in dugumler for t in set(d["son"]))  # her kelime kökü kaç uç kategori adında geçiyor
    on = []
    for d in dugumler:
        p = [x.strip() for x in str(d["yol"]).split(">")]
        leaf = p[-1]
        benzersiz = say[_kat_ad_norm(leaf)] <= 1
        serbest = benzersiz and len(_kat_kelimeler(leaf)) >= 2
        ancs = [a for a in (_kat_kelimeler(x) - GENEL_UST_KELIME for x in p[1:-1]) if a]
        nadir = benzersiz and bool(d["son"]) and all(df_[t] <= 10 and len(t) >= 4 for t in d["son"])  # ayırt edici, nadir kelimeli ad ('Pense', 'Tornavida')
        on.append((serbest, ancs, benzersiz, nadir))
    _BAGLAM_ONB["k"] = (k, on)
    return on


def baglam_uygun(on_i, T):
    serbest, ancs = on_i[0], on_i[1]
    return serbest or any(a <= T for a in ancs)


def ptt_kategori_uyumu(ted, pazar_yol):
    """Tedarikçi kategorisi ile PTT kategorisi birbirine uyuyor mu? (cinsiyet kelimeleri sayılmaz)
    A) PTT kategori adındaki tüm kelimeler tedarikçi kategorisinde geçiyorsa (PTT 'Çorap' ⊆ 'Yoga Çorap')
    B) tedarikçinin (en az 2) kelimesi PTT adının içinde tamamen geçiyorsa ('İç Giyim' ⊆ 'Termal İç Giyim')."""
    t = _kat_kelimeler(ted)
    tg = t - CINSIYET_KELIME
    son = _kat_kelimeler(str(pazar_yol).split(">")[-1]) - CINSIYET_KELIME
    if not son or not tg:
        return False
    if son <= t:
        return True
    return len(tg) >= 2 and tg <= son


def ptt_kategori_bul(ted, dugumler):
    """(ID, yol, aday_mi) döner. Önce kesin uyum (ptt_kategori_uyumu), yoksa eski benzerlik; yoksa en yakın ZAYIF aday."""
    t = _kat_kelimeler(ted)
    en, en_puan = None, -1
    _on = baglam_onhazirla(dugumler)
    for _j, d in enumerate(dugumler):
        if not ptt_kategori_uyumu(ted, d["yol"]) or not baglam_uygun(_on[_j], t):
            continue
        son = _kat_kelimeler(d["yol"].split(">")[-1]) - CINSIYET_KELIME
        ust = _kat_kelimeler(">".join(d["yol"].split(">")[:-1]))
        puan = len(son) * 10 + len(t & ust) * 3 - len(d["yol"]) / 1000.0  # özgül ad + üst yolda cinsiyet/tür uyumu
        if puan > en_puan:
            en, en_puan = d, puan
    if en:
        return en["ID"], en["yol"], False
    i, y, g = kategori_oner(ted, dugumler)
    if i and g in ("yuksek", "orta") and ptt_kategori_uyumu(ted, y) and any(
            baglam_uygun(_on[_j], t) for _j, d in enumerate(dugumler) if str(d["ID"]) == str(i)):
        return i, y, False
    # zayıf aday: cinsiyet dışı ortak kelime sayısı en yüksek uç kategori (yalnızca bilgi için)
    tg = t - CINSIYET_KELIME
    zayif, zp = None, 0
    for d in dugumler:
        ortak = len(tg & (_kat_kelimeler(d["yol"].split(">")[-1]) - CINSIYET_KELIME))
        if ortak > zp:
            zayif, zp = d, ortak
    return (zayif["ID"], zayif["yol"], True) if zayif else ("", "", True)


def ptt_kategori_adi(ayar, cid, dugum_ad):
    """Bir PTT kategori ID'sinin adı: önce PTT'den sorar, olmazsa yüklü listeden."""
    try:
        kod, j, _h = ptt_kategori_getir(ayar, cid)
        dz = ptt_kategori_duzlestir(j) if (kod == 200 and j is not None) else []
        ad = next((x["Kategori"] for x in dz if x["ID"] == str(cid)), "")
        if ad:
            return ad
    except Exception:
        pass
    return dugum_ad.get(str(cid), "")


def ptt_otomatik_esle(ayar, df):
    """Gönderilecek ürünlerin XML kategorilerini PTT kategorilerine otomatik bağlar ve DOĞRULAR.
    Mevcut eşleştirmeler de kontrol edilir: PTT'deki adı tedarikçi kategorisiyle uyuşmayanlar düzeltilir/silinir."""
    import concurrent.futures as cf
    pa = pa_al(ayar, "ptt")
    esl = dict(pa.get("kategori_eslesme") or {})
    ana = df["kategori"].fillna("").astype(str).map(lambda k: k.split(">>>")[0].strip())
    adet = ana[ana != ""].value_counts()
    oncelik = set()
    for k_ in adet.index:
        oncelik |= (_kat_kelimeler(k_) - CINSIYET_KELIME)
    dugumler, tamam, kalan = ptt_tarama(ayar, oncelik)
    dugum_ad = {d["ID"]: d["yol"] for d in dugumler}
    aday = {k: ptt_kategori_bul(k, dugumler) for k in adet.index}
    istenen = {str(esl[k]) for k in adet.index if esl.get(k)} | {a_[0] for a_ in aday.values() if a_[0] and not a_[2]}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        adlar = dict(zip(istenen, ex.map(lambda c: ptt_kategori_adi(ayar, c, dugum_ad), istenen)))

    def uyar(k, cid):
        ad = adlar.get(str(cid), "")
        return bool(ad) and ptt_kategori_uyumu(k, ad)

    satirlar = []
    for k in adet.index:
        eski = str(esl.get(k, "") or "")
        i, y, zayif = aday[k]
        if eski and uyar(k, eski):
            sonuc, cid = "Mevcut eşleşme doğru, korundu", eski
        elif i and not zayif and uyar(k, i):
            sonuc, cid = ("Otomatik eşleşti" if not eski else "Yanlıştı, düzeltildi"), i
        else:
            sonuc, cid = (("Henüz bulunamadı: tarama sürüyor, düğmeye tekrar basın" if not tamam else "Eşleşme bulunamadı, GÖNDERİLMEYECEK")
                          if not eski else "Yanlıştı, silindi: GÖNDERİLMEYECEK"), ""
        if cid:
            esl[k] = cid
        else:
            esl.pop(k, None)
        satirlar.append({"Tedarikçi kategorisi": html.unescape(k), "Ürün": int(adet[k]), "PTT ID": cid,
                         "PTT'deki ad": adlar.get(str(cid), "") if cid else "", "Sonuç": sonuc,
                         "En yakın PTT adayı (güvenilmedi)": (f"{i} — {y}" if (not cid and i) else "")})
    pa["kategori_eslesme"] = esl
    pa["varsayilan_kategori_kullan"] = False  # yanlış kategoriye dökülmesin
    ayar_yaz(ayar)
    st.session_state["ptt_tarama_bilgi"] = (tamam, kalan)
    return pd.DataFrame(satirlar)


def ptt_otomatik_panel(df):
    if df.empty or "kategori" not in df.columns:
        return
    with st.container(border=True):
        st.markdown("**🪄 Kategorileri otomatik eşleştir (ID girmeden)**")
        st.caption("XML'deki kategori adına bakıp PTT kategorisini kendisi bulur, PTT'ye sorarak adını doğrular. "
                   "Uyuşmayanlar (ör. çorap → beyaz eşya) düzeltilir ya da gönderilmez. 'Varsayılan kategori' otomatik kapatılır.")
        if gen(st.button, "🪄 Kategorileri otomatik bul, doğrula ve kaydet", key="ptt_oto_tek", type="primary"):
            try:
                with st.spinner("PTT kategorileri taranıyor ve doğrulanıyor (ilk seferde 2-3 dk sürebilir)..."):
                    st.session_state["ptt_oto_sonuc"] = ptt_otomatik_esle(ayarlar, df)
            except Exception as e:
                st.session_state["ptt_oto_sonuc"] = None
                st.error(f"Hata: {e}")
        sn = st.session_state.get("ptt_oto_sonuc")
        if sn is not None and len(sn):
            st.dataframe(sn, hide_index=True)
            tamam_, kalan_ = st.session_state.get("ptt_tarama_bilgi", (True, 0))
            if tamam_:
                st.caption(f"PTT kategori taraması TAMAM: {len(st.session_state.get('ptt_oto_agac') or [])} uç kategori tarandı.")
            else:
                st.warning(f"PTT kategori taraması henüz bitmedi ({len(st.session_state.get('ptt_oto_agac') or [])} uç kategori bulundu, "
                           f"{kalan_} dal sırada). Düğmeye tekrar basın; kaldığı yerden devam eder.")
            gidecek = int(sn.loc[sn["PTT ID"] != "", "Ürün"].sum())
            st.success(f"{gidecek:,} ürün doğrulanmış kategoriyle gidecek; {int(sn['Ürün'].sum()) - gidecek:,} ürün güvenilir eşleşme bulunamadığı için gönderilmeyecek.")


_URETICI_ONB = _P("_URETICI_ONB", lambda: {"anahtar": None, "sonuc": None})
_URETICI_KILIT = _P("_URETICI_KILIT", threading.Lock)


def _icerik_imzasi():
    """Açıklama ve ek görsel tablolarının (satır sayısı, en büyük rowid) imzası."""
    out = []
    try:
        with closing(baglan()) as c:
            for t_ in ("urun_aciklama", "urun_gorsel"):
                try:
                    r_ = c.execute(f"SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(LENGTH(metin)), 0) FROM {t_}" if t_ == "urun_aciklama"
                                   else f"SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(LENGTH(urller)), 0) FROM {t_}").fetchone()
                    out.append(tuple(int(x) for x in r_))
                except Exception:
                    out.append((-1, -1, -1))
    except Exception:
        return None
    return tuple(out)


def icerik_kapsami(df):
    """Gönderilecek ürünlerden kaçının açıklaması / ek görseli panelde kayıtlı? ({tedarikçi: (ürün, açıklamalı, ek görselli)})"""
    sonuc = {}
    try:
        n_ = df.groupby("tedarikci").size().to_dict()
        with closing(baglan()) as c:
            a_ = dict(c.execute("SELECT tedarikci, COUNT(*) FROM urun_aciklama GROUP BY tedarikci").fetchall())
            g_ = dict(c.execute("SELECT tedarikci, COUNT(*) FROM urun_gorsel GROUP BY tedarikci").fetchall())
        for t_, n in n_.items():
            sonuc[str(t_)] = (int(n), int(min(a_.get(t_, 0), n)), int(min(g_.get(t_, 0), n)))
    except Exception:
        pass
    return sonuc


def _uretici_onbellekli(uretici, pid, df, ayar):
    """Pazar ürün listesini (61 bin ürünün kategori kontrolü + paket hazırlığı) her sayfa geçişinde baştan hesaplamamak için
    ürün tablosu ve ayarlar değişmedikçe son sonucu kullanır. Bellek için yalnızca son pazarın sonucu tutulur."""
    if pid == "ptt":  # kategori ağacı dosyada tutulup tarama sürdükçe değiştiği için önbelleklenmez
        return uretici(df, ayar)
    try:
        h = int(pd.util.hash_pandas_object(df[["barkod", "stok", "satis_fiyati"]].astype(str), index=False).sum())
        # açıklama/ek görsel tabloları ve ürün tablosu sürümü de anahtarda: eşleştirme düzeltilip yeniden senkron yapılınca
        # (barkod/stok/fiyat aynı kalsa bile) eski, açıklamasız liste gönderilmesin
        anahtar = (pid, len(df), h, _AYAR_SURUM[0], _urun_tablo_imzasi(), _icerik_imzasi())
    except Exception:
        return uretici(df, ayar)
    if _URETICI_ONB["anahtar"] == anahtar and _URETICI_ONB["sonuc"] is not None:
        liste, atlanan = _URETICI_ONB["sonuc"]
        return list(liste), atlanan
    with _URETICI_KILIT:  # aynı anda birden çok oturum aynı ağır hesabı yapıp işlemciyi (GIL) tüketmesin; ikincisi birincinin sonucunu bekler
        if _URETICI_ONB["anahtar"] == anahtar and _URETICI_ONB["sonuc"] is not None:
            liste, atlanan = _URETICI_ONB["sonuc"]
            return list(liste), atlanan
        sonuc = uretici(df, ayar)
        _URETICI_ONB["anahtar"], _URETICI_ONB["sonuc"] = anahtar, sonuc
    return sonuc


def gonderim_ozeti_paneli(pid, ad):
    """Bu pazara hangi tedarikçiden kaç ürün gönderildi + (isteğe bağlı) pazar yerinin ürün listesi dosyasından durum özeti."""
    with st.expander(f"📊 {ad} gönderim özeti (hangi bayiden kaç ürün gitti, durumları)", expanded=False):
        try:
            _df = urunleri_oku()
        except Exception as e_:
            st.error(f"Ürünler okunamadı: {e_}")
            return
        if _df.empty or "tedarikci" not in _df.columns:
            st.info("Sistemde ürün yok (bayileri senkronlayın).")
            return
        _snd = {str(x) for x in (kv_oku(f"olusturuldu:{pid}", []) or [])}
        _onek = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
        if _onek:  # HB kayıtları SKU önekiyle (ör. K2-) tutulur; sistem kodlarıyla eşleşsin diye öneksiz halleri de eklenir
            _snd |= {k[len(_onek):] for k in _snd if k.startswith(_onek)}
        _d = _df[["barkod", "tedarikci"]].copy()
        _d["barkod"] = _d["barkod"].astype(str)
        _d["gonderilmis"] = _d["barkod"].isin(_snd)
        _t = _d.groupby("tedarikci").agg(**{"Sistemdeki ürün": ("barkod", "size"), "Gönderilmiş": ("gonderilmis", "sum")}).reset_index()
        _t["Gönderilmeyi bekleyen"] = _t["Sistemdeki ürün"] - _t["Gönderilmiş"]
        _t = _t.rename(columns={"tedarikci": "Bayi / tedarikçi"})
        st.dataframe(_t, use_container_width=True, hide_index=True)
        _sistemde_yok = len(_snd - set(_d["barkod"]))
        st.caption(f"Panelin 'gönderilmiş' kaydında toplam {len(_snd):,} kod var; bunlardan {_sistemde_yok:,} tanesi şu an sistemdeki ürünlerde yok (tedarikçi senkronlanmamış ya da ürün kalkmış olabilir). "
                   "Not: 'Gönderilmiş', pazara iletilen demektir; pazarın onayladığı/reddettiği anlamına gelmez. Onay/ret durumunu aşağıdan pazar listesiyle görün.")
        st.markdown("**Onay / ret durumu:** pazar yerinden indirdiğiniz ürün listesini (Excel/CSV) yükleyin.")
        _f = st.file_uploader(f"{ad} ürün listesi", type=["xlsx", "csv"], key=f"{pid}_ozet_dosya")
        if _f is None:
            return
        try:
            _x = pd.read_csv(_f, dtype=str).fillna("") if _f.name.lower().endswith(".csv") else pd.read_excel(_f, dtype=str).fillna("")
            _x.columns = [str(c).strip() for c in _x.columns]
            _kc = next((c for c in _x.columns if any(a_ in tr_norm(c) for a_ in ("stok kodu", "stockcode", "vendorstockcode", "sku", "barkod", "barcode"))), None)
            _sc = next((c for c in _x.columns if any(a_ in tr_norm(c) for a_ in ("urun statusu", "statu", "durum", "status"))), None)
            if not _kc:
                st.error("Dosyada 'Stok Kodu' benzeri bir sütun bulunamadı.")
                return
            _x["kod_"] = _x[_kc].astype(str).str.strip()
            if _onek:
                _x["kod_"] = _x["kod_"].map(lambda k_: k_[len(_onek):] if k_.startswith(_onek) else k_)
            _map = dict(zip(_d["barkod"], _d["tedarikci"]))
            def _bayi(k):
                if k in _map:
                    return _map[k]
                for on_, ad_ in (("AKYI-", "Akıllı Bayi (sistemde yok)"), ("HS", "Hepsi Bayi (sistemde yok)"), ("CX-", "Çorap (sistemde yok)"), ("KCR-", "Çorap (sistemde yok)"), ("ECR-", "Çorap (sistemde yok)"), ("CLZ", "Colezium (sistemde yok)")):
                    if k.upper().startswith(on_):
                        return ad_
                return "Bilinmeyen"
            _x["Bayi / tedarikçi"] = _x["kod_"].map(_bayi)
            _x["Durum"] = _x[_sc] if _sc else "(durum sütunu yok)"
            _p = pd.crosstab(_x["Bayi / tedarikçi"], _x["Durum"], margins=True, margins_name="TOPLAM")
            st.dataframe(_p, use_container_width=True)
            st.caption(f"Dosyada {len(_x):,} ürün var. Durum sütunu: {_sc or 'bulunamadı'}.")
        except Exception as e_:
            st.error(f"Liste okunamadı: {e_}")


def toplu_urun_paneli(pid):
    """Ürün OLUŞTURMA (N11, İdefix, Trendruum)."""
    ad = PAZAR_AD[pid]
    if not pazar_bagli(ayarlar, pid):
        st.warning(f"{ad} API bilgileri eksik. 'Genel Ayarları' sayfasından girin.")
        return
    st.info("Marka/kategori/KDV ayarları ve kategori eşleştirmesi için 'Genel Ayarları' sayfasını kullanın.")
    gonderim_ozeti_paneli(pid, ad)
    df = secili_urunler(urunleri_oku(), pid, kalici=True)
    huni = [("Seçili tedarikçilerdeki ürün", len(df))]
    if not df.empty and st.checkbox("Sadece stokta olanlar", value=True, key=f"{pid}_stoklu"):
        df = df[df["stok"] > 0]
        huni.append(("Stoğu olanlar ('Sadece stokta olanlar' açık)", len(df)))
    kara = kara_liste_maskesi(ayarlar, df)
    if kara.any():
        st.caption(f"🚫 Kara listedeki {int(kara.sum())} ürün gönderim dışı bırakıldı.")
        df = df[~kara]
        huni.append(("Kara liste dışında kalanlar", len(df)))
    if pid == "ptt":
        ptt_otomatik_panel(df)
    mod = st.selectbox("Gönderim Modu", ["Tek ürün (Test)", "Kategori seç", "Tüm Ürünler"], key=f"{pid}_mod",
                       help="Kategori seç: yalnızca işaretlediğiniz kategorilerdeki ürünler gönderilir. Tüm Ürünler: kategorisi eşleşmiş bütün ürünler.")
    if mod.startswith("Kategori"):
        df = kategori_secimi_uygula(pid, df, varsayilan_isaret=False)
    huni.append(("İşaretli kategorilerdeki ürün" if mod.startswith("Kategori") else "Kategori seçimi sonrası", len(df)))
    df = fiyat_artis_uygula(ayarlar, pid, df)
    if not df.empty and "alis_fiyati" in df.columns:  # ZARAR KORUMASI (ürün oluşturma): fiyatı alışa yakın/altında olan ürün asla yüklenmesin
        _zarar = (df["alis_fiyati"].map(_f) > 0) & (df["satis_fiyati"].map(_f) <= df["alis_fiyati"].map(_f) * 1.15)
        if _zarar.any():
            st.error(f"🛡️ {int(_zarar.sum())} ürünün hesaplanan fiyatı alış fiyatına çok yakın/altında; zarar etmemek için bu ürünler gönderim listesinden ÇIKARILDI. "
                     "Genel Ayarlar > Fiyatlandırma'yı açıp kaydedin.")
            df = df[~_zarar]
            huni.append(("Zarar koruması sonrası", len(df)))
    if mod.startswith("Tek"):
        st.caption("ℹ️ 'Daha önce gönderilenleri atla' seçeneği **Kategori seç** ve **Tüm Ürünler** modlarında görünür.")
    if not mod.startswith("Tek"):
        gonderildi_ = {str(x) for x in (kv_oku(f"olusturuldu:{pid}", []) or [])}
        onek_ = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
        if onek_:
            gonderildi_ |= {k[len(onek_):] for k in gonderildi_ if k.startswith(onek_)}
        with st.expander("🛠️ Daha önce gönderdiklerimi sisteme tanıt (tek seferlik)"):
            st.caption("Bu özellikten önce gönderdiğin ürünler kayıtlı değil. Pazar yeri ilk N ürünü almışsa (ör. N11'de ilk ~6.000), listenin ilk N ürününü 'gönderilmiş' sayabilirsin. "
                       "Sayıyı pazar yeri panelindeki ürün sayısına göre tahmin et; fazla yazarsan o ürünler atlanır, az yazarsan birkaç ürün tekrar gönderilir (zararsız).")
            n_say = st.number_input("Listenin ilk kaç ürününü gönderilmiş sayayım?", min_value=0, value=0, step=500, key=f"{pid}_say_n")
            if st.button("Gönderilmiş say", key=f"{pid}_say_btn") and n_say > 0:
                ilk_ = {str(b_) for b_ in df["barkod"].astype(str).head(int(n_say))}
                kv_yaz(f"olusturuldu:{pid}", sorted(gonderildi_ | ilk_))
                st.success(f"{len(ilk_):,} ürün gönderilmiş sayıldı. Sayfayı yenileyince listeden düşer.")
                st.rerun()
            if gonderildi_:
                st.divider()
                st.caption(f"Şu an {len(gonderildi_):,} ürün 'daha önce gönderilmiş' kayıtlı. Ürünleri {ad}'den sildiyseniz bu listeyi sıfırlayın, yoksa bu ürünler tekrar gönderilmez.")
                if st.checkbox(f"Evet, 'daha önce gönderilenler' listesini sıfırla ({len(gonderildi_):,})", key=f"{pid}_olus_onay"):
                    if st.button("🧹 'Daha önce gönderilenler' listesini sıfırla", key=f"{pid}_olus_sifirla"):
                        kv_yaz(f"olusturuldu:{pid}", [])
                        st.success("Sıfırlandı. Tüm ürünler yeniden gönderilebilir.")
                        st.rerun()
            st.divider()
            st.caption(f"**Yalnızca belirli ürünleri** 'gönderilmiş' listesinden çıkar: {ad}'den sildiğiniz ürünlerin Stok Kodu listesini (Excel ya da CSV; 'Stok Kodu' sütunu) yükleyin. "
                       "Listede olmayan (satıştaki) ürünler 'gönderilmiş' kalır ve yeniden gönderilmez.")
            _cf = st.file_uploader("Silinen ürünlerin stok kodu listesi", type=["xlsx", "csv"], key=f"{pid}_cikar_dosya")
            if _cf is not None and st.button("↩️ Bu ürünleri 'gönderilmiş' listesinden çıkar", key=f"{pid}_cikar_btn"):
                try:
                    _t = pd.read_csv(_cf, dtype=str).fillna("") if _cf.name.lower().endswith(".csv") else pd.read_excel(_cf, dtype=str).fillna("")
                    _kol = next((c for c in _t.columns if any(a_ in tr_norm(str(c)) for a_ in ("stok kodu", "stockcode", "barkod", "barcode", "sku"))), _t.columns[0])
                    _kodlar = {str(x).strip() for x in _t[_kol].tolist() if str(x).strip()}
                    _once = len(gonderildi_)
                    _yeni = sorted(k for k in gonderildi_ if k not in _kodlar and (not onek_ or (onek_ + k) not in _kodlar))
                    kv_yaz(f"olusturuldu:{pid}", _yeni)
                    st.success(f"{_once - len(_yeni):,} ürün 'gönderilmiş' listesinden çıkarıldı (dosyada {len(_kodlar):,} kod vardı). Kalan 'gönderilmiş': {len(_yeni):,}.")
                    st.rerun()
                except Exception as e_:
                    st.error(f"Liste okunamadı: {e_}")
            st.divider()
            st.caption(f"**{ad}'deki gerçek ürün listesiyle eşle:** {ad} panelinden indirdiğiniz ürün listesini (Excel/CSV, 'Stok Kodu' sütunu) yükleyin. "
                       "'Gönderilmiş' kaydı tam olarak bu dosyadaki kodlara eşitlenir; böylece sadece pazar yerinde OLMAYAN ürünler 'gönderilmeyi bekleyen' sayılır.")
            _ef = st.file_uploader(f"{ad} ürün listesi (mevcut ürünler)", type=["xlsx", "csv"], key=f"{pid}_esle_dosya")
            if _ef is not None:
                try:
                    _et = pd.read_csv(_ef, dtype=str).fillna("") if _ef.name.lower().endswith(".csv") else pd.read_excel(_ef, dtype=str).fillna("")
                    _ek = next((c for c in _et.columns if any(a_ in tr_norm(str(c)) for a_ in ("stok kodu", "stockcode", "barkod", "barcode", "sku"))), _et.columns[0])
                    _ekodlar = {str(x).strip() for x in _et[_ek].tolist() if str(x).strip()}
                    _ekodlar = {(onek_ + k_) if (onek_ and not k_.startswith(onek_)) else k_ for k_ in _ekodlar}
                    st.info(f"Dosyada {len(_ekodlar):,} benzersiz kod var. Şu an kayıtlı 'gönderilmiş': {len(gonderildi_):,}.")
                    _m_ = st.radio("Nasıl uygulansın?", ["Kaydı bu dosyayla DEĞİŞTİR (önerilen)", "Sadece ekle (var olanlar kalsın)"], key=f"{pid}_esle_mod")
                    if st.button("✅ Uygula", key=f"{pid}_esle_btn"):
                        _son = sorted(_ekodlar) if _m_.startswith("Kaydı") else sorted(gonderildi_ | _ekodlar)
                        kv_yaz(f"olusturuldu:{pid}", _son)
                        st.success(f"'Gönderilmiş' kaydı {len(_son):,} ürün oldu.")
                        st.rerun()
                except Exception as e_:
                    st.error(f"Liste okunamadı: {e_}")
        _sadece_ = None
        _sk_ = st.file_uploader("🎯 SADECE bu stok kodlarını gönder (isteğe bağlı; Excel/CSV, 'Stok Kodu' sütunu)", type=["xlsx", "csv"], key=f"{pid}_sadece_dosya",
                                help="Dosya yüklenirse listedeki diğer tüm ürünler yok sayılır; yalnızca dosyadaki kodlar (ve diğer filtreleri geçenler) gönderilir. Silinen ürünleri aşamalı yeniden göndermek için.")
        if _sk_ is not None:
            try:
                _st_ = pd.read_csv(_sk_, dtype=str).fillna("") if _sk_.name.lower().endswith(".csv") else pd.read_excel(_sk_, dtype=str).fillna("")
                _kl_ = next((c for c in _st_.columns if any(a_ in tr_norm(str(c)) for a_ in ("stok kodu", "stockcode", "barkod", "barcode", "sku"))), _st_.columns[0])
                _sadece_ = {str(x).strip() for x in _st_[_kl_].tolist() if str(x).strip()}
                _sadece_df_ = df[df["barkod"].astype(str).isin(_sadece_)]
                st.info(f"🎯 Dosyada {len(_sadece_):,} kod var; bunlardan panelde bulunan: **{len(_sadece_df_):,}**. Sadece bunlar gönderilecek (aşağıdaki 'daha önce gönderilenleri atla' yine uygulanır).")
                df = _sadece_df_
                huni.append(("Yüklenen kod listesiyle sınırlandı", len(df)))
            except Exception as e_:
                st.error(f"Kod listesi okunamadı: {e_}")
                _sadece_ = None
        onceki_ = int(df["barkod"].astype(str).isin(gonderildi_).sum())
        atla_ = st.checkbox(f"⏭️ Daha önce {ad}'e başarıyla gönderilenleri atla (kaldığın yerden devam et)", value=True, key=f"{pid}_atla",
                            help="Limit yüzünden yarım kalan gönderimi tekrar başlatınca ilk ürünleri yeniden göndermez; sadece henüz gönderilmeyenleri gönderir.")
        if atla_ and onceki_:
            df = df[~df["barkod"].astype(str).isin(gonderildi_)]
            huni.append(("Daha önce gönderilenler çıkarıldıktan sonra kalan", len(df)))
            st.caption(f"✅ Daha önce gönderilmiş {onceki_:,} ürün atlandı. Gönderilmeyi bekleyen: **{len(df):,}**")
        if ayarlar.get("kat_sadece_onayli") and pid in _KAT_YUKLEYICI and not df.empty:
            # Katı mod: kategorisi onaylanmamış ürünler zaten gönderilmez; 'limit' bunlara boşuna harcanmasın diye limitten ÖNCE çıkarılır.
            _oy_ = (ayarlar.get("kat_onayli") or {}).get(pid) or {}
            _ok_ = df["kategori"].astype(str).map(lambda k_: bool(str(_oy_.get(k_, "") or "").strip()))
            _once_ = len(df)
            df = df[_ok_]
            huni.append(("Kategorisi onaylı olanlar (Katı mod; limitten önce)", len(df)))
            if _once_ - len(df):
                st.caption(f"ℹ️ Katı mod: kategorisi onaylanmamış {_once_ - len(df):,} ürün baştan ayrıldı; 'en fazla' sınırı yalnızca gönderilebilir ürünlere uygulanır.")
        limit_ = st.number_input("Bu seferde en fazla kaç ürün gönderilsin? (0 = hepsi)", min_value=0, value=0, step=500, key=f"{pid}_limit",
                                 help="Pazar yerinin saatlik/günlük limiti varsa buraya limite uygun bir sayı yazın (ör. 4000). Kalanlar sonraki gönderimde devam eder.")
        if limit_ and len(df) > int(limit_):
            st.caption(f"Bu seferde ilk {int(limit_):,} ürün gönderilecek; kalan {len(df) - int(limit_):,} ürün sonraki gönderimde.")
            df = df.head(int(limit_))
            huni.append(("Bu seferki limit sonrası", len(df)))
    uretici = {
        "n11": n11_urun_listesi, "idefix": idefix_urun_listesi, "trendruum": trendruum_urun_listesi,
        "ptt": ptt_urun_listesi, "hb": hb_urun_listesi, "pazarama": pazarama_urun_listesi,
    }[pid]
    if mod.startswith("Tek"):
        aranan = st.text_input("Test için ürün ara (ad veya barkod)", key=f"{pid}_tek_ara",
                               help="Örnek: ASUS ya da Depo2-006.NOTE.ASUS.B1-I5-3D. Boş bırakırsanız listenin ilk ürünü seçilir.")
        if aranan.strip():
            q = tr_norm(aranan.strip())
            eslesen = df[df["urun_adi"].map(tr_norm).str.contains(q, regex=False) | df["barkod"].astype(str).map(tr_norm).str.contains(q, regex=False)]
            if eslesen.empty and q.isdigit():  # pazardaki barkod (869…) panel kodundan (CX-…/HS…) üretilir; onunla da ara
                try:
                    _ub = df["barkod"].astype(str).map(lambda k: str(sabit_barkod(k, True) or ""))
                    eslesen = df[_ub.str.contains(q, regex=False)]
                except Exception:
                    pass
            if eslesen.empty:
                st.warning("Aramaya uyan ürün yok (stokta olmayanlar ve kara listedekiler listede olmaz).")
                return
            eslesen = eslesen.head(50)
            etiketler = [f"{r['urun_adi'][:70]} | {r['barkod']} | {r['satis_fiyati']:.2f} TL | stok {int(r['stok'])}" for _, r in eslesen.iterrows()]
            secim = st.selectbox(f"{len(eslesen)} ürün bulundu, birini seçin", range(len(etiketler)), format_func=lambda i: etiketler[i], key=f"{pid}_tek_sec")
            df = eslesen.iloc[[secim]]
        else:
            try:
                bulunan, sira = ilk_gonderilebilir(df, pid, uretici)
            except ValueError as e:
                st.error(str(e))
                return
            if bulunan is not None:
                df = bulunan
                if sira > 0:
                    st.caption(f"Listenin ilk {sira} ürünü gönderilemediği için gönderilebilen ilk ürün seçildi.")
            else:
                df = df.head(1)
    if len(df) > 500 and not st.checkbox(f"📋 {PAZAR_AD.get(pid, pid)} gönderim listesini hesapla ve göster ({len(df):,} ürünün kategori kontrolü; birkaç saniye sürer)",
                                          key=f"liste_hesapla_{pid}"):
        st.info("Sayfa geçişleri hızlı kalsın diye gönderim listesi, siz işaretleyene kadar hesaplanmaz. Göndermek için yukarıdaki kutuyu işaretleyin.")
        return
    try:
        df = olusturma_stok_ayarla(ayarlar, pid, df)  # yeni ürün gönderiminde de güvenlik payı / pazar stok tavanı / zarar koruması uygulansın
    except Exception as e:
        st.error(f"Stok ayarları uygulanamadı, gönderim durduruldu: {e}")
        return
    try:
        liste, atlanan = _uretici_onbellekli(uretici, pid, df, ayarlar)
    except ValueError as e:
        st.error(str(e))
        return
    st.write(f"Gönderilecek ürün: **{len(liste):,}** (Atlanan: {atlanan} — görsel/fiyat/barkod/kategori eksik)")
    huni.append(("Eksiksiz, gönderilebilir ürün", len(liste)))
    if liste:
        try:
            _kap = icerik_kapsami(df)
            if _kap:
                _satir, _eksik = [], []
                for _t, (_n, _a, _g) in sorted(_kap.items()):
                    _satir.append(f"{_t}: {_n:,} ürün · açıklaması kayıtlı **{_a:,}** · ek görseli kayıtlı **{_g:,}**")
                    if _a < 0.5 * _n or _g < 0.5 * _n:
                        _eksik.append(_t)
                st.caption("📝 İçerik kapsamı (panelde kayıtlı; gönderimde kullanılır) — " + " | ".join(_satir))
                if _eksik:
                    st.warning("⚠️ " + ", ".join(_eksik) + ": ürünlerin çoğunun açıklaması ya da ek görseli panelde KAYITLI DEĞİL. Şimdi gönderirseniz pazar yerine "
                               "yalnızca başlık (açıklama yerine) ve tek görsel gider. Önce Ayarlar > Tedarikçiler'de alan eşleştirmesinde 'Ürün açıklaması' ve "
                               "'Ek görseller' alanlarını doğrulayıp tedarikçiyi yeniden senkronlayın. (Tedarikçi XML'inde açıklama hiç yoksa bu normaldir.)")
        except Exception:
            pass
    if pid == "n11" and liste:
        _bk = pd.Series([str(u.get("barcode") or "") for u in liste])
        _bos = int((_bk == "").sum())
        _cift = int(_bk[_bk != ""].duplicated(keep=False).sum())
        _kod_cift = int(pd.Series([str(u.get("productMainId") or "") for u in liste]).duplicated(keep=False).sum())
        if _bos or _cift or _kod_cift:
            st.warning(f"N11 kontrolü: barkodsuz ürün **{_bos}**, aynı barkodu paylaşan ürün **{_cift}**, aynı ürün ana kodunu paylaşan **{_kod_cift}**. "
                       "N11 aynı barkodlu ürünleri tek ürüne BİRLEŞTİRİR; gönderdiğiniz sayıdan az ürün görünmesinin nedeni bu olabilir.")
        else:
            st.caption("N11 kontrolü: barkod ve ürün kodları benzersiz.")
    if pid in ("ptt", "n11", "hb", "idefix", "trendruum", "pazarama") and liste:
        if pid == "pazarama":
            _oe = st.session_state.get("pz_oz_eksik")
            if _oe and _oe[0]:
                st.warning(f"⚠️ {sum(_oe[0].values()):,} zorunlu özellik eksikliği yüzünden bazı ürünler GÖNDERİLMEYECEK. "
                           "Eksik özellikler (kaç üründe, örnek kod): " + "; ".join(f"{k}: {n} ({_oe[1].get(k, '')})" for k, n in sorted(_oe[0].items(), key=lambda x: -x[1])[:8]))
        if pid == "n11":
            _oe = st.session_state.get("n11_oz_eksik")
            if _oe and _oe[0]:
                st.warning(f"⚠️ {sum(_oe[0].values()):,} zorunlu özellik eksikliği yüzünden bazı ürünler GÖNDERİLMEYECEK (N11 zaten reddederdi). "
                           "Eksik özellikler (kaç üründe, örnek stok kodu): " + "; ".join(f"{k}: {n} ({_oe[1].get(k, '')})" for k, n in sorted(_oe[0].items(), key=lambda x: -x[1])[:8]))
        if pid in _KAT_YUKLEYICI and pazar_agac(pid) is None:
            st.warning("⚠️ Bu pazarın kategori ağacı şu an alınamadı; yalnızca ürün başlığından bulunmuş eşleşmeler kullanılır, tedarikçi kategorisi eşleşmeleri gönderilmez.")
        if pid == "hb":
            _he = st.session_state.get("hb_oz_eksik")
            if _he and _he[0]:
                st.warning("⚠️ Hepsiburada'nın bu kategoriler için ZORUNLU istediği ama XML'de karşılığı olmayan özellikler (kaç üründe, örnek stok kodu): "
                           + "; ".join(f"{k}: {n} ({_he[1].get(k, '')})" for k, n in sorted(_he[0].items(), key=lambda x: -x[1])[:10])
                           + ". Bu ürünler Hepsiburada'da 'eksik bilgi' olarak bekler.")
        with st.expander(f"🧭 Kategori kontrolü: hangi ürünler hangi {PAZAR_AD.get(pid, pid)} kategorisine gidecek?", expanded=True):
            if gen(st.button, "Kontrol tablosunu hazırla", key=f"kat_kontrol_btn_{pid}"):
                try:
                    with st.spinner("Kategori adları alınıyor..."):
                        st.session_state[f"kat_kontrol_{pid}"] = ptt_kategori_kontrol_tablosu(liste, ayarlar, pid)
                except Exception as e:
                    st.error(f"Hata: {e}")
            kt = st.session_state.get(f"kat_kontrol_{pid}")
            if kt is not None and len(kt):
                st.dataframe(kt, hide_index=True)
                st.caption("'Pazardaki kategori adı' sütunu ürünle uyuşmuyorsa (örn. çorap için beyaz eşya) o satırın ID'si yanlıştır: "
                           "Kategori eşleştirmede o ID'yi düzeltin. Doğrusunu görmeden GÖNDERMEYİN.")
    if not mod.startswith("Tek"):
        with st.expander(f"📉 Ürünler neden azalıyor? ({huni[0][1]:,} → {len(liste):,})", expanded=len(liste) < 0.9 * max(huni[0][1], 1)):
            for ad_, n_ in huni:
                st.write(f"• {ad_}: **{n_:,}**")
            st.caption("Her adımda sayı düşüyorsa nedeni o satırdadır: stoğu biten ürünler, işaretlenmeyen/eşleşmeyen kategoriler ve fiyatı, görseli ya da barkodu eksik ürünler gönderilmez.")
    if atlanan:
        neden = atlama_nedenleri(df, pid)
        if neden:
            st.caption("Atlanma nedenleri: " + neden)
        try:
            pa_ = pa_al(ayarlar, pid)
            eslesmeyen = df[[not kat_sec(pa_, ayarlar, k_, pid, b_) for k_, b_ in zip(df["kategori"], df["barkod"])]]
            if len(eslesmeyen):
                ana_ = eslesmeyen["kategori"].astype(str).map(lambda k: k.split(">>>")[0].strip())
                tablo_ = ana_.value_counts().head(25).rename_axis("Eşleşmemiş ana kategori").reset_index(name="Ürün sayısı")
                with st.expander(f"🧩 Kategorisi eşleşmeyen {len(eslesmeyen):,} ürün ({ana_.nunique()} ana kategori) — önce bunları eşleştirin", expanded=True):
                    st.dataframe(tablo_, hide_index=True)
                    st.caption("Kategori eşleştirmesini 'Kategori eşleştirme' bölümünden bu kategoriler için yapın; en çok ürünü olandan başlayın.")
        except Exception:
            pass
    if not liste:
        if mod.startswith("Tek"):
            st.warning("Gönderilebilir ürün bulunamadı. Kategori eşleştirmesini yapın ya da Genel Ayarlar'da 'Eşleşmesi olmayan ürünleri de varsayılan kategoriye koy'u açıp tek ürünle deneyin.")
        return
    with st.expander("🔎 İlk ürünün gönderilecek JSON'u (pazar yeri dokümanıyla karşılaştırın)"):
        st.json(liste[0])
    onay = st.checkbox("Göndermeyi onaylıyorum", key=f"{pid}_onay")
    if gen(st.button, f"🚀 {ad}'e Ürünleri Gönder", type="primary", key=f"{pid}_toplu_btn", disabled=not onay):
        pbar, log_k = st.progress(0.0), st.empty()

        def ilerleme(p, loglar):
            pbar.progress(min(p, 1.0))
            kod_goster(log_k, "\n".join(loglar[-12:]))

        try:
            gonder = {"n11": n11_urun_gonder, "idefix": idefix_gonder, "trendruum": trendruum_gonder, "ptt": ptt_urun_gonder, "hb": hb_urun_gonder, "pazarama": pazarama_urun_gonder}[pid]
            SON_PAKET["ok"], SON_PAKET["hata"] = [], []
            ok, hata, loglar = gonder(ayarlar, liste, ilerleme)
            try:  # başarıyla iletilen ürünleri hatırla: sonraki gönderimde (limit nedeniyle yarım kaldıysa) atlanır
                onek_k = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
                yeni_ok = {(k[len(onek_k):] if onek_k and str(k).startswith(onek_k) else str(k)) for k in SON_PAKET["ok"]}
                if yeni_ok:
                    kv_yaz(f"olusturuldu:{pid}", sorted({str(x) for x in (kv_oku(f"olusturuldu:{pid}", []) or [])} | yeni_ok))
            except Exception:
                pass
        except Exception as e:
            log_yaz(ad, "HATA", f"Ürün gönderimi: {e}")
            st.error(f"Hata: {e}")
            return
        dur = [x for x in loglar if x.startswith("⛔")]
        if dur:
            st.error(dur[0])
        log_yaz(ad, "OK" if hata == 0 else ("KISMİ" if ok else "HATA"), f"Ürün oluşturma: {ok} ürün iletildi, {hata} ürün hatalı.")
        (st.success if hata == 0 else st.warning)(f"{ok} ürün iletildi, {hata} ürün hatalı. (API kabulü = ürün onayı değildir; pazar yeri panelinden kontrol edin.)")
        if pid == "n11" and ok:
            son_g = (kv_oku("takip:n11", []) or [])[-1:]
            if son_g:
                st.info("N11 ürünleri hemen oluşturmaz. Birkaç dakika bekleyip aşağıdaki 'N11 görev sonucu' bölümünden sonucu getirin; reddedilen ürünlerin nedeni orada özetlenir.")


_POZET_ONB = _P("_POZET_ONB", dict)


def pazar_ozet(pid):
    """Sistem kayitlarina gore pazar yeri ozeti (pazar yerinin canli sayimi degildir)."""
    if not st.checkbox("📊 Durum özetini göster (gönderim kayıtlarını okur; yavaş sunucuda sayfayı geciktirir)", key=f"ozet_goster_{pid}"):
        return
    _o = _POZET_ONB.get(pid)
    if _o is not None and time.time() - _o[0] < 60:
        d = _o[1]  # gönderim sürerken kayıtlar sürekli yazılır; yüz binlerce satırı her tıklamada değil en fazla dakikada bir oku
    else:
        with closing(baglan()) as c:
            d = pd.read_sql("SELECT barkod, durum, zaman FROM pazar_durum WHERE pazar=?", c, params=(pid,))
        _POZET_ONB[pid] = (time.time(), d)
    if d.empty:
        st.caption("Bu pazar yerine henüz ürün gönderilmedi; gönderimden sonra burada durum özeti çıkacak.")
        return
    u = urunleri_oku()
    stok = u.groupby("barkod")["stok"].max() if not u.empty else pd.Series(dtype=int)
    m = d.copy()
    m["stok"] = m["barkod"].astype(str).map(stok)
    esik = _i(ayarlar.get("kritik_esik")) or 3
    ok = m[m["durum"] == "ok"]
    st.markdown("**📊 Durum özeti** (sistem kayıtlarına göre)")
    a, b, c3, d4, e5 = st.columns(5)
    a.metric("Gönderilen", f"{len(ok):,}")
    b.metric("Hatalı", f"{int((m['durum'] == 'hata').sum()):,}")
    c3.metric("Tükenen", f"{int((ok['stok'] == 0).sum()):,}")
    d4.metric(f"Az kalan (≤{esik})", f"{int(ok['stok'].between(1, esik).sum()):,}")
    e5.metric("Sistemde yok", f"{int(ok['stok'].isna().sum()):,}")
    son = ok["zaman"].max() if not ok.empty else None
    gonderilmeyen = max(int(u["barkod"].nunique()) - len(ok), 0) if not u.empty else 0
    st.caption(f"Son başarılı gönderim: {son or '-'} · Sistemde olup bu pazara hiç gitmeyen: {gonderilmeyen:,}")
    with st.expander("🧹 Bu pazarın gönderim kayıtlarını sıfırla (sayaç yanlışsa / ürünleri pazardan sildiyseniz)"):
        st.caption("Yalnızca PANELDEKİ kaydı siler (Gönderilen sayısı, son gönderilen stok/fiyat). Pazar yerindeki ürünlere DOKUNMAZ. "
                   "Ürünleri pazar yerinden siz silmişseniz bunu yapın; sonra kalan ürünleri yeniden gönderebilirsiniz.")
        onay = st.checkbox(f"Evet, {PAZAR_AD.get(pid, pid)} gönderim kayıtlarını ({len(ok):,} ürün) sıfırla", key=f"sifirla_onay_{pid}")
        if gen(st.button, "🧹 Kayıtları sıfırla", key=f"sifirla_btn_{pid}", disabled=not onay):
            with closing(baglan()) as c:
                c.execute("DELETE FROM pazar_durum WHERE pazar = ?", (pid,))
                c.execute("DELETE FROM pazar_son WHERE pazar = ?", (pid,))
                c.commit()
            st.session_state.pop(f"islem_{pid}", None)
            st.success("Sıfırlandı. Sayaç 0'dan başlar.")
            st.rerun()


def pazar_tedarikci_sifir_paneli(pid, ted_liste):
    """Bu pazar yerinde, seçilen tedarikçinin TÜM ürünlerinin stoğunu 0 yapar (kalıcı; yalnızca bu pazarı etkiler, veritabanına ve diğer pazarlara dokunmaz).
    'Tekrar aç' derseniz gerçek stoklar bu pazara yeniden gider."""
    ad = PAZAR[pid]["ad"]
    with st.expander(f"🔻 {ad}: tedarikçi bazında stoğu sıfırla / tekrar aç"):
        st.caption(f"Seçtiğiniz tedarikçinin ürünleri YALNIZCA {ad} pazarında satıştan kalkar (stok 0 gider). Diğer pazarlar ve panel stokları değişmez. "
                   "Kilit kalıcıdır: otomatik senkronlar da 0 göndermeye devam eder, 'Tekrar aç'a basana kadar.")
        kapali = list((ayarlar.get("pazar_ted_sifir") or {}).get(pid) or [])
        if kapali:
            st.warning(f"{ad} pazarında stoğu kapalı tedarikçiler: " + ", ".join(kapali))
        if not ted_liste:
            st.info("Sistemde tedarikçi ürünü yok.")
            return
        bild = st.session_state.pop(f"pts_bild_{pid}", None)
        if bild:
            st.success(bild)
        sec = st.selectbox("Tedarikçi", ted_liste, key=f"pts_sec_{pid}")
        df_t = urunleri_oku()
        df_t = df_t[df_t["tedarikci"].astype(str) == str(sec)]
        st.caption(f"{sec}: {len(df_t):,} ürün, {int((df_t['stok'] > 0).sum()):,} tanesi stoklu. Durum: " + ("🔴 bu pazarda KAPALI" if sec in kapali else "🟢 açık"))
        c1, c2 = st.columns(2)
        bagli = pazar_bagli(ayarlar, pid) and pid in GUNCELLEYICI
        onay = st.checkbox(f"Onaylıyorum: {sec} ürünleri {ad} pazarında satıştan kalksın", key=f"pts_onay_{pid}")
        if gen(c1.button, f"🔻 {ad}: {sec} stoğunu SIFIRLA", key=f"pts_sifir_{pid}", disabled=not (bagli and onay and sec not in kapali)):
            d_ = dict(ayarlar.get("pazar_ted_sifir") or {})
            d_[pid] = sorted(set(list(d_.get(pid) or []) + [sec]))
            ayarlar["pazar_ted_sifir"] = d_
            ayar_yaz(ayarlar)
            try:
                with st.spinner(f"{ad} pazarına stok 0 gönderiliyor ({len(df_t):,} ürün)..."):
                    ok, hata, ozet = pazara_gonder(ayarlar, pid, df_t)
                st.session_state[f"pts_bild_{pid}"] = f"{sec}: {ad} pazarında stok 0 gönderildi (başarılı {ok}, hatalı {hata}). {ozet}"
            except Exception as e:
                st.session_state[f"pts_bild_{pid}"] = f"Kilit kondu ama gönderim hatası: {e}"
            st.rerun()
        if sec in kapali and gen(st.button, f"🔁 {ad}: {sec} için stok 0'ı YENİDEN gönder (kilit zaten açık)", key=f"pts_yeniden_{pid}", disabled=not bagli,
                                 help="Kilit konduğu hâlde pazarda stok hâlâ dolu görünüyorsa 0 değerini bu ürünlere tekrar gönderir. Kilidi açmaz."):
            try:
                with st.spinner(f"{ad} pazarına stok 0 yeniden gönderiliyor ({len(df_t):,} ürün)..."):
                    ok, hata, ozet = pazara_gonder(ayarlar, pid, df_t)
                st.session_state[f"pts_bild_{pid}"] = f"{sec}: {ad} pazarında stok 0 yeniden gönderildi (başarılı {ok}, hatalı {hata}). {ozet}"
            except Exception as e:
                st.session_state[f"pts_bild_{pid}"] = f"Gönderim hatası: {e}"
            st.rerun()
        if gen(c2.button, f"🟢 {ad}: {sec} stoğunu TEKRAR AÇ", key=f"pts_ac_{pid}", disabled=not (bagli and sec in kapali)):
            d_ = dict(ayarlar.get("pazar_ted_sifir") or {})
            d_[pid] = [x for x in (d_.get(pid) or []) if x != sec]
            ayarlar["pazar_ted_sifir"] = d_
            ayar_yaz(ayarlar)
            try:
                with st.spinner(f"{ad} pazarına gerçek stoklar gönderiliyor..."):
                    ok, hata, ozet = pazara_gonder(ayarlar, pid, df_t)
                st.session_state[f"pts_bild_{pid}"] = f"{sec}: {ad} pazarında yeniden açıldı (başarılı {ok}, hatalı {hata}). {ozet}"
            except Exception as e:
                st.session_state[f"pts_bild_{pid}"] = f"Kilit kalktı ama gönderim hatası: {e}"
            st.rerun()


def pazar_tedarikci_haric_paneli(pid, ted_liste):
    """Bu pazarda seçilen tedarikçilere HİÇ dokunulmaz: ne ürün gönderilir ne stok/fiyat güncellenir (başka entegratör yönetiyorsa)."""
    ad = PAZAR[pid]["ad"]
    mevcut = [x for x in ((ayarlar.get("pazar_ted_haric") or {}).get(pid) or [])]
    with st.expander(f"🚫 {ad}: bu tedarikçilere HİÇ dokunma (başka entegratör yönetiyor)" + (f" — {len(mevcut)} tedarikçi dışarıda" if mevcut else "")):
        st.caption(f"Seçtiğiniz tedarikçilerin ürünleri {ad}'e gönderilmez, stok ve fiyatları da güncellenmez. Pazardaki mevcut ilanlara dokunulmaz "
                   "(stok 0 da gönderilmez; bu 'sıfırla'dan farklıdır). Aynı ürünü başka bir entegratör (ör. Metentegre) yönetiyorsa çakışmayı önler.")
        liste = sorted(set(ted_liste) | set(mevcut))
        sec = st.multiselect("Dokunulmayacak tedarikçiler", liste, default=mevcut, key=f"pth_sec_{pid}")
        if gen(st.button, "Kaydet", key=f"pth_kaydet_{pid}"):
            d_ = dict(ayarlar.get("pazar_ted_haric") or {})
            d_[pid] = sorted(sec)
            ayarlar["pazar_ted_haric"] = d_
            ayar_yaz(ayarlar)
            st.success("Kaydedildi: " + (", ".join(sec) if sec else "hiçbir tedarikçi dışarıda değil"))


def pazar_islemler(pid):
    p = PAZAR[pid]
    ad = p["ad"]
    bagli = pazar_bagli(ayarlar, pid)
    st.title(f"{p['ikon']} {ad} İşlemleri")
    if not bagli:
        st.warning("API bilgileri eksik: 'Genel Ayarları' sayfasından girip kaydedin.")
    pazar_ozet(pid)

    k = f"islem_{pid}"
    with closing(baglan()) as c:
        ted_liste = [r[0] for r in c.execute("SELECT DISTINCT tedarikci FROM urunler WHERE tedarikci IS NOT NULL ORDER BY 1")]
    secili_ted = None
    if ted_liste:
        secili_ted = st.multiselect("Stok/fiyat gönderilecek tedarikçiler", ted_liste, default=ted_liste, key=f"{pid}_gond_ted")
    if pid in GUNCELLEYICI:
        pazar_tedarikci_haric_paneli(pid, ted_liste)
        pazar_tedarikci_sifir_paneli(pid, ted_liste)
    c1, c2, c3 = st.columns(3)
    if gen(c1.button, "🔄 Tam Senkronizasyon", key=f"b1_{pid}", type="primary", disabled=not bagli, help="Önce tedarikçi XML'lerini yeniler, sonra stok/fiyatı bu pazara gönderir."):
        st.session_state[k] = None
        with st.spinner("Tedarikçiler güncelleniyor..."):
            for tad, ok_, msg in tumunu_senkronla(oto=False):
                (st.success if ok_ else st.error)(f"{tad}: {msg}")
        gonder_ve_goster(pid, secili_ted)
    if gen(c2.button, "⚠️ Kritik Stok Sıfırla", key=f"b2_{pid}"):
        st.session_state[k] = "kritik"
    if gen(c3.button, "🔢 Tüm Stok/Fiyatları Güncelle", key=f"b3_{pid}", disabled=not bagli, help="Veritabanındaki mevcut stok/fiyatı bu pazara gönderir."):
        st.session_state[k] = None
        gonder_ve_goster(pid, secili_ted)

    if pid in ("n11", "idefix", "trendruum", "ptt", "hb", "pazarama"):
        if gen(st.button, "📤 Toplu Ürün Oluştur / Gönder", key=f"b4_{pid}"):
            st.session_state[k] = "toplu"
    if bagli and pid in GUNCELLEYICI:
        y_liste = _yetim_onbellekli(ayarlar, pid)
        if y_liste:
            st.warning(f"Tedarikçi listesinde artık olmayan {len(y_liste):,} ürün {PAZAR_AD.get(pid, pid)}'da eski stokla satışta kalmış olabilir.")
            with st.expander("Bu ürünlerin barkodları (kontrol edin)"):
                st.dataframe(pd.DataFrame({"Barkod": y_liste[:500]}), hide_index=True)
            y_onay = st.checkbox("Bu ürünlerin tedarikçide artık olmadığını kontrol ettim", key=f"yetim_onay_{pid}")
            if gen(st.button, f"🧹 Bu {len(y_liste):,} ürünün stoğunu {PAZAR_AD.get(pid, pid)}'da 0'la", key=f"yetim_{pid}", disabled=not y_onay):
                y_ok, y_hata, _ = pazar_yetim_sifirla(ayarlar, pid)
                (st.success if y_hata == 0 else st.warning)(f"{y_ok} ürünün stoğu 0'landı, {y_hata} hata.")

    islem = st.session_state.get(k)
    if islem == "kritik":
        with st.container(border=True):
            esik = st.number_input("Kritik stok eşiği", 1, 50, _i(ayarlar.get("kritik_esik")) or 3, key=f"ke_{pid}")
            with closing(baglan()) as c:
                df_k = pd.read_sql(
                    "SELECT barkod, stok, satis_fiyati FROM urunler WHERE CAST(stok AS INTEGER) > 0 AND CAST(stok AS INTEGER) <= ?",
                    c, params=(int(esik),))
            st.write(f"Etkilenecek ürün: **{len(df_k):,}**")
            st.caption("Not: Veritabanındaki stoklar da 0'lanır; bir sonraki tedarikçi senkronizasyonunda tedarikçi stoğuna göre yeniden hesaplanır.")
            onay = st.checkbox("Onaylıyorum", key=f"ko_{pid}")
            if st.button("Sıfırla ve Gönder", key=f"kg_{pid}", disabled=not (onay and bagli and len(df_k) > 0)):
                try:
                    df_k["barkod"] = df_k["barkod"].astype(str)
                    df_k["stok"] = 0
                    ok, hata, _ = pazara_gonder(ayarlar, pid, df_k)
                    if ok > 0:  # önce pazara gitsin; başarısızsa veritabanını değiştirme
                        with closing(baglan()) as c:
                            c.execute("UPDATE urunler SET stok = 0 WHERE CAST(stok AS INTEGER) > 0 AND CAST(stok AS INTEGER) <= ?", (int(esik),))
                            c.commit()
                    (st.success if hata == 0 else st.warning)(f"{ok} ürün sıfırlandı, {hata} hata.")
                except Exception as e:
                    st.error(f"Hata: {e}")
    elif islem == "toplu":
        toplu_urun_paneli(pid)

    if pid == "hb" and bagli:
        with st.expander("📋 Hepsiburada ürün yükleme sonucu (ürünler neden düşmüyor?)", expanded=True):
            st.caption("Hepsiburada dosyayı kabul etse bile ürünleri sonradan işler ve hatalı olanları reddeder. Neden düşmediği burada yazar. "
                       "Ayrıca yeni ürünler Hepsiburada'da katalog onayından geçer; Satıcı Paneli > Ürünler / Katalog'da 'onay bekleyen' bölümüne de bakın.")
            kayitli_hb = list(reversed(kv_oku("takip:hb", []) or []))
            sec_hb = st.selectbox("Son yüklemelerin izleme kodları", [""] + kayitli_hb, key="hb_takip_sec")
            elle_hb = st.text_input("veya izleme kodu yapıştırın", key="hb_takip_elle")
            if gen(st.button, "🔎 Sonucu getir", key="hb_takip_btn"):
                hb_sonuc_goster(ayarlar, (elle_hb or sec_hb))
            st.markdown("**Toplu özet:** son yüklemelerin hepsini tarar; kaç ürün başarılı, kaç ürün neden reddedilmiş gösterir.")
            adet_hb = st.number_input("Kaç yükleme taransın?", 1, 60, 15, key="hb_toplu_adet")
            if st.button("📊 Toplu özeti çıkar", key="hb_toplu_ozet_dugme"):
                pb_ = st.progress(0.0)
                try:
                    st.session_state["hb_toplu_sonuc"] = hb_toplu_ozet(ayarlar, int(adet_hb), ilerleme=lambda p: pb_.progress(min(p, 1.0)))
                except Exception as e:
                    st.session_state["hb_toplu_sonuc"] = None
                    st.error(f"Hata: {e}")
            ts_ = st.session_state.get("hb_toplu_sonuc")
            if ts_:
                st.write(f"{ts_['kod']} yükleme, {ts_['sayfa']} sayfa, **{ts_['urun']:,}** ürün kaydı tarandı.")
                if ts_["durum"]:
                    st.write("Durumlar: " + ", ".join(f"**{k}**: {n:,}" for k, n in ts_["durum"].most_common()))
                if ts_["mesaj"]:
                    st.dataframe(pd.DataFrame([{"Neden": m, "Adet": n, "Örnek SKU": ts_["ornek"].get(m, "")} for m, n in ts_["mesaj"].most_common(15)]), hide_index=True)
                if ts_.get("ham"):
                    sec_neden = st.selectbox("Bir nedenin örnek kaydını (ham) göster", list(ts_["ham"].keys()), key="hb_ham_neden")
                    st.json(ts_["ham"].get(sec_neden))
                if ts_["var_olan"]:
                    st.info(f"{len(ts_['var_olan']):,} ürün Hepsiburada'da zaten katalogla eşleşmiş ya da katalog işleminde. "
                            "Bu ürünler tekrar 'ürün oluştur' ile yüklenemez (hata: 'Can not update product in matched or in catalog progress status'). "
                            "Bunlar için ürün oluşturmayı bırakıp fiyat/stok güncellemesini kullanın.")
            st.markdown("---")
            st.markdown("**📝 Eşleşmiş ürünlerin içeriğini (açıklama + görseller) güncelleme dosyası**")
            st.caption("HB panelinde 'Ürün bilgisi güncelle' şablonunu doldurur. Gerekli: HB'nin ürün/ilan dışa aktarımı (HB SKU ve satıcı stok kodu sütunlu Excel). "
                       "Ürün adı boş bırakılır (ad değişikliği tüm satıcıları etkiler). HB talebi onaylamayabilir: önce 20–50 satırla deneyin.")
            st.markdown("---")
            st.markdown("**🗑️ Akıllı Bayi'de de olan Hepsi Bayi ürünlerini HB'den kaldırma dosyası**")
            st.caption("HB'nin 'Ürünleri envanterden kaldır' şablonu HB SKU (HBV…/HBCV…) ister. Panel ilan listesini HB'den çekip çakışan ürünlerin HB SKU'sunu bulur. "
                       "SİLME GERİ ALINAMAZ: önce 20–50 ürünle deneyin.")
            _ck = st.file_uploader("Çakışan ürünler listesi (hepsibayi_akillibayi_cakisan_urunler.xlsx)", type=["xlsx"], key="hb_kal_yukle")
            _kal_sade = st.checkbox("Yalnızca Akıllı Bayi sürümü de HB'de açık olanları sil (güvenli: satıştan düşen ürün olmaz)", value=True, key="hb_kal_sade")
            _kal_n = st.number_input("Dosyaya kaç ürün alınsın", 1, 20000, 50, key="hb_kal_n")
            if _ck is not None and st.button("🗑️ Kaldırma dosyasını hazırla", key="hb_kal_hazirla"):
                try:
                    _cd = pd.read_excel(_ck, dtype=str)
                    _hk = next(c for c in _cd.columns if "panel kodu" in str(c).lower())
                    _ak = next(c for c in _cd.columns if "akıllı bayi kodu" in str(c).lower())
                    _onek_k = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "")
                    _pb = st.progress(0.0)
                    _hbsku, _off, _tot = {}, 0, None
                    while True:
                        _d, _tot, _o = hb_ilan_listesi(ayarlar, _off, 1000)
                        if _d.empty:
                            break
                        for _h, _m in zip(_d["HB SKU"], _d["Satıcı stok kodu"]):
                            _hbsku[_m[len(_onek_k):] if _onek_k and _m.startswith(_onek_k) else _m] = _h
                        _off += 1000
                        _pb.progress(min(_off / max(int(_tot or 1), 1), 1.0))
                        if _tot is not None and _off >= int(_tot):
                            break
                    _akvar = {}
                    for _h, _a in zip(_cd[_hk].astype(str), _cd[_ak].astype(str)):
                        _akvar.setdefault(_h, []).append(_a)
                    _sec, _secb, _hb_yok, _ak_yok = [], [], 0, 0
                    for _h, _al in _akvar.items():
                        if _h not in _hbsku:
                            _hb_yok += 1
                            continue
                        if _kal_sade and not any(_a in _hbsku for _a in _al):
                            _ak_yok += 1
                            continue
                        _sec.append(_hbsku[_h])
                        _secb.append(_h)
                    st.session_state["hb_kal_barkod"] = _secb[:int(_kal_n)]
                    st.session_state["hb_kal_sonuc"] = (hb_kaldir_xlsx(_sec[:int(_kal_n)]), len(_sec), len(_hbsku), _hb_yok, _ak_yok, min(len(_sec), int(_kal_n)))
                except Exception as e:
                    st.session_state["hb_kal_sonuc"] = None
                    st.error(f"Hata: {e}")
            _ks = st.session_state.get("hb_kal_sonuc")
            if _ks:
                st.info(f"HB'de {_ks[2]:,} ilan okundu. Çakışan Hepsi Bayi ürünlerinden HB'de açık olmayan: {_ks[3]:,}; Akıllı Bayi sürümü HB'de açık olmadığı için atlanan: {_ks[4]:,}. "
                        f"Silinebilecek toplam: **{_ks[1]:,}**; bu dosyada: **{_ks[5]:,}**.")
                _kb = st.session_state.get("hb_kal_barkod") or []
                if _kb:
                    st.warning("HB'nin Excel yüklemesi 'Bu ürün envanterinizden kaldırılamaz' diyorsa alternatif: panelin kendi API'siyle ilanı doğrudan silmek (merchantSku ile). GERİ ALINAMAZ.")
                    if st.checkbox(f"Evet, bu {len(_kb)} Hepsi Bayi ilanını (Akıllı Bayi kopyası açık olanlar) HB'den API ile sil", key="hb_kal_api_onay") and st.button("🗑️ API ile sil", key="hb_kal_api_sil"):
                        try:
                            _pb2 = st.progress(0.0)
                            _s2, _h2, _ik2, _isl2 = hb_listing_sil(ayarlar, _kb, ilerleme=lambda x: _pb2.progress(x))
                            (st.success if _s2 else st.error)(f"{_s2} ilan silindi, {_h2} hata." + (f" İlk hata: {_ik2}" if _h2 else ""))
                        except Exception as e:
                            st.error(f"Hata: {e}")
                if _ks[5]:
                    st.download_button("⬇️ HB_envanterden_kaldir.xlsx", _ks[0], file_name="HB_envanterden_kaldir.xlsx",
                                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="hb_kal_indir")
            st.markdown("**🚀 Tek tuş: HB'deki TÜM ilanlar için dosyaları hazırla (ZIP, 1.000'erli dosyalar)**")
            st.caption("Eksik içerikli ürünleri tek tek aramaya gerek kalmaz: HB zaten aynı içeriği gönderdiğiniz ürüne talep açmaz, yalnızca farklı olanlara açar. "
                       "Dosyalar sırayla HB'ye yüklenir. Kontroldeki ürünler eşleşince bunu yeniden çalıştırın.")
            _zdog = st.checkbox("ZIP'te görsel adreslerini tek tek denetle (çok yavaş; kapalı bırakın, webp/bozuk 'Hata:' adresleri zaten ayıklanır)", value=False, key="hb_zip_dog")
            _zatla = st.checkbox("Yalnızca daha önce dosyaya konmamış (yeni gönderilen) ürünleri al", value=True, key="hb_zip_atla",
                                 help="Yeni gönderdiğiniz ürünlerin açıklamasını hızla düzeltmek için: eskiler atlanır, sadece yenileri dosyaya girer.")
            if st.button("📦 Tüm ilanlar için ZIP hazırla", key="hb_zip_hazirla"):
                import io, zipfile
                _pb = st.progress(0.0)
                _zb = io.BytesIO()
                _dosya, _top, _off, _hata = 0, 0, 0, ""
                _onek_z = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "")
                _zyap = set(kv_oku("hb_icerik_yapilan", []) or []) if _zatla else set()
                _zyeni = set()
                with zipfile.ZipFile(_zb, "w", zipfile.ZIP_DEFLATED) as _zf:
                    while True:
                        try:
                            _d, _t, _o = hb_ilan_listesi(ayarlar, _off, 1000)
                        except Exception as e:
                            _hata = str(e)
                            break
                        if _d.empty:
                            break
                        if _zyap:
                            _d = _d[~_d["HB SKU"].astype(str).isin(_zyap)]
                        _sl, _yk = hb_icerik_dosyasi(_d, "HB SKU", "Satıcı stok kodu", ayarlar, _onek_z, _zdog) if not _d.empty else ([], 0)
                        if _sl:
                            _zyeni |= {x[0] for x in _sl}
                            _dosya += 1
                            _top += len(_sl)
                            _zf.writestr(f"HB_icerik_{_dosya:03d}.xlsx", hb_icerik_xlsx(_sl))
                        _off += 1000
                        try:
                            _pb.progress(min(_off / max(int(_t or 1), 1), 1.0))
                        except Exception:
                            pass
                        if _t is not None and _off >= int(_t):
                            break
                if _zyeni:
                    kv_yaz("hb_icerik_yapilan", sorted(set(kv_oku("hb_icerik_yapilan", []) or []) | _zyeni))
                st.session_state["hb_zip_sonuc"] = (_zb.getvalue(), _dosya, _top, _off, _hata)
            _zs = st.session_state.get("hb_zip_sonuc")
            if _zs:
                if _zs[4]:
                    st.warning(f"İlan listesi {_zs[3]:,}. kayıtta durdu: {_zs[4]}")
                if _zs[1]:
                    st.success(f"{_zs[1]} dosya, toplam {_zs[2]:,} ürün hazır (taranan ilan: {_zs[3]:,}).")
                    st.download_button("⬇️ HB_icerik_dosyalari.zip", _zs[0], file_name="HB_icerik_dosyalari.zip", mime="application/zip", key="hb_zip_indir")
                else:
                    st.warning("Dosya üretilemedi.")
            st.markdown("---")
            st.markdown("**Seçenek A (Excel gerekmez):** HB ilan listesini doğrudan HB'den çek")
            _c1, _c2 = st.columns(2)
            _abas = _c1.number_input("İlan listesinde başlangıç", 0, 1000000, 0, key="hb_ic_abas")
            _aadet = _c2.number_input("Kaç ilan çekilsin", 1, 5000, 500, key="hb_ic_aadet")
            if st.button("🔽 HB'den ilan listesini çek", key="hb_ic_cek"):
                try:
                    _d, _t, _o = hb_ilan_listesi(ayarlar, int(_abas), int(_aadet))
                    st.session_state["hb_ic_api"] = (_d, _t, _o)
                except Exception as e:
                    st.session_state["hb_ic_api"] = None
                    st.error(f"Hata: {e}")
            _api = st.session_state.get("hb_ic_api")
            if _api:
                st.caption(f"{len(_api[0]):,} ilan okundu (HB'deki toplam: {_api[1]}).")
                if _api[0].empty:
                    st.warning("HB SKU / satıcı stok kodu bulunamadı. Örnek kayıt:")
                    st.json(_api[2])
            st.markdown("**Seçenek B:** HB'den indirdiğiniz Excel")
            _up = st.file_uploader("HB ürün/ilan dışa aktarımı (xlsx/csv)", type=["xlsx", "csv"], key="hb_icerik_yukle")
            _edf = None
            if _up is not None:
                try:
                    _edf = pd.read_csv(_up, dtype=str) if _up.name.lower().endswith(".csv") else pd.read_excel(_up, dtype=str)
                except Exception as e:
                    _edf = None
                    st.error(f"Dosya okunamadı: {e}")
            if _edf is None and _api and not _api[0].empty:
                _edf = _api[0]
            if True:
                if _edf is not None and not _edf.empty:
                    _kol = list(_edf.columns)
                    def _tahmin(*anahtar):
                        for k_ in _kol:
                            n_ = tr_norm(str(k_)).replace(" ", "")
                            if any(a in n_ for a in anahtar):
                                return _kol.index(k_)
                        return 0
                    _hb_k = st.selectbox("HB SKU sütunu", _kol, index=_tahmin("hepsiburadasku", "hbsku", "hburunkodu", "hbsk"), key="hb_ic_hbk")
                    _m_k = st.selectbox("Satıcı stok kodu (merchantSku) sütunu", _kol, index=_tahmin("saticistokkodu", "merchantsku", "stokkodu", "merchant"), key="hb_ic_mk")
                    _bas = st.number_input("Başlangıç satırı", 0, 1000000, 0, key="hb_ic_bas")
                    _say = st.number_input("Kaç ürün (HB tek dosyada çok satırı reddedebilir)", 1, 20000, 50, key="hb_ic_say")
                    _dog = st.checkbox("Görsel adreslerini tek tek denetle (bozuk olanları dosyaya koyma; yavaş ama HB reddetmesin)", value=True, key="hb_ic_dog")
                    _yapilan = set(kv_oku("hb_icerik_yapilan", []) or [])
                    _atla = st.checkbox(f"Daha önce dosyaya konmuş ürünleri atla (şu an kayıtlı: {len(_yapilan):,})", value=True, key="hb_ic_atla")
                    if _yapilan and st.button("♻️ Kaydı sıfırla (hepsini yeniden dosyaya al)", key="hb_ic_sifirla"):
                        kv_yaz("hb_icerik_yapilan", [])
                        st.rerun()
                    if st.button("📄 İçerik güncelleme dosyasını hazırla", key="hb_ic_hazirla"):
                        try:
                            _kaynak = _edf[~_edf[_hb_k].astype(str).str.strip().isin(_yapilan)] if _atla and _yapilan else _edf
                            _sl, _yok = hb_icerik_dosyasi(_kaynak.iloc[int(_bas):int(_bas) + int(_say)], _hb_k, _m_k, ayarlar, str(pa_al(ayarlar, "hb").get("sku_prefix", "") or ""), _dog)
                            if _sl:
                                kv_yaz("hb_icerik_yapilan", sorted(_yapilan | {x[0] for x in _sl}))
                            st.session_state["hb_ic_sonuc"] = (hb_icerik_xlsx(_sl), len(_sl), _yok) if _sl else (None, 0, _yok)
                        except Exception as e:
                            st.session_state["hb_ic_sonuc"] = None
                            st.error(f"Hata: {e}")
                    _sn = st.session_state.get("hb_ic_sonuc")
                    if _sn:
                        if _sn[0]:
                            st.success(f"{_sn[1]:,} ürün için dosya hazır. Panelde bulunamayan / içeriği olmayan: {_sn[2]:,}")
                            st.download_button("⬇️ HB_icerik_guncelleme.xlsx", _sn[0], file_name="HB_icerik_guncelleme.xlsx",
                                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="hb_ic_indir")
                        else:
                            st.warning(f"Eşleşen ürün bulunamadı ({_sn[2]:,} satır). Sütunları ve SKU önekini kontrol edin.")
    if pid == "pazarama" and bagli:
        with st.expander("📋 Pazarama gönderim sonucu (ürünler neden görünmüyor?)"):
            st.caption("Pazarama ürünleri hemen oluşturmaz; önce işleme alır. Reddedilenlerin nedeni burada görünür.")
            kayitli_p = list(reversed(kv_oku("takip:pazarama", []) or []))
            sec_p = st.selectbox("Son gönderimlerin batchRequestId'leri", [""] + kayitli_p, key="pz_takip_sec")
            elle_p = st.text_input("veya batchRequestId yapıştırın", key="pz_takip_elle")
            if gen(st.button, "🔎 Sonucu getir", key="pz_takip_btn"):
                pazarama_batch_goster(ayarlar, (elle_p or sec_p))
    if pid == "n11" and bagli:
        with st.expander("📋 N11 görev sonucu (ürün gönderimi neden görünmüyor?)"):
            st.caption("N11 ürünleri hemen oluşturmaz; önce görev sırasına alır. Hata varsa burada görünür. "
                       "(Bu sorgu N11'in 'task-details' servisini kullanır; yanıt beklenmedikse ham yanıtı bana gönderin.)")
            kayitli_ = list(reversed(kv_oku("takip:n11", []) or []))
            sec_ = st.selectbox("Son gönderimlerin görev numaraları", [""] + kayitli_, key="n11_takip_sec")
            elle_ = st.text_input("veya görev no yazın", key="n11_takip_elle")
            if gen(st.button, "🔎 Sonucu getir", key="n11_takip_btn"):
                n11_gorev_ozet_goster(ayarlar, (elle_ or sec_))
            st.divider()
            st.markdown("**Tüm görevlerin toplamı** (10.000 ürün 100 göreve bölünür; hepsini tek tek açmadan toplam sonucu görün)")
            if gen(st.button, "📊 Tüm görevleri topla", key="n11_tum_btn"):
                with st.spinner("Tüm N11 görevleri sorgulanıyor..."):
                    st.session_state["n11_tum_sonuc"] = n11_tum_gorevler_ozeti(ayarlar)
            ts_n = st.session_state.get("n11_tum_sonuc")
            if ts_n:
                st.write(f"{ts_n['gorev']} görev sorgulandı ({ts_n['hatali']} tanesi okunamadı). N11'in sonuç verdiği toplam kayıt: **{ts_n['kayit']:,}**")
                if ts_n["durum"]:
                    st.write("Durumlar: " + ", ".join(f"**{k}**: {n:,}" for k, n in ts_n["durum"].most_common()))
                if ts_n["mesaj"]:
                    st.dataframe(pd.DataFrame([{"Neden": m, "Adet": n, "Örnek stok kodu": ts_n["ornek"].get(m, "")} for m, n in ts_n["mesaj"].most_common(20)]), hide_index=True)
                fk = ts_n.get("fail_kodlar") or []
                if fk:
                    st.info(f"Ürün bazında SON durumu FAIL olan **{len(fk):,}** ürün var (aynı ürün sonra başarılı olduysa sayılmaz). "
                            "N11'de bu ürünler oluşmadığı için silmeniz gerekmez; ama panel bunları 'gönderildi' saydığı için yeniden gönderimde atlar.")
                    if gen(st.button, f"♻️ Bu {len(fk):,} ürünü 'gönderilmedi' say (yeniden gönderilebilsin)", key="n11_fail_sifirla"):
                        mevcut = {str(x) for x in (kv_oku("olusturuldu:n11", []) or [])}
                        kv_yaz("olusturuldu:n11", sorted(mevcut - set(fk)))
                        with closing(baglan()) as c:
                            for i in range(0, len(fk), 500):
                                parca = fk[i:i + 500]
                                c.execute(f"DELETE FROM pazar_durum WHERE pazar = 'n11' AND barkod IN ({','.join('?' * len(parca))})", parca)
                            c.commit()
                        st.success(f"{len(fk):,} ürün yeniden gönderilebilir hale geldi. Özellik düzeltmesini yükledikten sonra gönderim sayfasından tekrar gönderin.")
            elif ts_n is None and "n11_tum_sonuc" in st.session_state:
                st.info("Kayıtlı görev yok.")
    if pid == "idefix" and bagli:
        with st.expander("📋 İdefix gönderim sonucunu sorgula (batchRequestId)", expanded=True):
            st.caption("İdefix ürün oluşturmayı hemen yapmaz; ürün önce havuza alınır. Neden görünmediğini bu sonuç söyler.")
            kayitli = list(reversed(ayarlar.get("idefix_takip") or []))
            sec = st.selectbox("Son gönderimlerin batchRequestId'leri", [""] + kayitli, key="idefix_takip_sec")
            elle = st.text_input("veya batchRequestId yapıştırın", key="idefix_takip_elle")
            if gen(st.button, "🔎 Sonucu getir", key="idefix_takip_btn"):
                try:
                    bid = (elle or sec).strip()
                    if not bid:
                        raise ValueError("Bir batchRequestId seçin ya da yapıştırın.")
                    kod, j, ham = idefix_batch_sorgula(ayarlar, bid)
                    st.session_state["idefix_sonuc"] = (bid, kod, j, ham)
                except Exception as e:
                    st.session_state["idefix_sonuc"] = None
                    st.error(f"Hata: {e}")
            gs = st.session_state.get("idefix_sonuc")
            if gs:
                bid, kod, j, ham = gs
                (st.success if kod == 200 else st.error)(f"HTTP {kod} (batch {bid})")
                oz = idefix_sonuc_ozet(j)
                if oz["ust"]:
                    st.write(f"Batch durumu: **{oz['ust']}**")
                if oz["sayim"]:
                    st.write(", ".join(f"{k}: {n}" for k, n in oz["sayim"].items()))
                if oz["satirlar"]:
                    st.dataframe(pd.DataFrame(oz["satirlar"]).drop(columns=["_durum"]), hide_index=True)
                    bekleyen = [r["Barkod"] for r in oz["satirlar"] if r["_durum"] == "waiting_vendor_approve" and r["Barkod"]]
                    if bekleyen:
                        st.warning(f"{len(bekleyen)} ürün İdefix kataloğunda zaten var ve onayınızı bekliyor. Onaylamadan önce eşleşen ürünün doğru olduğunu İdefix panelinden kontrol edin.")
                        onay_a = st.checkbox("Eşleşmeleri kontrol ettim, bu ürünleri onaylıyorum", key="idefix_onay_cb")
                        if gen(st.button, f"✅ Bekleyen {len(bekleyen)} ürünü onayla", key="idefix_onay_btn", disabled=not onay_a):
                            ok_k, hata_k, lg = idefix_onayla(ayarlar, bekleyen)
                            log_yaz("İdefix", "OK" if not hata_k else "KISMİ", f"Ürün onayı: {len(ok_k)} onaylandı, {len(hata_k)} hata.")
                            (st.success if not hata_k else st.warning)(f"{len(ok_k)} ürün onaylandı, {len(hata_k)} hata. " + " ".join(lg[-2:]))
                with st.expander("Ham yanıt"):
                    st.code(ham)

    if pid == "ptt" and bagli:
        with st.expander("📋 PTT gönderim sonucunu sorgula (trackingId)"):
            kayitli = list(ayarlar.get("ptt_takip") or [])
            sec = st.selectbox("Son gönderimlerin trackingId'leri", [""] + kayitli, key="ptt_takip_sec")
            elle = st.text_input("veya trackingId yapıştırın", key="ptt_takip_elle")
            if gen(st.button, "🔎 Sonucu getir", key="ptt_takip_btn"):
                try:
                    kod, metin_ = ptt_sonuc_sorgula(ayarlar, elle or sec)
                    (st.success if kod == 200 else st.error)(f"HTTP {kod}")
                    oz = ptt_sonuc_ozet(metin_)
                    if oz:
                        st.write(oz["ozet"])
                        if oz["satirlar"]:
                            st.dataframe(pd.DataFrame(oz["satirlar"]), hide_index=True)
                    with st.expander("Ham yanıt"):
                        st.code(metin_)
                except Exception as e:
                    st.error(f"Hata: {e}")

    with closing(baglan()) as c:
        d = pd.read_sql("SELECT durum, COUNT(*) AS adet FROM pazar_durum WHERE pazar=? GROUP BY durum", c, params=(pid,))
    if not d.empty:
        st.caption("Son gönderim durumu (barkod bazında): " + ", ".join(f"{r.durum}: {r.adet}" for r in d.itertuples()))


def gonder_ve_goster(pid, tedarikciler=None):
    ad = PAZAR_AD[pid]
    pbar, log_k = st.progress(0.0), st.empty()

    def ilerleme(p, loglar):
        pbar.progress(min(p, 1.0))
        kod_goster(log_k, "\n".join(loglar[-8:]))

    try:
        df_g = urunleri_oku()
        if tedarikciler is not None:
            if not tedarikciler:
                st.warning("Hiç tedarikçi seçilmedi.")
                return
            df_g = df_g[df_g["tedarikci"].isin(tedarikciler)]
        with st.spinner(f"{ad} stok/fiyat gönderiliyor..."):
            ok, hata, _ = pazara_gonder(ayarlar, pid, df_g, ilerleme)
        if ok == 0 and hata == 0:
            st.warning("Gönderilecek ürün bulunamadı (önce tedarikçi senkronizasyonu yapın / fiyatı olmayan ürünler atlanır).")
        else:
            (st.success if hata == 0 else st.warning)(f"{ad}: {ok} ürün iletildi, {hata} hata. (API kabulü = pazar yerinde işlendi demek değildir.)")
    except Exception as e:
        st.error(f"Hata: {e}")


def toplu_stok_fiyat_paneli(anahtar):
    """Tüm (ya da seçili) pazar yerlerine stok + fiyatı tek düğmeyle gönderir."""
    with st.container(border=True):
        st.markdown("### 🚀 Tüm pazarlara stok + fiyat gönder")
        bagli = [p_ for p_ in GUNCELLEYICI if pazar_bagli(ayarlar, p_)]
        if not bagli:
            st.info("Bağlı pazar yeri yok.")
            return
        if not fiyat_sistemi(ayarlar):
            st.warning("⚠️ Fiyat sistemi KAPALI: pazarlara tedarikçideki satış fiyatı gider (marj 0 ise alış fiyatı!). "
                       "Önce Genel & Yedek > Fiyatlandırma'yı aç ve kaydet.")
        sec = st.multiselect("Hangi pazarlara gönderilsin?", bagli, default=bagli, format_func=lambda x: PAZAR_AD.get(x, x), key=f"tp_sec_{anahtar}")
        yenile = st.checkbox("Önce tedarikçi XML'lerini yenile (daha uzun sürer)", value=False, key=f"tp_yenile_{anahtar}")
        onay = st.checkbox("Onaylıyorum: seçili pazarlardaki tüm ürünlerin stok ve fiyatı güncellenecek", key=f"tp_onay_{anahtar}")
        if st.button("🚀 Hepsini gönder", key=f"tp_btn_{anahtar}", type="primary", disabled=not (onay and sec)):
            if yenile:
                with st.spinner("Tedarikçiler güncelleniyor..."):
                    for tad, ok_, msg in tumunu_senkronla(oto=False):
                        (st.success if ok_ else st.error)(f"{tad}: {msg}")
            for p_ in sec:
                st.markdown(f"**{PAZAR_AD.get(p_, p_)}**")
                gonder_ve_goster(p_)
            st.info("Bitti. Sonuçlar Senkron Günlüğü'ne de yazıldı.")


def pazar_ayar(pid):
    p = PAZAR[pid]
    st.title(f"⚙️ {p['ad']} Genel Ayarları")
    st.subheader("🔑 API Kimlik Bilgileri")
    with st.form(f"kimlik_form_{pid}"):
        yeni = {}
        for etk, anahtar, parola in PAZAR_KIMLIK[pid]:
            yeni[anahtar] = st.text_input(etk, value=ayarlar["kimlik"].get(anahtar, ""), type="password" if parola else "default")
        if gen(st.form_submit_button, "💾 Kimlik bilgilerini kaydet", type="primary"):
            for a, v in yeni.items():
                ayarlar["kimlik"][a] = v.strip()
            ayar_yaz(ayarlar)
            st.success("Kaydedildi.")
    st.caption("Güvenlik için anahtarları ortam değişkeni (örn. N11_KEY) veya Streamlit secrets ile de verebilirsiniz; bunlar dosyadakinden önceliklidir.")
    if gen(st.button, "🔌 Bağlantı Testi", key=f"bt_{pid}"):
        ok_, msg_ = baglanti_testi(ayarlar, pid)
        (st.success if ok_ else st.error)(msg_)

    st.divider()
    bayrak = OTO_BAYRAK[pid]
    oto = st.toggle(f"🤖 {p['ad']} stok/fiyatı her senkronizasyondan sonra otomatik güncelle", value=bool(ayarlar.get(bayrak)), key=f"oto_{pid}")
    if oto != bool(ayarlar.get(bayrak)):
        ayarlar[bayrak] = oto
        ayar_yaz(ayarlar)
    st.divider()
    pazar_ayar_formu(pid)
    if pid == "ptt":
        with st.expander("🔎 PTT kategori ID bulucu (kategori adından ID bul)"):
            ptt_kategori_bulucu()
    if pid == "idefix":
        if not _i(pa_al(ayarlar, pid).get("brand_id")) and not tedarikci_marka_var_mi(ayarlar, "idefix", "brand_id"):
            st.error("⚠️ İdefix 'Marka ID' boş: bu yüzden hiçbir ürün gönderilemiyor. Aşağıdaki '🏷️ İdefix marka ID bulucu' kutusunu açıp "
                     "markanızın adını yazın, 'Marka ara' ile bulup 'Bu markayı Marka ID olarak kaydet'e basın. "
                     "Marka listede yoksa İdefix destekten markanızı eklemelerini isteyin.")
        with st.expander("🏷️ İdefix marka ID bulucu (marka adından ID bul)", expanded=not _i(pa_al(ayarlar, pid).get("brand_id"))):
            idefix_marka_bulucu()
    if pid == "n11":
        with st.expander("🔎 N11 kategori ID bulucu (kategori adından ID bul)"):
            n11_kategori_bulucu()
    if pid == "idefix":
        with st.expander("🔎 İdefix kategori ID bulucu (kategori adından ID bul)"):
            idefix_kategori_bulucu()
    if pid == "hb":
        with st.expander("🔎 Hepsiburada kategori ID bulucu (kategori adından ID bul)"):
            hb_kategori_bulucu()
    if pid == "trendruum":
        with st.expander("🔎 Trendruum kategori ID bulucu (kategori adından ID bul)"):
            trendruum_kategori_bulucu()
    if pid == "pazarama":
        with st.expander("🏷️ Pazarama marka ID bulucu (marka adından ID bul)", expanded=not guid_mi(pa_al(ayarlar, pid).get("brand_id"))):
            pazarama_marka_bulucu()
    if pid in ("n11", "idefix", "trendruum", "ptt", "hb", "pazarama"):
        with st.expander("🗂️ Kategori eşleştirme (tedarikçi kategorisi → pazar yeri kategori ID)"):
            kategori_esleme_editoru(pid)


def tarih_nesnesi(t):
    t = str(t or "").strip()
    for bicim, uz in (("%d.%m.%Y %H:%M", 16), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(t[:uz], bicim)
        except ValueError:
            continue
    return None


def siparis_stok_metni(u, stok_harita, onek):
    sku = str(u.get("sku") or "")
    ham_sku = sku[len(onek):] if (onek and sku.startswith(onek)) else sku
    n = stok_harita.get(ham_sku, stok_harita.get(sku))
    if n is None:
        return "tedarikçi stoğu: bulunamadı"
    if int(n) <= 0:
        return "⚠️ **tedarikçi stoğu: 0 (STOK YOK, hemen kontrol edin)**"
    return f"tedarikçi stoğu: {int(n)}"


KUTU_RENK = {
    "hb": ("#ff5a1f", "#ff9a3c"), "trendyol": ("#f59e0b", "#fcd34d"), "n11": ("#5b21b6", "#8b5cf6"),
    "idefix": ("#059669", "#34d399"), "ptt": ("#0369a1", "#38bdf8"), "trendruum": ("#db2777", "#f472b6"), "pazarama": ("#0284c7", "#7dd3fc"),
}
DURUM_RENK = {"yeni": "#2563eb", "hazir": "#ea580c", "kargoda": "#7c3aed", "teslim": "#16a34a", "iptal": "#dc2626"}
PANEL_ADRES = {
    "hb": "https://merchant.hepsiburada.com/", "trendyol": "https://partner.trendyol.com/",
    "n11": "https://so.n11.com/", "trendruum": "https://www.trendruum.com/", "idefix": "https://merchant.idefix.com/",
    "ptt": "https://merchant.pttavm.com/", "pazarama": "https://isortagim.pazarama.com/",
}
SIPARIS_PAZARLARI = ("hb", "trendyol", "n11", "trendruum", "ptt", "idefix", "pazarama")


def _e(x):
    return html.escape(str(x if x is not None else ""))


def siparis_karti_css():
    return """<style>
.sc{border-radius:16px;overflow:hidden;background:#fff;border:1px solid #e2e8f0;box-shadow:0 4px 14px rgba(15,23,42,.10);margin-bottom:6px}
.sc .bas{padding:12px 16px;color:#fff}
.sc .bas b{font-size:1.15rem;letter-spacing:.3px}
.sc .bas small{display:block;opacity:.92;margin-top:2px}
.sc .chip{display:inline-block;color:#fff;border-radius:999px;padding:3px 12px;font-weight:700;font-size:.8rem;margin-top:6px}
.sc .alici{padding:12px 16px;background:#eff6ff;border-bottom:1px solid #dbeafe;font-size:.9rem;line-height:1.5}
.sc .alici span{display:inline-block;min-width:58px;font-weight:700;color:#1e3a8a}
.sc .urun{margin:12px 16px;padding:10px 12px;border-left:5px solid #2563eb;background:#f8fafc;border-radius:8px;font-size:.88rem}
.sc .urun b{color:#0f172a}
.sc .urun .sku{color:#475569;font-size:.8rem}
.sc .ok{color:#15803d;font-weight:600}.sc .kotu{color:#b91c1c;font-weight:700}
.sc .alt{padding:4px 16px 12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px}
.sc .tutar{font-size:1.3rem;font-weight:800;color:#c2410c}
.sc .son{background:#fff7ed;color:#9a3412;border-radius:8px;padding:3px 10px;font-weight:600;font-size:.82rem}
.sc .kargo{padding:0 16px 8px;font-size:.9rem;color:#334155}
.sc .uy{margin:0 16px 10px;padding:8px 10px;background:#fef9c3;border-radius:8px;color:#854d0e;font-size:.82rem}
.ab{display:inline-block;padding:7px 12px;border-radius:9px;color:#fff!important;font-weight:700;font-size:.82rem;text-decoration:none!important;margin:2px 4px 2px 0}
.kutu{border-radius:16px;padding:14px 16px;color:#fff;box-shadow:0 4px 14px rgba(15,23,42,.18);margin-bottom:6px}
.kutu h4{margin:0;color:#fff;font-size:1.05rem;letter-spacing:.5px}
.kutu .say{margin-top:8px;font-size:.9rem;line-height:1.55}
.kutu .say b{background:rgba(255,255,255,.25);border-radius:8px;padding:2px 9px;margin-right:4px}
</style>"""


_SIP_TED = _P("_SIP_TED", lambda: {})
_SIP_FIYAT = _P("_SIP_FIYAT", lambda: {})  # barkod -> tedarikçi adı (sipariş kartında "kimden alınacak" göstermek için)


def siparis_ted_doldur(urunler_df):
    """Sipariş sayfaları açılırken çağrılır; ürünlerin hangi tedarikçiden geldiğini hafızaya alır."""
    _SIP_TED.clear()
    _SIP_FIYAT.clear()
    try:
        if urunler_df is not None and not urunler_df.empty:
            _SIP_TED.update(urunler_df.groupby("barkod")["tedarikci"].first().astype(str).to_dict())
            if "satis_fiyati" in urunler_df.columns:
                _SIP_FIYAT.update({str(k): _f(v) for k, v in urunler_df.groupby("barkod")["satis_fiyati"].first().items()})
    except Exception:
        pass


def siparis_stok_html(u, stok_harita, onek):
    t = siparis_stok_metni(u, stok_harita, onek).replace("**", "").replace("⚠️ ", "")
    sinif = "ok" if (": " in t and t.split(": ")[-1].strip().isdigit() and int(t.split(": ")[-1]) > 0) else "kotu"
    sku = str(u.get("sku") or "")
    ham_sku = sku[len(onek):] if (onek and sku.startswith(onek)) else sku
    ted = _SIP_TED.get(ham_sku) or _SIP_TED.get(sku)
    ted_html = f' · <b>🏬 Tedarikçi: {_e(ted)}</b>' if ted else ""
    fiyat_html = ""
    try:
        pf = _SIP_FIYAT.get(ham_sku) or _SIP_FIYAT.get(sku)
        bf = _f(u.get("fiyat"))
        if pf and bf:
            fiyat_html = f' · panel satış: {_e(para_metni(pf))}'
            if bf > pf * 1.25 or bf < pf * 0.75:
                fiyat_html += f' <b style="color:#b91c1c">⚠️ pazardaki birim fiyat panelden {bf / pf:.1f} kat farklı: pazardaki fiyatı kontrol edin</b>'
    except Exception:
        pass
    return f'<span class="{sinif}">{_e(t)}</span>{ted_html}{fiyat_html}'


def siparis_aktar_metni(o):
    """Başka bir sisteme (ör. Colezium) elle aktarmak için sipariş özeti."""
    satir = [f"Pazar: {PAZAR_AD.get(o.get('pid'), o.get('pid'))}", f"Sipariş no: {o.get('no')}", f"Paket no: {o.get('paket_no', '')}",
             f"Tarih: {o.get('tarih')}", f"Alıcı: {o.get('alici')}", f"Telefon: {o.get('telefon', '')}", f"Adres: {o.get('adres')}",
             f"Kargo: {o.get('kargo', '')}", f"Kargo barkodu: {o.get('barkod', '')}", f"Tutar: {para_metni(o.get('tutar'))}", "Ürünler:"]
    for u in o.get("urunler", []):
        satir.append(f"  - {u.get('ad')} | SKU {u.get('sku', '')} | adet {u.get('adet')}")
    return "\n".join(satir)


def siparis_karti(o, stok_harita, onek, anahtar="k"):
    pid = o.get("pid") or "hb"
    c1, c2 = KUTU_RENK.get(pid, ("#334155", "#64748b"))
    durum = o.get("durum", "yeni")
    etiket = DURUM_ETIKET.get(durum, durum)
    no = o.get("no") or o.get("paket_no") or "-"
    urunler = ""
    for u in o.get("urunler", []):
        fiyat = f" · {_e(para_metni(u['fiyat']))}" if u.get("fiyat") else ""
        urunler += (f'<div class="urun"><b>{_e(u.get("ad"))}</b><br>'
                    f'<span class="sku">SKU: {_e(u.get("sku", ""))} | Adet: <b>{_e(u.get("adet"))}</b>{fiyat}</span><br>'
                    f'{siparis_stok_html(u, stok_harita, onek)}</div>')
    kargo = " · ".join(x for x in (o.get("kargo", ""),) if x)
    uyari = f'<div class="uy">⚠️ {_e(o["uyari"])}</div>' if o.get("uyari") else ""
    son = f'<span class="son">⏰ {_e(o["teslim_son"])}</span>' if o.get("teslim_son") else ""
    kart = (
        f'<div class="sc"><div class="bas" style="background:linear-gradient(135deg,{c1},{c2})">'
        f'<b>📦 {_e(no)}</b><small>{_e(PAZAR_AD.get(pid, pid))} · {_e(o.get("tarih"))}'
        f'{(" · Paket " + _e(o["paket_no"])) if o.get("paket_no") and o.get("paket_no") != no else ""}</small>'
        f'<span class="chip" style="background:{DURUM_RENK.get(durum, "#334155")}">{_e(etiket)}</span></div>'
        f'<div class="alici"><span>Alıcı:</span> <b>{_e(o.get("alici") or "(bilgi yok)")}</b><br>'
        f'<span>Adres:</span> {_e(o.get("adres") or "(bilgi yok)")}'
        f'{("<br><span>Telefon:</span> " + _e(o["telefon"])) if o.get("telefon") else ""}</div>'
        f'{uyari}{urunler}'
        f'<div class="alt"><span class="tutar">{_e(para_metni(o.get("tutar")))}</span>{son}</div>'
        f'{("<div class=kargo>🚚 " + _e(kargo) + "</div>") if kargo else ""}</div>'
    )
    st.markdown(siparis_karti_css(), unsafe_allow_html=True)
    st.markdown(kart, unsafe_allow_html=True)
    if o.get("barkod"):
        st.caption("Kargo barkodu (sağdaki simgeyle kopyalayın)")
        st.code(str(o["barkod"]), language=None)
    panel = PANEL_ADRES.get(pid, "#")
    ad_p = PAZAR_AD.get(pid, pid)
    dugmeler = "".join(
        f'<a class="ab" style="background:{renk}" href="{panel}" target="_blank" rel="noopener">{etk}</a>'
        for etk, renk in (("🏷️ Kargo Etiketi", "#ea580c"), ("🚚 Kargo Değiştir", "#0ea5e9"),
                          ("✂️ Paketi Böl", "#a16207"), ("✖ İptal", "#dc2626")))
    st.markdown(dugmeler, unsafe_allow_html=True)
    st.caption(f"Bu işlemler şimdilik {ad_p} satıcı panelinde yapılır (düğmeler paneli açar). Paket no: {o.get('paket_no') or no}")
    st.download_button("📋 Siparişi Aktar (metin dosyası)", siparis_aktar_metni(o).encode("utf-8"),
                       file_name=f"siparis_{pid}_{no}.txt", mime="text/plain", key=f"aktar_{anahtar}_{pid}_{no}")
    if o.get("ham"):
        with st.expander("Ham veri (kontrol için)"):
            st.json(o["ham"])


_SIP_ORTAK = _P("_SIP_ORTAK", lambda: {})  # tüm oturumlar için ortak sipariş önbelleği: pid -> {"liste","hata","t"}


_SIP_YOLDA = _P("_SIP_YOLDA", lambda: {})  # şu an arka planda çekilmekte olan pazarlar: pid -> başlangıç zamanı
_SIP_KILIT = _P("_SIP_KILIT", threading.Lock)


def _sip_arka_plan_cek(pid):
    """Çekimi ayrı bir iş parçacığında yapar ve EN FAZLA 60 sn bekler: yanıt gelmezse kutuya zaman aşımı hatası yazılır
    (iş parçacığı sürerse, bitince gerçek veri bunun üstüne yazılır)."""
    sonuc = {}

    def is_():
        try:
            sonuc["d"] = {"liste": siparis_cek(ayarlar, pid, 72), "hata": None, "t": time.time()}
        except Exception as e:
            sonuc["d"] = {"liste": [], "hata": str(e)[:200], "t": time.time()}
        _SIP_ORTAK[pid] = sonuc["d"]  # geç de olsa gerçek sonuç yazılır
        with _SIP_KILIT:
            _SIP_YOLDA.pop(pid, None)

    th = threading.Thread(target=is_, daemon=True)
    th.start()
    th.join(60)
    if th.is_alive():
        _SIP_ORTAK[pid] = {"liste": [], "hata": "Zaman aşımı: pazar yeri 60 sn içinde yanıt vermedi (arka planda denemeye devam ediyor; 'Yenile'ye basın).", "t": time.time()}
        with _SIP_KILIT:
            _SIP_YOLDA.pop(pid, None)


def ana_siparisleri_yukle(zorla=False):
    """Bağlı pazarların siparişlerini önbelleğe alır (5 dk, oturumlar arası ortak). Çekim ARKA PLANDA yapılır:
    sayfa beklemez, eldeki (eski) veriyi hemen gösterir; yeni veri gelince sayfa kendini yeniler."""
    onbellek = st.session_state.setdefault("ana_sip", {})
    simdi = time.time()
    with _SIP_KILIT:  # 150 sn'den uzun süren çekim zaman aşımı sayılır (kutu sonsuza kadar 'çekiliyor' demesin)
        for p_, t0 in list(_SIP_YOLDA.items()):
            if simdi - t0 > 150:
                _SIP_YOLDA.pop(p_, None)
                if p_ not in _SIP_ORTAK:
                    _SIP_ORTAK[p_] = {"liste": [], "hata": "Zaman aşımı: pazar yeri 150 sn içinde yanıt vermedi. 'Yenile'ye basarak tekrar deneyin.", "t": simdi}
    for p_, d_ in list(_SIP_ORTAK.items()):  # başka oturumda ya da arka planda daha yeni çekilmişse onu kullan
        if p_ not in onbellek or d_["t"] > onbellek[p_]["t"]:
            onbellek[p_] = d_
    for p in SIPARIS_PAZARLARI:
        if not pazar_bagli(ayarlar, p):
            continue
        eski = onbellek.get(p)
        if zorla or eski is None or simdi - eski["t"] > 300:
            with _SIP_KILIT:
                if p in _SIP_YOLDA:
                    continue
                _SIP_YOLDA[p] = simdi
            threading.Thread(target=_sip_arka_plan_cek, args=(p,), daemon=True).start()
    return onbellek


_ANA_ONB = {}


def ana_siparis_kutulari():
    st.markdown(siparis_karti_css(), unsafe_allow_html=True)
    b1, b2 = st.columns([4, 1])
    b1.markdown("### 🧾 Siparişler")
    zorla = bool(gen(b2.button, "🔄 Yenile", key="ana_sip_yenile"))
    if zorla:
        st.session_state["_sip_bekle"] = 0
    veri = ana_siparisleri_yukle(zorla)
    stok_harita = {}
    try:
        _im = _urun_tablo_imzasi()
        _c = _ANA_ONB.get("c")
        if _c is not None and _im is not None and _c[0] == _im and _SIP_TED:
            stok_harita = _c[1]  # ürün tablosu değişmediyse 87 bin satırı her tıklamada yeniden gruplama
        else:
            _u = urunleri_oku()
            if not _u.empty:
                stok_harita = _u.groupby("barkod")["stok"].max().to_dict()
            siparis_ted_doldur(_u)
            _ANA_ONB["c"] = (_im, stok_harita)
    except Exception:
        pass
    kutular = list(PAZAR.keys())
    secili = st.session_state.get("ana_sec")
    for i in range(0, len(kutular), 3):
        kol = st.columns(3)
        for j, pid in enumerate(kutular[i:i + 3]):
            with kol[j]:
                c1, c2 = KUTU_RENK[pid]
                ad = PAZAR_AD[pid]
                ikon = PAZAR[pid]["ikon"]
                d = veri.get(pid)
                if pid not in SIPARIS_PAZARLARI:
                    icerik = "Sipariş çekme bu pazar için desteklenmiyor."
                    aktif = []
                elif not pazar_bagli(ayarlar, pid):
                    icerik = "API bilgileri eksik."
                    aktif = []
                elif d is None and pid in _SIP_YOLDA:
                    icerik = "⏳ Siparişler çekiliyor…"
                    aktif = []
                elif d and d["hata"]:
                    icerik = f"⚠️ Hata: {_e(d['hata'])}"
                    aktif = []
                else:
                    liste = d["liste"] if d else []
                    yeni = [o for o in liste if o["durum"] in ("yeni", "hazir")]
                    kargo = [o for o in liste if o["durum"] == "kargoda"]
                    aktif = yeni
                    if not liste:
                        icerik = "Sipariş yok"
                    else:
                        parcalar = []
                        n_y = sum(1 for o in liste if o["durum"] == "yeni")
                        n_h = sum(1 for o in liste if o["durum"] == "hazir")
                        if n_y:
                            parcalar.append(f"<b>{n_y}</b> Yeni")
                        if n_h:
                            parcalar.append(f"<b>{n_h}</b> Gönderime Hazır")
                        if kargo:
                            parcalar.append(f"<b>{len(kargo)}</b> Kargoda")
                        icerik = "<br>".join(parcalar) or "Bekleyen sipariş yok"
                st.markdown(f'<div class="kutu" style="background:linear-gradient(135deg,{c1},{c2})"><h4>{ikon} {_e(ad.upper())}</h4>'
                            f'<div class="say">{icerik}</div></div>', unsafe_allow_html=True)
                for k, o in enumerate(aktif[:8]):
                    anahtar = f"{pid}|{o.get('id')}|{o.get('no')}"
                    ozet = f"{o.get('no') or o.get('paket_no')} · {str(o.get('alici') or '')[:18]} · {para_metni(o.get('tutar'))}"
                    if gen(st.button, ozet, key=f"ana_sip_{pid}_{k}", type="primary" if secili == anahtar else "secondary"):
                        st.session_state["ana_sec"] = anahtar
                        st.rerun()
                if len(aktif) > 8:
                    st.caption(f"+{len(aktif) - 8} sipariş daha: {ad} > Siparişlerim")
    if secili:
        bulunan = None
        for pid, d in veri.items():
            for o in d["liste"]:
                if f"{pid}|{o.get('id')}|{o.get('no')}" == secili:
                    bulunan = o
        if bulunan:
            with st.container(border=True):
                kapat = gen(st.button, "✖ Detayı kapat", key="ana_sip_kapat")
                onek = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "") if bulunan.get("pid") == "hb" else ""
                siparis_karti(bulunan, stok_harita, onek, anahtar="ana")
                if kapat:
                    st.session_state.pop("ana_sec", None)
                    st.rerun()


def sip_yenile_bekle():
    """Arka planda sipariş çekimi sürerken sayfayı 2 sn'de bir yeniler (en fazla ~160 sn); bitince ya da başka sayfaya geçilince durur."""
    if _SIP_YOLDA and st.session_state.get("sayfa") == "Anasayfa":
        n = st.session_state.get("_sip_bekle", 0)
        if n < 150:
            st.session_state["_sip_bekle"] = n + 1
            time.sleep(2)
            st.rerun()
    else:
        st.session_state["_sip_bekle"] = 0


def pazar_siparis(pid):
    p = PAZAR[pid]
    st.title(f"{p['ikon']} {p['ad']} Siparişlerim")
    if pid not in SIPARIS_PAZARLARI:
        st.info(f"{p['ad']} için sipariş çekme henüz desteklenmiyor.")
        return
    bugun = simdi_tr().date()
    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 2, 2])
        bas = c1.date_input("Başlangıç", bugun - timedelta(days=7), key=f"sp_bas_{pid}")
        bit = c2.date_input("Bitiş", bugun, key=f"sp_bit_{pid}")
        c3.write("")
        if gen(c3.button, "🔄 Siparişleri Çek", type="primary", key=f"sp_cek_{pid}"):
            try:
                saat = max(1, int((simdi_tr() - datetime.combine(bas, datetime.min.time())).total_seconds() // 3600) + 1)
                with st.spinner("Siparişler çekiliyor..."):
                    st.session_state[f"sip_{pid}"] = siparis_cek(ayarlar, pid, saat)
                st.session_state[f"sip_zaman_{pid}"] = simdi_tr().strftime("%d.%m.%Y %H:%M")
                st.session_state[f"sip_say_{pid}"] = 24
            except Exception as e:
                st.error(f"Hata: {e}")
    liste = st.session_state.get(f"sip_{pid}")
    if liste is None:
        st.info("Tarih aralığını seçip 'Siparişleri Çek' düğmesine tıklayın.")
        return
    if pid in ("ptt", "idefix", "pazarama") and SIPARIS_TANI.get(pid):
        with st.expander("🔎 Çekme ayrıntısı (sipariş görünmüyorsa buraya bakın)", expanded=not liste):
            st.caption("Bu pazarın sipariş API'sinin ayrıntısına erişemediğim için birkaç biçim denenir; sonuçlar burada. Sipariş çıkmıyorsa bu bölümün ekran görüntüsünü gönderin.")
            st.json(SIPARIS_TANI.get(pid))
    if pid == "hb" and SIPARIS_TANI:
        if not liste:
            st.warning("Hepsiburada bu çekimde hiç sipariş döndürmedi. Aşağıdaki ayrıntı nedenini gösterir; siparişleriniz 'teslim edildi' ya da 'iptal' ise bu servislerde görünmeyebilir.")
        with st.expander("🔎 Çekme ayrıntısı (sipariş görünmüyorsa buraya bakın)", expanded=not liste):
            st.caption("Hepsiburada'nın döndürdüğü ham sonuç. Sipariş sayısı 0 ise ve beklediğiniz sipariş varsa bu bölümün ekran görüntüsünü gönderin.")
            st.json(dict(SIPARIS_TANI))
    liste = [o for o in liste if (tarih_nesnesi(o.get("tarih")) is None) or (bas <= tarih_nesnesi(o.get("tarih")).date() <= bit)]
    gruplar = {"Tüm Siparişler": None, "Bekleyen": ("yeni", "hazir"), "Kargoda": ("kargoda",),
               "Tamamlandı": ("teslim",), "İptal / Sorunlu": ("iptal",)}
    sayilar = {ad: (len(liste) if d is None else sum(1 for o in liste if o["durum"] in d)) for ad, d in gruplar.items()}
    secenekler = [f"{ad} ({n})" for ad, n in sayilar.items()]
    pills = getattr(st, "pills", None)
    secim = pills("Durum", secenekler, default=secenekler[0], key=f"sp_durum_{pid}", label_visibility="collapsed") if pills else \
        st.radio("Durum", secenekler, horizontal=True, key=f"sp_durum_{pid}", label_visibility="collapsed")
    secim = secim or secenekler[0]
    ad_secim = list(gruplar)[secenekler.index(secim)]
    ara = st.text_input("🔍 Sipariş no, müşteri, ürün, barkod ara", key=f"sp_ara_{pid}")
    f = liste if gruplar[ad_secim] is None else [o for o in liste if o["durum"] in gruplar[ad_secim]]
    if ara.strip():
        n_ = tr_norm(ara)
        f = [o for o in f if n_ in tr_norm(" ".join([str(o.get("no", "")), str(o.get("paket_no", "")), str(o.get("alici", ""))] +
             [str(u.get("ad", "")) + " " + str(u.get("sku", "")) for u in o.get("urunler", [])]))]
    m1, m2, m3 = st.columns(3)
    m1.metric("Listelenen sipariş", len(f))
    m2.metric("Bekleyen", sayilar["Bekleyen"])
    m3.metric("Toplam tutar", para_metni(sum(_f(o.get("tutar")) for o in f)))
    z = st.session_state.get(f"sip_zaman_{pid}")
    if z:
        st.caption(f"Son çekilme: {z}")
    if not f:
        st.info("Bu filtreyle sipariş bulunamadı.")
        if pid == "hb":
            st.caption("Not: Hepsiburada'nın sipariş servisleri yalnızca (1) paketlenmeyi bekleyen ÖDEMESİ TAMAMLANMIŞ yeni siparişleri ve (2) gönderime hazır paketleri listeler. Kargoya verilmiş, teslim edilmiş ya da iptal olmuş siparişler bu servislerde görünmez; onları Hepsiburada satıcı panelinden izleyin.")
        return
    stok_harita = {}
    try:
        _u = urunleri_oku()
        if not _u.empty:
            stok_harita = _u.groupby("barkod")["stok"].max().to_dict()
        siparis_ted_doldur(_u)
    except Exception:
        pass
    onek = str(pa_al(ayarlar, "hb").get("sku_prefix", "") or "") if pid == "hb" else ""
    sirali = sorted(f, key=lambda o: tarih_nesnesi(o.get("tarih")) or datetime.min, reverse=True)
    sayi = st.session_state.setdefault(f"sip_say_{pid}", 24)
    gorunen = sirali[:sayi]
    for i in range(0, len(gorunen), 2):
        kol = st.columns(2)
        for j, o in enumerate(gorunen[i:i + 2]):
            with kol[j]:
                siparis_karti(o, stok_harita, onek, anahtar=f"{pid}_{i}_{j}")
    if len(sirali) > sayi and gen(st.button, f"⬇️ Daha fazla göster ({sayi}/{len(sirali)})", key=f"sip_daha_{pid}"):
        st.session_state[f"sip_say_{pid}"] = sayi + 24
        st.rerun()


def _satir_yuksekligi():
    """Streamlit sürümü destekliyorsa tablo satırlarını yükseltir (görseller büyük ve net görünür)."""
    try:
        import inspect
        if "row_height" in inspect.signature(st.dataframe).parameters:
            return {"row_height": 76}
    except Exception:
        pass
    return {}


def galeri_goster(f, kilit, sayfa_boy=48):
    """Büyük, ortalanmış, net ve canlı görselli ürün ızgarası. Sayfa numarası yok: aşağı indikçe yeni ürünler eklenir."""
    import html as _html
    if f.empty:
        st.info("Gösterilecek ürün yok.")
        return
    toplam = len(f)
    imza = (toplam, str(f["barkod"].iloc[0]), str(f["barkod"].iloc[-1]))
    if st.session_state.get("galeri_imza") != imza:  # filtre/arama değişti: baştan başla
        st.session_state["galeri_imza"] = imza
        st.session_state["galeri_say"] = sayfa_boy
    sayi = min(int(st.session_state.get("galeri_say", sayfa_boy)), toplam)
    parca = f.iloc[:sayi]
    st.markdown("""<style>
.sg{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:14px}
.sk{background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:10px;text-align:center;box-shadow:0 1px 4px rgba(0,0,0,.06)}
.sk .im{height:170px;display:flex;align-items:center;justify-content:center;background:#f8fafc;border-radius:10px;overflow:hidden}
.sk img{max-width:100%;max-height:100%;object-fit:contain;image-rendering:auto;filter:saturate(1.18) contrast(1.06) brightness(1.03)}
.sk .ad{font-size:.82rem;font-weight:600;margin:8px 0 2px;line-height:1.25;height:2.5em;overflow:hidden;color:#111827}
.sk .bk{font-size:.74rem;color:#2563eb}
.sk .st{font-size:.78rem;color:#374151;margin-top:3px}
.sk .t{color:#dc2626;font-weight:700}
</style>""", unsafe_allow_html=True)
    kartlar = []
    for _, row in parca.iterrows():
        img = str(row.get("gorsel", "") or "")
        im = (f'<img src="{_html.escape(img, quote=True)}" loading="lazy" referrerpolicy="no-referrer">'
              if img.startswith("http") else "📷")
        stok = _i(row.get("stok"))
        stok_h = f'<span class="t">TÜKENDİ</span>' if stok <= 0 else f"Stok <b>{stok}</b>"
        kil = " 🔒" if str(row.get("barkod")) in kilit else ""
        kartlar.append(
            f'<div class="sk"><div class="im">{im}</div>'
            f'<div class="ad">{_html.escape(str(row.get("urun_adi") or "İsimsiz Ürün"))}{kil}</div>'
            f'<div class="bk">{_html.escape(str(row.get("barkod", "-")))}</div>'
            f'<div class="st">{stok_h} · {_f(row.get("satis_fiyati")):.2f} ₺</div></div>')
    st.markdown('<div class="sg">' + "".join(kartlar) + "</div>", unsafe_allow_html=True)
    st.caption(f"{sayi:,} / {toplam:,} ürün gösteriliyor")
    if sayi < toplam:
        if gen(st.button, f"⬇️ Daha fazla göster (+{sayfa_boy})", key="galeri_daha"):
            st.session_state["galeri_say"] = sayi + sayfa_boy
            st.rerun()
        try:  # aşağı inince düğme ekrana girdiğinde kendiliğinden basılır (çalışmazsa düğmeyi elle kullanın)
            import streamlit.components.v1 as _cmp
            _cmp.html("""<script>
(function(){
  try{
    var d = window.parent.document;
    var bul = function(){ var b = d.querySelectorAll('button'); for (var i=0;i<b.length;i++){ if ((b[i].innerText||'').indexOf('Daha fazla göster (+')>=0) return b[i]; } return null; };
    var dugme = bul(); if(!dugme) return;
    var io = new IntersectionObserver(function(es){ es.forEach(function(e){ if(e.isIntersecting){ io.disconnect(); setTimeout(function(){ dugme.click(); }, 150); } }); }, {rootMargin:'400px'});
    io.observe(dugme);
  }catch(e){}
})();
</script>""", height=0)
        except Exception:
            pass


# Gerçek ürün/üretici markaları: başlığın başında geçiyorsa ürün o markanındır (marka alanı farklıysa risk)
URETICI_MARKALAR = (
    "dux ducis", "baseus", "ugreen", "anker", "hoco", "remax", "torima", "gor", "jbl", "sony", "philips", "logitech", "razer",
    "dyson", "braun", "tefal", "bosch", "arzum", "karaca", "stanley", "nike", "adidas", "puma", "lacoste", "gucci", "louis vuitton",
    "chanel", "versace", "calvin klein", "tommy", "levi", "converse", "rolex", "casio", "fossil", "lego", "disney", "marvel",
    "barbie", "hello kitty", "mattel", "hasbro", "playmobil", "canon", "nikon", "gopro",
)
# Telefon / cihaz marka-model adları: çoğu 'iPhone 15 kılıf', 'Vivo Y20 cam' gibi uyumluluk bilgisidir; varsayılan olarak taranmaz
CIHAZ_MARKALARI = (
    "apple", "iphone", "airpods", "samsung", "xiaomi", "redmi", "huawei", "oppo", "realme", "vivo", "oneplus", "honor",
    "lg", "hp", "lenovo", "asus", "dell", "nintendo", "playstation", "xbox",
)
RISKLI_MARKALAR = URETICI_MARKALAR + CIHAZ_MARKALARI


def marka_risk_tara(df, ilk_kelime=4, cihaz_dahil=False):
    """Başlığında bilinen marka adı geçen ürünleri bulur. ilk_kelime: yalnız başlığın ilk N kelimesine bakar; 0 = tüm başlık.
    cihaz_dahil=False iken telefon/cihaz adları (iPhone, Samsung, Vivo...) sayılmaz. Dönüş: {marka: [(barkod, başlık), ...]}"""
    liste = RISKLI_MARKALAR if cihaz_dahil else URETICI_MARKALAR
    kalip = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(m) for m in sorted(liste, key=len, reverse=True)) + r")(?![a-z0-9])")
    out = {}
    for barkod, ad in zip(df["barkod"].astype(str), df["urun_adi"].astype(str)):
        n = tr_norm(ad)
        if ilk_kelime:
            n = " ".join(n.split()[:ilk_kelime])
        for m in set(kalip.findall(n)):
            out.setdefault(m, []).append((barkod, ad))
    return out


def marka_risk_tarayici(df):
    with st.expander("⚠️ Marka riski tarayıcı (başlığında tanınmış marka adı geçen ürünler)"):
        st.caption("Başka bir markanın adını taşıyan ürünler, pazar yerlerinde 'hatalı marka / orijinal olmayan ürün' ihlaline yol açabilir. "
                   "Bu araç başlıklarda bilinen marka adlarını arar. Çıkan her ürün sorunlu değildir (örneğin 'Samsung uyumlu kılıf'); listeye bakıp karar verin. "
                   "Seçtiğiniz markaların ürünleri satıştan kaldırılır (stok 0 + kilit); ürün silinmez, istediğinizde kilit kaldırılır.")
        k1, k2 = st.columns([2, 1])
        dar = k1.checkbox("Sadece başlığın ilk 4 kelimesinde geçenler", value=True, key="mr_dar")
        cihaz = k1.checkbox("Telefon/cihaz adlarını da say (iPhone, Samsung, Vivo...; çoğu sadece uyumluluk bilgisidir)", value=False, key="mr_cihaz")
        if gen(k2.button, "🔍 Tara", key="mr_tara"):
            with st.spinner("Taranıyor..."):
                st.session_state["mr_sonuc"] = marka_risk_tara(df, 4 if dar else 0, cihaz)
        sonuc = st.session_state.get("mr_sonuc")
        if sonuc is None:
            return
        if not sonuc:
            st.success("Bilinen marka adı taşıyan ürün bulunmadı.")
            return
        tablo = pd.DataFrame({"Marka": list(sonuc), "Ürün": [len(v) for v in sonuc.values()],
                              "Örnek başlık": [v[0][1][:90] for v in sonuc.values()]}).sort_values("Ürün", ascending=False).reset_index(drop=True)
        st.dataframe(tablo, hide_index=True, use_container_width=True)
        secili = st.multiselect("Satıştan kaldırılacak markalar", list(tablo["Marka"]), key="mr_sec")
        barkodlar = sorted({b for m in secili for b, _ in sonuc[m]})
        if barkodlar:
            st.warning(f"{len(barkodlar):,} ürünün stoğu 0 yapılıp kilitlenecek ve bağlı pazar yerlerine gönderilecek.")
            onay = st.checkbox("Onaylıyorum", key="mr_onay")
            if gen(st.button, "🔒 Seçili markaların ürünlerini satıştan kaldır", key="mr_btn", disabled=not onay):
                _ayr = sifir_ayrinti_al(barkodlar)
                sonuc_g = stok_sifirla(ayarlar, barkodlar, True)
                st.session_state["urun_sifir_kart"] = (_ayr, sonuc_g)
                st.session_state["urun_sifir_sonuc"] = [f"{len(barkodlar):,} ürünün stoğu sıfırlandı ve kilitlendi."] + [
                    f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc_g]
                st.session_state.pop("mr_sonuc", None)
                st.rerun()


def fiyat_tutarlilik_paneli(df):
    with st.expander("💲 Fiyat tutarlılık raporu (panel ↔ pazara son gönderilen fiyat, uç oranlar)"):
        st.caption("1) Panelin şu an hesapladığı fiyat ile o pazara EN SON GÖNDERİLEN fiyat farklıysa ürün listelenir (güncelleme gitmemiş demektir). "
                   "2) Satış/alış oranı çok yüksek ya da çok düşük ürünler uyarılır (yanlış XML fiyatı gibi). "
                   "Not: Bu rapor pazar yerinin kendi sayfasını okumaz; paneli en son neyin gönderildiğiyle karşılaştırır.")
        bagli = [p_ for p_ in GUNCELLEYICI if pazar_bagli(ayarlar, p_)]
        if not bagli:
            st.info("Bağlı pazar yeri yok.")
            return
        pz = st.selectbox("Pazar", bagli, format_func=lambda p_: PAZAR_AD.get(p_, p_), key="ftr_pazar")
        esik = st.slider("Fark eşiği (%)", 1, 20, 2, key="ftr_esik")
        if gen(st.button, "🔍 Raporu hazırla", key="ftr_hazirla"):
            with st.spinner("Karşılaştırılıyor..."):
                d = df[df["stok"] > 0].drop_duplicates("barkod").reset_index(drop=True)
                hes = fiyat_artis_uygula(ayarlar, pz, d)
                d = d.assign(hesap=hes["satis_fiyati"].map(_f).values)
                with closing(baglan()) as c:
                    son = pd.read_sql("SELECT barkod, fiyat AS son_fiyat, zaman FROM pazar_son WHERE pazar = ? AND barkod != '__tam__'", c, params=(pz,))
                son["barkod"] = son["barkod"].astype(str)
                d["barkod"] = d["barkod"].astype(str)
                d = d.merge(son, on="barkod", how="left")
                d["alis"] = d["alis_fiyati"].map(_f)
                st.session_state["ftr_sonuc"] = (pz, d)
        v = st.session_state.get("ftr_sonuc")
        if not v or v[0] != pz:
            return
        d = v[1]
        gonderilmis = d[d["son_fiyat"].notna() & (d["son_fiyat"] > 0)]
        fark = gonderilmis[(gonderilmis["son_fiyat"] - gonderilmis["hesap"]).abs() > gonderilmis["hesap"] * esik / 100]
        yok = d[~d.index.isin(gonderilmis.index)]
        oran = d[(d["alis"] > 0) & (d["hesap"] > 0) & ((d["hesap"] / d["alis"] > 6) | (d["hesap"] / d["alis"] < 1.15))]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Stoklu ürün", f"{len(d):,}")
        m2.metric("Fiyatı farklı", f"{len(fark):,}")
        m3.metric("Hiç gönderilmemiş", f"{len(yok):,}")
        m4.metric("Uç satış/alış oranı", f"{len(oran):,}")
        if len(fark):
            st.markdown("**Panel fiyatı ≠ pazara son gönderilen** (en büyük fark üstte):")
            t = fark.assign(Fark=(fark["son_fiyat"] - fark["hesap"]).round(2))
            t = t.reindex(t["Fark"].abs().sort_values(ascending=False).index).head(200)
            st.dataframe(t[["barkod", "urun_adi", "alis", "hesap", "son_fiyat", "Fark", "zaman"]].rename(columns={
                "urun_adi": "Ürün", "alis": "Alış", "hesap": "Panel fiyatı", "son_fiyat": "Son gönderilen", "zaman": "Gönderim zamanı"}), hide_index=True)
            onay = st.checkbox(f"Onaylıyorum: farklı olan ilk {min(len(fark), 3000):,} ürünü {PAZAR_AD.get(pz, pz)}'a şimdi gönder", key="ftr_onay")
            if gen(st.button, "📤 Farklı olanları pazara gönder", key="ftr_gonder", disabled=not onay):
                alt = df[df["barkod"].astype(str).isin(set(fark["barkod"].head(3000)))].drop_duplicates("barkod").reset_index(drop=True)
                with st.spinner("Gönderiliyor..."):
                    ok_, hata_, ozet_ = pazara_gonder(ayarlar, pz, alt)
                st.session_state.pop("ftr_sonuc", None)
                st.session_state["urun_sifir_sonuc"] = [f"{PAZAR_AD.get(pz, pz)}: {ok_} ürün gönderildi, {hata_} hata. {str(ozet_)[:200]}"]
                st.rerun()
        if len(oran):
            st.markdown("**Satış/alış oranı uç olanlar** (6 kattan fazla ya da 1,15 kattan az; XML fiyatını kontrol edin):")
            t = oran.assign(Oran=(oran["hesap"] / oran["alis"]).round(2)).sort_values("Oran", ascending=False).head(200)
            st.dataframe(t[["barkod", "urun_adi", "tedarikci", "alis", "hesap", "Oran"]].rename(columns={
                "urun_adi": "Ürün", "tedarikci": "Tedarikçi", "alis": "Alış", "hesap": "Panel fiyatı"}), hide_index=True)


def urunler_sayfasi():
    st.title("📦 Sistemdeki Ürünler")
    for mesaj in st.session_state.pop("urun_senk_sonuc", []) or []:
        (st.success if mesaj[1] else st.error)(f"{mesaj[0]}: {mesaj[2]}")
    _kart = st.session_state.pop("urun_sifir_kart", None)
    if _kart:
        sifir_sonuc_kart(_kart[0], _kart[1])
    else:
        for mesaj in st.session_state.pop("urun_sifir_sonuc", []) or []:
            st.info(mesaj)
    df = urunleri_oku()
    if df.empty:
        st.warning("Sistemde henüz kayıtlı ürün bulunmuyor.")
        if gen(st.button, "🔄 Stokları tedarikçiden çek", key="urun_stok_cek_bos"):
            st.session_state["urun_senk_sonuc"] = tumunu_senkronla(oto=False)
            st.rerun()
        return
    kilit = stok_sifir_kume(ayarlar)
    fiyat_kilit = fiyat_sabit_sozluk(ayarlar)
    esik = _i(ayarlar.get("kritik_esik")) or 3
    c1, c2 = st.columns([1, 2])
    secenek = ["Tüm Bayiler"] + sorted(df["tedarikci"].dropna().unique().tolist())
    secili = c1.selectbox("🏬 Tedarikçi / Bayi", secenek)
    ara = c2.text_input("🔍 Ürün adı veya barkod ara", "")
    d1, d2 = st.columns([1, 2])
    durum = d1.selectbox("Stok durumu", ["Tümü", "Stokta", "Tükenen", f"Kritik (≤{esik})", "Elle sıfırlananlar"])
    gorunum = d2.radio("Görünüm", ["Tablo (kaydırmalı)", "Galeri (büyük görsel)", "Kart (küçük görsel)"], horizontal=True)

    f = df
    if secili != "Tüm Bayiler":
        f = f[f["tedarikci"] == secili]
    if ara:
        f = urun_ara(f, ara)
    if durum == "Stokta":
        f = f[f["stok"] > 0]
    elif durum == "Tükenen":
        f = f[f["stok"] <= 0]
    elif durum.startswith("Kritik"):
        f = f[f["stok"].between(1, esik)]
    elif durum == "Elle sıfırlananlar":
        f = f[f["barkod"].astype(str).isin(kilit)]
    f = f.reset_index(drop=True)

    top1, top2 = st.columns([2, 1])
    top1.info(f"Toplam **{len(f):,}** ürün listeleniyor. Elle sıfırlanmış: **{len(kilit):,}**")
    if gen(top2.button, "🔄 Stokları tedarikçiden çek", key="urun_stok_cek",
           help="Seçili bayinin (ya da tüm bayilerin) XML'ini yeniler ve stokları güncel haline getirir."):
        with st.spinner("Tedarikçi stokları çekiliyor..."):
            if secili != "Tüm Bayiler" and secili in ayarlar["tedarikciler"]:
                try:
                    sayi = tedarikci_senkron(secili, ayarlar["tedarikciler"][secili], esik, stok_ust_degeri(ayarlar))
                    log_yaz(secili, "OK", f"{sayi} ürün güncellendi")
                    st.session_state["urun_senk_sonuc"] = [(secili, True, f"{sayi} ürün")]
                except Exception as e:
                    st.session_state["urun_senk_sonuc"] = [(secili, False, str(e))]
            else:
                st.session_state["urun_senk_sonuc"] = tumunu_senkronla(oto=False)
        st.rerun()

    _fs_acik = bool(fiyat_sistemi(ayarlar))
    if not _fs_acik:
        st.error("⚠️ FİYAT SİSTEMİ KAPALI: pazarlara tedarikçi (alış) fiyatı gider! Pazar Yerleri → Genel Ayarlar → Fiyat sistemi'ni açıp Kaydet'e basın.")
    # Her bağlı pazar için ayrı fiyat sütunu (hangi pazara hangi fiyat gittiği yan yana görünsün)
    TABLO_TAVAN = 2000
    if gorunum.startswith("Tablo") and len(f) > TABLO_TAVAN:
        st.warning(f"Tabloda hızlı açılması için ilk {TABLO_TAVAN:,} ürün gösteriliyor (toplam {len(f):,}). "
                   "Aramayı, tedarikçi ya da stok filtresini kullanarak istediğiniz ürüne inin.")
        f = f.head(TABLO_TAVAN)
    _pazar_fiyat = {}
    _sira = ["hb", "trendyol", "n11", "idefix", "ptt", "trendruum"]
    for _pz in [x for x in _sira if x in GUNCELLEYICI and pazar_bagli(ayarlar, x)]:
        try:
            if len(f):
                _pazar_fiyat[f"{PAZAR_AD.get(_pz, _pz)} fiyatı"] = fiyat_artis_uygula(ayarlar, _pz, f.copy())["satis_fiyati"].map(_f).round(2).values
        except Exception:
            pass
    if gorunum.startswith("Tablo"):
        v = pd.DataFrame({
            "Görsel": f["gorsel"].where(f["gorsel"].astype(str).str.startswith("http"), None),
            "Ürün": f["urun_adi"], "Barkod": f["barkod"],
            "Pazar barkodu": [(b if b and b != k else "") for k, b in zip(f["barkod"].astype(str), f["barkod"].astype(str).map(lambda k: sabit_barkod(k, True) or ""))],
            "Tedarikçi": f["tedarikci"], "Stok": f["stok"],
            "Alış": f["alis_fiyati"].map(_f).round(2), "Satış": f["satis_fiyati"].map(_f).round(2),
            "Kilit": [("🔒" if b in kilit else "") + ("💲" if b in fiyat_kilit else "")
                      for b in f["barkod"].astype(str)],
        })
        _yer = v.columns.get_loc("Satış") + 1
        for _sn, (_ad, _deg) in enumerate(_pazar_fiyat.items()):
            v.insert(_yer + _sn, _ad, _deg)
        ayar_kol = {
            **{_ad: st.column_config.NumberColumn(_ad, format="%.2f ₺", help="Bu pazar yerine gönderilecek hesaplanmış satış fiyatı (o pazarın komisyonuyla)") for _ad in _pazar_fiyat},
            "Görsel": st.column_config.ImageColumn("Görsel", width="small"),
            "Ürün": st.column_config.TextColumn("Ürün", width="large"),
            "Alış": st.column_config.NumberColumn("Alış", format="%.2f ₺"),
            "Satış": st.column_config.NumberColumn("Satış", format="%.2f ₺"),
        }
        secilen = []
        try:
            def _stok_renk(x):
                try:
                    x = int(x)
                except Exception:
                    return ""
                if x <= 0:
                    return "background-color:#fee2e2;color:#b91c1c;font-weight:700"
                if x <= esik:
                    return "background-color:#fef3c7;color:#b45309;font-weight:700"
                return "background-color:#dcfce7;color:#15803d;font-weight:700"
            _st_ = v.style
            _hucre = getattr(_st_, "map", None) or _st_.applymap  # pandas 2.1+ 'map', eski sürümde 'applymap'
            _v_stil = _hucre(_stok_renk, subset=["Stok"])
            _v_stil = (getattr(_v_stil, "map", None) or _v_stil.applymap)(
                lambda _x: "background-color:#dbeafe;color:#1d4ed8;font-weight:600", subset=["Alış"])
            _v_stil = (getattr(_v_stil, "map", None) or _v_stil.applymap)(
                lambda _x: "color:#7c3aed;font-weight:600", subset=["Satış"])
            olay = st.dataframe(_v_stil, hide_index=True, height=620, column_config=ayar_kol,
                                on_select="rerun", selection_mode="multi-row", key="urun_tablo", **_satir_yuksekligi())
            secilen = list(olay.selection.rows)
        except TypeError:
            st.dataframe(v, hide_index=True, height=620, column_config=ayar_kol)
            st.caption("Bu Streamlit sürümünde satır seçimi yok; stok sıfırlamak için barkodu aşağıya yazın.")
        st.caption("Satırın solundaki kutuyla ürün seçin (birden fazla seçebilirsiniz). Kaydırdıkça tüm liste açılır; sayfa numarası yok.")
        sec_barkod = [str(f.loc[i, "barkod"]) for i in secilen if i < len(f)]
        if not sec_barkod:
            elle = st.text_input("veya stoğunu sıfırlamak istediğiniz barkodlar (virgülle)", key="sifir_elle")
            sec_barkod = [x.strip() for x in elle.split(",") if x.strip()]
        if sec_barkod:
            with st.container(border=True):
                st.write(f"Seçili ürün: **{len(sec_barkod)}**")
                gonder = st.checkbox("Bağlı pazar yerlerine de hemen gönder", value=True, key="sifir_gonder")
                onay = st.checkbox("Onaylıyorum", key="sifir_onay")
                k1, k2 = st.columns(2)
                if gen(k1.button, "🔒 Stoğu sıfırla ve kilitle", key="sifir_btn", disabled=not onay):
                    _ayr = sifir_ayrinti_al(sec_barkod)
                    sonuc = stok_sifirla(ayarlar, sec_barkod, gonder)
                    st.session_state["urun_sifir_kart"] = (_ayr, sonuc)
                    st.session_state["urun_sifir_sonuc"] = [f"{len(sec_barkod)} ürünün stoğu sıfırlandı ve kilitlendi."] + [
                        f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc]
                    st.rerun()
                if gen(k2.button, "🔓 Kilidi kaldır", key="kilit_kaldir_btn"):
                    n = stok_kilidi_kaldir(ayarlar, sec_barkod)
                    st.session_state["urun_sifir_sonuc"] = [f"{n} ürünün kilidi kaldırıldı. Stok, bir sonraki tedarikçi çekişinde geri gelir ('Stokları tedarikçiden çek')."]
                    st.rerun()
        if sec_barkod:
            with st.container(border=True):
                st.markdown("**💲 Satış fiyatını değiştir**")
                ilk = f[f["barkod"].astype(str).isin(sec_barkod)]
                mevcut_fiyat = float(_f(ilk["satis_fiyati"].iloc[0])) if len(ilk) else 0.0
                alis_en_yuksek = float(ilk["alis_fiyati"].map(_f).max()) if len(ilk) else 0.0
                yeni_fiyat = st.number_input("Yeni satış fiyatı (₺) — pazar yerlerine bu fiyat gider", min_value=0.0,
                                             value=round(mevcut_fiyat, 2), step=1.0, format="%.2f", key="fiyat_yeni")
                st.caption(f"Seçili {len(sec_barkod)} ürün · en yüksek alış fiyatı {alis_en_yuksek:.2f} ₺. "
                           "Bu fiyat marj, kargo ve komisyon hesabından sonra kesin fiyattır; tedarikçi senkronunda da korunur.")
                zarar = yeni_fiyat > 0 and yeni_fiyat < alis_en_yuksek
                zarar_onay = True
                if zarar:
                    st.warning("Yeni fiyat alış fiyatının altında; bu fiyatla satarsanız zarar edersiniz.")
                    zarar_onay = st.checkbox("Zararına satışı onaylıyorum", key="fiyat_zarar")
                fg = st.checkbox("Bağlı pazar yerlerine de hemen gönder", value=True, key="fiyat_gonder")
                p1, p2 = st.columns(2)
                if gen(p1.button, "💲 Fiyatı kaydet", key="fiyat_btn", disabled=(yeni_fiyat <= 0 or not zarar_onay)):
                    try:
                        sonuc = fiyat_sabitle(ayarlar, sec_barkod, yeni_fiyat, fg)
                        st.session_state["urun_sifir_sonuc"] = [f"{len(sec_barkod)} ürünün satış fiyatı {yeni_fiyat:.2f} ₺ yapıldı."] + [
                            f"{ad}: {ok} gönderildi" + (f", hata: {h}" if h else "") for ad, ok, h in sonuc]
                    except ValueError as e:
                        st.session_state["urun_sifir_sonuc"] = [str(e)]
                    st.rerun()
                if gen(p2.button, "↩️ Elle fiyatı kaldır", key="fiyat_kaldir_btn"):
                    n = fiyat_sabit_kaldir(ayarlar, sec_barkod)
                    st.session_state["urun_sifir_sonuc"] = [f"{n} ürünün elle fiyatı kaldırıldı. Otomatik fiyat, bir sonraki tedarikçi çekişinde ('Stokları tedarikçiden çek') geri gelir."]
                    st.rerun()
    elif gorunum.startswith("Galeri"):
        galeri_goster(f, kilit)
    else:
        st.caption("Küçük görselli kart görünümü; daha fazlası için aşağıdaki düğmeyi kullanın.")
        sayi = st.session_state.setdefault("urun_kart_sayi", 24)
        for idx, row in f.head(sayi).iterrows():
            with st.container(border=True):
                g, y = st.columns([1, 4])
                img = row.get("gorsel", "")
                if img and str(img).startswith("http"):
                    g.image(img, width=70)
                else:
                    g.write("📷")
                alis, satis = _f(row.get("alis_fiyati")), _f(row.get("satis_fiyati"))
                kil = " 🔒" if str(row.get("barkod")) in kilit else ""
                ad_k = row.get("urun_adi") or "İsimsiz Ürün"
                y.markdown(f"**{ad_k}**{kil}")
                y.caption(f"Barkod `{row.get('barkod', '-')}` · {row.get('tedarikci', '-')} · Stok **{row.get('stok', 0)}** · Alış {alis:.2f} ₺ · Satış {satis:.2f} ₺")
        if len(f) > sayi and gen(st.button, f"⬇️ Daha fazla göster ({min(sayi, len(f))}/{len(f)})", key="urun_daha_fazla"):
            st.session_state["urun_kart_sayi"] = sayi + 48
            st.rerun()
    fiyat_tutarlilik_paneli(df)
    marka_risk_tarayici(df)
    with st.expander("🔎 Stok neden 0? (teşhis)"):
        st.caption("Tedarikçi başına stok dağılımı: 'Stok 0' çoksa ya XML'de stok gerçekten yok, ya kritik eşik/kilit/kara liste sıfırlıyor.")
        dag = tedarikci_stok_dagilimi(_i(ayarlar.get("kritik_esik")))
        if not dag.empty:
            st.dataframe(dag)
        bk_t = st.text_input("Barkod yaz, nedenini göstereyim", key="teshis_barkod")
        if bk_t.strip():
            for satir in stok_teshis(ayarlar, bk_t):
                st.write("• " + satir)
            st.markdown("**Canlı deneme:** bu tek ürünü seçtiğin pazara şimdi gönderir ve pazaryerinin verdiği ham yanıtı gösterir.")
            pz_dene = st.selectbox("Pazar", [p_ for p_ in GUNCELLEYICI if pazar_bagli(ayarlar, p_)], format_func=lambda p_: PAZAR_AD.get(p_, p_), key="teshis_pazar")
            if st.button("🧪 Bu ürünü şimdi bu pazara gönder", key="teshis_gonder_dugme"):
                try:
                    df_d = urunleri_oku()
                    df_d = df_d[df_d["barkod"].astype(str) == bk_t.strip()].head(1)
                    if df_d.empty:
                        st.error("Bu barkod ürün listesinde yok.")
                    else:
                        planli = fiyat_artis_uygula(ayarlar, pz_dene, df_d)
                        st.write(f"Gönderilecek fiyat: **{_f(planli['satis_fiyati'].iloc[0]):.2f} ₺** · stok: {_i(planli['stok'].iloc[0])}"
                                 + (" (acil durdur açık: stok 0 gider)" if ayarlar.get("acil_durdur") else ""))
                        SON_YANIT.pop("trendruum", None); SON_YANIT.pop("hb_fiyat", None); SON_YANIT.pop("hb_stok", None)
                        ok_, hata_, ozet_ = pazara_gonder(ayarlar, pz_dene, df_d)
                        st.write(f"Sonuç: {ok_} gönderildi, {hata_} hata")
                        st.code(ozet_)
                        for ad_y, v_y in SON_YANIT.items():
                            st.write(f"**{ad_y}** ham yanıt (HTTP {v_y.get('kod')}):")
                            st.code(v_y.get("yanit", ""))
                            with st.expander("Gönderilen istek (örnek)"):
                                st.json(v_y.get("istek_ornek"))
                        if pz_dene == "hb":
                            time.sleep(6)  # Hepsiburada isteği sıraya alır; sonucu birkaç saniye sonra verir
                            for ad_y, tur_ in (("hb_fiyat", "fiyat"), ("hb_stok", "stok")):
                                mt_ = re.search(r'"id"\s*:\s*"([^"]+)"', (SON_YANIT.get(ad_y) or {}).get("yanit", ""))
                                if mt_:
                                    kod_s, ham_s = hb_yukleme_durumu(ayarlar, tur_, mt_.group(1))
                                    st.write(f"**Hepsiburada {tur_} yükleme SONUCU** (HTTP {kod_s}) — gerçek sonuç bu:")
                                    st.code(ham_s)
                except Exception as e:
                    st.error(f"Hata: {e}")
    if kilit:
        with st.expander(f"🔒 Elle sıfırlanmış ürünler ({len(kilit):,}) — toplu kilit kaldırma"):
            kilit_df = df[df["barkod"].astype(str).isin(kilit)].drop_duplicates("barkod")
            sistemde_yok = len(kilit) - len(kilit_df)
            st.write(f"Kilitli **{len(kilit):,}** barkodun **{len(kilit_df):,}** tanesi şu an sistemde ürün olarak var; "
                     f"**{sistemde_yok:,}** tanesi sistemde yok (silinmiş tedarikçi / eski kayıt).")
            if len(kilit_df):
                st.dataframe(kilit_df["tedarikci"].fillna("?").value_counts().rename_axis("Tedarikçi").reset_index(name="Kilitli ürün"), hide_index=True)
            kk1, kk2 = st.columns(2)
            ted_sec = kk1.multiselect("Kilidi kaldırılacak tedarikçiler (boş = hepsi)", sorted(kilit_df["tedarikci"].dropna().unique().tolist()), key="kk_ted")
            kelime = kk2.text_input("Sadece adında şu kelime geçenler (boş = hepsi)", key="kk_kelime")
            korun = st.checkbox("Marka riski taşıyanlar (marka tarayıcının bulduğu ürünler) KİLİTLİ KALSIN", value=True, key="kk_korun",
                                help="Başlığın ilk 4 kelimesinde tanınmış marka adı geçen ürünler satıştan kaldırılmış kalır.")
            yok_temizle = st.checkbox("Sistemde olmayan eski kilitleri de temizle", value=True, key="kk_yok")
            hedef = kilit_df
            if ted_sec:
                hedef = hedef[hedef["tedarikci"].isin(ted_sec)]
            if kelime.strip():
                q_ = tr_norm(kelime.strip())
                hedef = hedef[hedef["urun_adi"].astype(str).map(tr_norm).str.contains(q_, regex=False)]
            korunan = set()
            if korun and len(hedef):
                korunan = {b for v in marka_risk_tara(hedef, 4, False).values() for b, _ in v}
            kaldirilacak = [b for b in hedef["barkod"].astype(str) if b not in korunan]
            if yok_temizle and not ted_sec and not kelime.strip():
                var_ = set(kilit_df["barkod"].astype(str))
                kaldirilacak += [b for b in kilit if b not in var_]
            st.info(f"Kilidi kaldırılacak: **{len(kaldirilacak):,}** · marka riski yüzünden kilitli kalacak: **{len(korunan):,}**")
            kk_onay = st.checkbox("Onaylıyorum", key="kk_onay")
            if kaldirilacak and gen(st.button, f"🔓 {len(kaldirilacak):,} ürünün kilidini kaldır ve stokları tedarikçiden çek", key="kk_btn", disabled=not kk_onay):
                n_ = stok_kilidi_kaldir(ayarlar, kaldirilacak)
                with st.spinner("Stoklar tedarikçiden çekiliyor..."):
                    st.session_state["urun_senk_sonuc"] = tumunu_senkronla(oto=False)
                st.session_state["urun_sifir_sonuc"] = [f"{n_:,} ürünün kilidi kaldırıldı. Pazar yerlerine stok gitmesi için ilgili pazarın otomatik güncellemesi açık olmalı ya da 'Tüm Stok/Fiyatları Güncelle'ye basın."]
                st.rerun()
            st.caption("Aşağıda yalnızca ilk 200 kilitli barkod gösterilir.")
            ilk = sorted(kilit)[:200]
            st.dataframe(pd.DataFrame({"Barkod": ilk, "Kilit zamanı": [ayarlar["stok_sifir"][b] for b in ilk]}), hide_index=True)


def stok_teshis(ayar, barkod):
    """Bir ürünün stoğunun neden 0 görünebileceğini sıralar (bulgu listesi döndürür)."""
    barkod = str(barkod).strip()
    df = urunleri_oku()
    r = df[df["barkod"] == barkod]
    if r.empty:
        return ["Bu barkod sistemde yok (tedarikçi XML'inde bulunmuyor ya da hiç çekilmemiş)."]
    r = r.iloc[0]
    bulgu = [f"Sistemdeki stok: {int(r['stok'])} · tedarikçi: {r.get('tedarikci')} · satış fiyatı: {_f(r.get('satis_fiyati')):.2f} ₺"]
    if barkod in stok_sifir_kume(ayar):
        bulgu.append(f"🔒 ELLE KİLİTLİ: stoğu sıfırlanıp kilitlenmiş ({ayar['stok_sifir'].get(barkod)}). Tedarikçi ayarında 'Kilidi kaldır'a bas.")
    one = df.iloc[[r.name]] if r.name in df.index else df[df["barkod"] == barkod]
    if kara_liste_maskesi(ayar, one).any():
        bulgu.append("🚫 KARA LİSTE: adı/kategorisi/barkodu kara liste kelimesini içeriyor; pazara hep stok 0 gider (Genel & Yedek > Kara liste).")
    if ayar.get("acil_durdur"):
        bulgu.append("🛑 ACİL DURDUR AÇIK: tüm pazarlara stok 0 gönderiliyor.")
    alis_ = _f(r.get("alis_fiyati"))
    fs_ = fiyat_sistemi(ayar)
    bulgu.append(f"💲 Alış fiyatı: {alis_:.2f} ₺ · Fiyat sistemi: {'AÇIK' if fs_ else 'KAPALI (pazara tedarikçideki satış fiyatı gider)'} · "
                 f"elle sabit fiyat: {ayar.get('fiyat_sabit', {}).get(barkod, 'yok')}")
    if alis_ > 0:
        d1 = df[df["barkod"] == barkod].head(1)
        for pid_ in GUNCELLEYICI:
            if pazar_bagli(ayar, pid_):
                try:
                    hf = _f(fiyat_artis_uygula(ayar, pid_, d1)["satis_fiyati"].iloc[0])
                    bulgu.append(f"💲 {PAZAR_AD.get(pid_, pid_)}'e GİDECEK hesaplanan fiyat: {hf:.2f} ₺" + (" ⚠️ alış fiyatına yakın!" if hf <= alis_ * 1.03 else ""))
                except Exception as e:
                    bulgu.append(f"{PAZAR_AD.get(pid_, pid_)} fiyat hesabı yapılamadı: {e}")
    esik = _i(ayar.get("kritik_esik"))
    if int(r["stok"]) == 0 and esik > 0:
        bulgu.append(f"⚠️ Kritik stok eşiği {esik}: tedarikçide stoğu {esik} ve altında olan ürünler 0 sayılır. Ham stok {esik} veya altındaysa 0'ın nedeni bu.")
    elif 0 < int(r["stok"]) <= _i(ayar.get("stok_guvenlik_payi")):
        bulgu.append(f"⚠️ Güvenlik payı {_i(ayar.get('stok_guvenlik_payi'))}: pazara stoktan bu kadar eksik gider; sonuç 0.")
    if _i(ayar.get("pazar_stok_tavani")) > 0:
        bulgu.append(f"ℹ️ Pazar stok tavanı {_i(ayar.get('pazar_stok_tavani'))} adet uygulanıyor.")
    with closing(baglan()) as c:
        for pid in GUNCELLEYICI:
            x = c.execute("SELECT stok, fiyat, zaman FROM pazar_son WHERE pazar=? AND barkod=?", (pid, barkod)).fetchone()
            if x:
                bulgu.append(f"{PAZAR_AD.get(pid, pid)}'e son gönderilen: stok {x[0]}, fiyat {x[1]} ({x[2]})")
    if len(bulgu) == 1:
        bulgu.append("Panelde stoğu sıfırlayan bir ayar bulunamadı. Stok sistemde sıfır değilse pazara gönderim yapılmamış olabilir: pazarın İşlemler sayfasında 'Tam Senkronizasyon'a bas.")
    return bulgu


def tedarikci_stok_dagilimi(esik):
    df = urunleri_oku()
    if df.empty:
        return pd.DataFrame()
    g = df.groupby("tedarikci")["stok"]
    return pd.DataFrame({"Ürün": g.size(), "Stok 0": g.apply(lambda x: int((x <= 0).sum())),
                         f"Stok 1-{max(esik, 1)}": g.apply(lambda x: int(((x > 0) & (x <= max(esik, 1))).sum())),
                         f"Stok >{max(esik, 1)}": g.apply(lambda x: int((x > max(esik, 1)).sum()))})


_OZET_ONB = _P("_OZET_ONB", lambda: {"imza": None, "esik": None, "tablo": None})


def pazar_ozet_tablosu(df):
    """Her pazar için panel kayıtlarına göre: gönderilen / tükenen / stokta / az kalan / gönderilmeyi bekleyen."""
    st.markdown("### 📦 Pazar Yeri Ürün Özeti")
    if not st.checkbox("Pazar özetini göster (gönderim kayıtlarını okur; yavaş sunucuda sayfayı geciktirir)", key="ana_ozet_goster"):
        return
    st.caption("Bu rakamlar panelin KENDİ kayıtlarıdır (başarıyla iletilen ürünler); pazar yerinin canlı sayısı değildir. "
               "Onay/ret bekleyenler pazar yerinde farklı görünebilir.")
    esik = _i(ayarlar.get("kritik_esik")) or 3
    imza = (_urun_tablo_imzasi(), int(time.time() // 90))  # gönderim kayıtları sürekli değişir; en fazla 90 sn'de bir yeniden hesapla
    if imza is not None and _OZET_ONB["imza"] == imza and _OZET_ONB["esik"] == esik and _OZET_ONB["tablo"] is not None:
        tablo = _OZET_ONB["tablo"]
    else:
        try:
            with closing(baglan()) as c:
                tum = pd.read_sql("SELECT pazar, barkod FROM pazar_durum WHERE durum = 'ok'", c)
        except Exception:
            tum = pd.DataFrame(columns=["pazar", "barkod"])
        stok_s = pd.Series(dtype=float)
        stoklu_toplam = 0
        if df is not None and not df.empty:
            stok_s = df.assign(_b=df["barkod"].astype(str)).drop_duplicates("_b").set_index("_b")["stok"].astype(float)
            stoklu_toplam = int((df["stok"] > 0).sum())
        satirlar = []
        for pid_, p_ in PAZAR.items():
            g = pd.Index(tum.loc[tum["pazar"] == pid_, "barkod"].astype(str).unique())
            if len(g) == 0:
                continue
            st_ = stok_s.reindex(g)  # sistemde olmayanlar NaN
            yok = int(st_.isna().sum())
            tukenen = int((st_ <= 0).sum())
            az = int(((st_ > 0) & (st_ <= esik)).sum())
            satirlar.append({"Pazar yeri": f'{p_["ikon"]} {p_["ad"]}', "Gönderilen": len(g), "Stokta": len(g) - tukenen - yok,
                             "Tükenen (stok 0)": tukenen, f"Az kalan (≤{esik})": az, "Sistemde yok": yok,
                             "Gönderilmeyi bekleyen": max(0, stoklu_toplam - (len(g) - tukenen - yok))})
        tablo = pd.DataFrame(satirlar)
        _OZET_ONB["imza"], _OZET_ONB["esik"], _OZET_ONB["tablo"] = imza, esik, tablo
    if len(tablo):
        st.dataframe(tablo, use_container_width=True, hide_index=True)
    else:
        st.info("Henüz hiçbir pazar yerine gönderim kaydı yok.")


def anasayfa():
    st.title("🦅 ŞahEntegre - Mağaza ve Pazar Yeri Özeti")
    df = urunleri_oku()
    esik = _i(ayarlar.get("kritik_esik")) or 3
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Toplam Ürün", f"{len(df):,}")
    c2.metric("Stokta Olanlar", f"{int((df['stok'] > 0).sum()):,}" if not df.empty else "0")
    c3.metric(f"Kritik Stok (≤{esik})", f"{int(df['stok'].between(1, esik).sum()):,}" if not df.empty else "0")
    c4.metric("Tedarikçi", len(ayarlar["tedarikciler"]))
    ana_siparis_kutulari()
    toplu_stok_fiyat_paneli("ana")
    st.markdown("### 🛒 Pazar Yeri Bağlantı Durumları")
    liste = list(PAZAR.items())
    for i in range(0, len(liste), 2):
        cols = st.columns(2)
        for j in range(2):
            if i + j >= len(liste):
                continue
            pid_, p_ = liste[i + j]
            with cols[j]:
                bagli = pazar_bagli(ayarlar, pid_)
                renk = "#d1fae5" if bagli else "#fee2e2"
                durum = "🟢 Anahtarlar tanımlı" if bagli else "🔴 API Bilgileri Eksik"
                st.markdown(
                    f'<div style="background:{renk}; border-radius:14px; padding:14px; border-left:6px solid {p_["renk"]}; margin-bottom:10px;">'
                    f'<h4 style="margin:0; color:#1e293b; font-size:16px;">{p_["ikon"]} {p_["ad"]}</h4>'
                    f'<p style="margin:6px 0 0 0; font-weight:600; color:#475569; font-size:13px;">{durum}</p></div>',
                    unsafe_allow_html=True,
                )
                if gen(st.button, "Yönet / İşlemler", key=f"kutu_git_{pid_}"):
                    git_pazar(pid_, "islemler")
                    st.rerun()
    pazar_ozet_tablosu(df)
    st.caption("Not: 'Anahtarlar tanımlı' yalnızca bilgilerin girildiğini gösterir; gerçek doğrulama için Genel Ayarlar'daki Bağlantı Testi'ni kullanın.")
    sip_yenile_bekle()


def _sure_yaz(_sure):
    """Ölçülen süreleri kaydeder; veritabanı boyutu/satır sayıları en fazla 10 dakikada bir sorgulanır (ağır sorgu olmasın)."""
    try:
        st.session_state["_sure_son"] = list(_sure.liste)
        if time.time() - st.session_state.get("_db_zaman", 0) > 600:
            st.session_state["_db_zaman"] = time.time()
            _mb = lambda p: (os.path.getsize(p) / 1048576) if os.path.exists(p) else 0.0
            with closing(baglan()) as _c:
                _n = {t: _c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("urunler", "senkron_log", "senkron_ozet", "durum_kv")}
            st.session_state["_db_son"] = f"💾 DB {_mb(DB_DOSYA):.0f} MB, WAL {_mb(str(DB_DOSYA) + '-wal'):.0f} MB · kayıt: " + ", ".join(f"{k} {v:,}" for k, v in _n.items())
    except Exception:
        pass


def _fren_paneli():
    try:
        if arka_fren_acik():
            kalan = int((3600 - (time.time() - ARKA_FREN["dur_zaman"])) / 60)
            st.sidebar.error(f"⛔ Arka plan işleri DURDURULDU (yaklaşık {kalan} dk). Bu sürede pazarlara stok/fiyat GİTMEZ.")
            if gen(st.sidebar.button, "▶️ Arka plan işlerini yeniden başlat", key="fren_kapat"):
                ARKA_FREN["dur_zaman"] = 0.0
                st.rerun()
        elif list(_ARKA.values()):
            if gen(st.sidebar.button, "⛔ Arka plan işlerini 60 dk durdur", key="fren_ac",
                   help="Uzun süren senkron/gönderim sayfaları donduruyorsa bastırın. Bu sürede pazarlara stok/fiyat gitmez; sonra yeniden başlatın."):
                ARKA_FREN["dur_zaman"] = time.time()
                st.rerun()
    except Exception:
        pass


def _sure_goster():
    try:
        st.sidebar.checkbox("🔬 Hız teşhisi (yalnızca yavaşlık aranırken açın)", key="_prof_on")
        if st.session_state.get("_prof_on") and st.session_state.get("_prof_son"):
            with st.sidebar.expander("En yavaş fonksiyonlar (önceki yükleme)", expanded=True):
                st.code("\n".join(st.session_state["_prof_son"]), language=None)
    except Exception:
        pass
    try:
        _onc = st.session_state.get("_sure_son")
        if _onc:
            st.sidebar.caption("⏱ Önceki yükleme: " + f"{sum(x[1] for x in _onc):.1f} sn — " + ", ".join(f"{a} {b:.1f}" for a, b in _onc if b >= 0.3))
        if st.session_state.get("_db_son"):
            st.sidebar.caption(st.session_state["_db_son"])
    except Exception:
        pass


class _Sure:
    """Her rerun'da aşamaların süresini ölçer; sonuç kenar çubuğunda görünür (yavaşlığın nerede olduğunu gösterir)."""
    def __init__(self):
        self.t0 = time.time(); self.son = self.t0; self.liste = []
    def isaret(self, ad):
        n = time.time()
        self.liste.append((ad, n - self.son)); self.son = n


def _main_ic():
    global ayarlar
    _sure = _Sure()
    db_olustur()
    if _yerel_ayar_bos() and bulut_yedek_ayari():
        _ok, _msj = bulut_yedek_geri_yukle()
        st.session_state["bulut_geri_msj"] = (_ok, _msj)
    arka_plan_baslat()
    ayarlar = ayar_oku()  # her çalışmada taze: arka plan ve diğer oturumlarla tutarlı
    _sure.isaret("başlangıç+ayar")
    if st.session_state.get("bulut_geri_msj"):
        _ok, _msj = st.session_state["bulut_geri_msj"]
        (st.success if _ok else st.warning)(("♻️ " if _ok else "⚠️ ") + _msj)

    sifre = sifre_al()
    if "giris_ok" not in st.session_state:
        st.session_state.giris_ok = False
    if not sifre:
        st.session_state.giris_ok = True
    elif not st.session_state.giris_ok and jeton_gecerli(st.query_params.get("t", ""), sifre):
        st.session_state.giris_ok = True
    if not st.session_state.giris_ok:
        giris_ekrani(sifre)

    st.markdown(tema_css(), unsafe_allow_html=True)
    st.session_state.setdefault("sayfa", "Anasayfa")
    st.session_state.setdefault("acik_pazar", None)

    kapali_oto = [adx for adx, anah, pidx in OTO_ANAHTAR if pazar_bagli(ayarlar, pidx) and not ayarlar.get(anah)]
    if kapali_oto:
        st.warning("⚠️ Otomatik stok/fiyat güncelleme KAPALI: " + ", ".join(kapali_oto)
                   + ". Tedarikçiden stok gelse bile bu pazarlara kendiliğinden gitmez. Açmak için o pazarın 'Genel Ayarları' sayfasındaki 'her senkronizasyondan sonra otomatik güncelle' düğmesini açın.")
    st.sidebar.title("🦅 ŞahEntegre")
    st.sidebar.caption("Sürüm: 2026-12-06 · sipariş-v96")
    for _m in list(_ARKA.values()):
        st.sidebar.warning("⏳ Arka planda çalışıyor: " + str(_m) + ". Bitene kadar sayfalar yavaş açılır.")
    _fren_paneli()
    if sifre:
        gen(st.sidebar.button, "🚪 Çıkış Yap", key="btn_cikis_yap", type="secondary", on_click=cikis_yap)
    else:
        st.sidebar.warning("⚠️ APP_PASSWORD tanımlı değil: panel şifresiz açık! API anahtarları risk altında.")
    st.sidebar.markdown("---")
    for kid, etk, _ in ANA_MENU:
        gen(st.sidebar.button, etk, key=f"nav_{kid}", type="primary" if st.session_state["sayfa"] == kid else "secondary", on_click=git, args=(kid,))
    for pid, p in PAZAR.items():
        acik = st.session_state["acik_pazar"] == pid
        ok_ikon = "▾" if acik else "▸"
        gen(st.sidebar.button, f"{p['ikon']} {p['ad']}  {ok_ikon}", key=f"navp_{pid}", on_click=ac_kapa, args=(pid,))
        if acik:
            for alt, etk, ik in ALT:
                sid = f"{pid}:{alt}"
                gen(st.sidebar.button, f"{ik} {p['ad']} {etk}", key=f"sub_{pid}_{alt}",
                    type="primary" if st.session_state["sayfa"] == sid else "secondary", on_click=git, args=(sid,))
    gen(st.sidebar.button, "⚙️ Ayarlar", key="nav_Ayarlar", type="primary" if st.session_state["sayfa"] == "Ayarlar" else "secondary", on_click=git, args=("Ayarlar",))

    _sure_goster()
    _sure.isaret("kenar çubuğu")
    acil_kontrol_kenar()
    _sure.isaret("geçmiş paneli")
    guvenlik_paneli()
    _sure.isaret("güvenlik paneli")
    sayfa = st.session_state["sayfa"]
    try:
        if sayfa == "Anasayfa":
            anasayfa()
        elif sayfa == "Bildirim":
            st.title("🔔 Bildirimler")
            gunluk_sayfasi()
        elif sayfa == "Urunler":
            urunler_sayfasi()
        elif sayfa == "Kritik":
            st.title("🔄 Oto Kritik Stok")
            st.caption("Bu eşik, her tedarikçi senkronizasyonunda uygulanır: stok eşiğe eşit ya da eşiğin altındaysa 0 gönderilir (ör. eşik 3 ise 3 adet de 0 gider).")
            esik = st.number_input("Kritik stok eşiği:", 0, 50, _i(ayarlar.get("kritik_esik")))
            if int(esik) != _i(ayarlar.get("kritik_esik")):
                ayarlar["kritik_esik"] = int(esik)
                ayar_yaz(ayarlar)
                st.rerun()
        elif sayfa == "Ayarlar":
            st.title("⚙️ Ayarlar")
            t1, t2, t3 = st.tabs(["Tedarikçiler & XML", "Genel & Yedek", "Senkron Günlüğü"])
            with t1:
                tedarikci_sayfasi()
            with t2:
                genel_ayarlar(sifre)
            with t3:
                gunluk_sayfasi()
        elif ":" in sayfa:
            pid_, alt_ = sayfa.split(":", 1)
            if pid_ in PAZAR:
                {"siparis": pazar_siparis, "islemler": pazar_islemler, "ayar": pazar_ayar}.get(alt_, pazar_islemler)(pid_)
    finally:
        _sure.isaret("sayfa: " + str(sayfa))
        _sure_yaz(_sure)
        if sayfa in ("Urunler", "Anasayfa"):
            _bellek_birak()


def _bekci_baslat():
    """Bir sayfa çalışması 8 saniyeyi aşarsa, takıldığı yeri günlüğe (Manage app > Logs) yazar. Arayüz donsa bile görülebilir."""
    hedef = threading.get_ident()
    bitti = threading.Event()

    def _izle():
        sayac = 0
        while not bitti.wait(8):
            sayac += 1
            try:
                f = sys._current_frames().get(hedef)
                izler = []
                while f is not None and len(izler) < 8:
                    if f.f_code.co_filename.endswith("app.py"):
                        izler.append(f"{f.f_code.co_name}:{f.f_lineno}")
                    f = f.f_back
                print(f"[YAVAS {sayac * 8} sn] " + " <- ".join(izler), flush=True)
            except Exception:
                pass

    threading.Thread(target=_izle, daemon=True).start()
    return bitti


def main():
    _b = _bekci_baslat()
    try:
        return _main_ic2()
    finally:
        _b.set()


def _main_ic2():
    """Hız teşhisi açıksa bu çalışmanın zamanını nerede harcadığını örnekleyerek ölçer (cProfile Streamlit Cloud'da çakışabildiği için
    ayrı bir iş parçacığı ana iş parçacığının çağrı yığınını 20 ms'de bir okur)."""
    if not st.session_state.get("_prof_on"):
        return _main_ic()
    hedef = threading.get_ident()
    durdur = threading.Event()
    sayac = {}
    toplam = [0]

    def _ornekle():
        while not durdur.is_set():
            try:
                f = sys._current_frames().get(hedef)
                gorulen = set()
                ic = None
                while f is not None:
                    if f.f_code.co_filename.endswith("app.py"):
                        ad = f.f_code.co_name
                        if ic is None:
                            ic = f"{ad}:{f.f_lineno}"
                        if ad not in gorulen and ad not in ("main", "_main_ic", "<module>"):
                            gorulen.add(ad)
                            sayac[ad] = sayac.get(ad, 0) + 1
                    f = f.f_back
                toplam[0] += 1
                if ic:
                    sayac["@" + ic] = sayac.get("@" + ic, 0) + 1
            except Exception:
                pass
            durdur.wait(0.02)

    t = threading.Thread(target=_ornekle, daemon=True)
    t.start()
    try:
        return _main_ic()
    finally:
        durdur.set()
        try:
            t.join(1)
            sira = sorted(sayac.items(), key=lambda x: -x[1])
            kap = [f"≈{v * 0.02:.1f} sn  {k}" for k, v in sira if not k.startswith("@")][:10]
            ic_ = [f"≈{v * 0.02:.1f} sn  {k[1:]}" for k, v in sira if k.startswith("@")][:6]
            st.session_state["_prof_son"] = ["Fonksiyon (içindeki her şey dahil):"] + kap + ["", "Tam o sırada çalışan satırlar:"] + ic_
        except Exception:
            pass


if __name__ == "__main__":
    main()
