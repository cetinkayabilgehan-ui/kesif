# -*- coding: utf-8 -*-
"""Keşif - yardımcı fonksiyonlar (arama dizini, Türkçe normalleştirme, alan tahmini).

İki veri düzeni desteklenir:
  1. Malik adı parsel katmanının kendi alanlarında (ya da QGIS birleştirmesiyle eklenmiş).
  2. Malikler ayrı bir tabloda (bir parselde çok malik / hisse) ve ortak bir anahtar
     alanla parsele bağlı. Projede tanımlı bir QGIS ilişkisi (relation) varsa otomatik bulunur.

Hız için katman bir kez okunup bellekte bir arama dizini (SearchIndex) kurulur; her arama
bu dizin üzerinde yapılır. Parsel katmanının TÜM öznitelikleri aranır.
"""

import json
import re

from qgis.PyQt.QtCore import QDate, QDateTime, QTime
from qgis.core import Qgis, QgsFeatureRequest, QgsProject

PROP_KEY = "kesif/config"
OLD_PROP_KEY = "parsel_kesif/config"  # 1.5 ve öncesi; okunur, yazılmaz

# Parsel katmanında eşleştirilecek roller ve ekranda görünen adları
ROLES = [
    ("ilce", "İlçe"),
    ("mahalle", "Mahalle"),
    ("ada", "Ada"),
    ("parsel", "Parsel"),
    ("adaparsel", "Ada/Parsel (tek sütun)"),
    ("beyan", "Beyan"),
]
MAX_OWNERS_SHOWN = 4
PARCEL_COLS = [("kisi", "Ad Soyad / Malik"), ("ilce", "İlçe"), ("mahalle", "Mahalle"),
               ("ada", "Ada"), ("parsel", "Parsel"), ("beyan", "Beyan")]

_TR = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
    "â": "a", "î": "i", "û": "u",
})


def fold(value):
    """Türkçe büyük/küçük harf ve aksan duyarsız karşılaştırma için metni sadeleştirir.
    'ŞÜKRÜ IŞIK' -> 'sukru isik'"""
    if value is None:
        return ""
    s = str(value).replace("İ", "i").replace("I", "ı").lower().translate(_TR)
    return re.sub(r"\s+", " ", s).strip()


def is_null(v):
    if v is None:
        return True
    try:
        return bool(v.isNull())  # QVariant NULL (QGIS 3)
    except AttributeError:
        return False


def val_str(v):
    if is_null(v):
        return ""
    if isinstance(v, QDateTime):
        s = v.toString("dd.MM.yyyy HH:mm")
        return s[:-6] if s.endswith(" 00:00") else s
    if isinstance(v, QDate):
        return v.toString("dd.MM.yyyy")
    if isinstance(v, QTime):
        return v.toString("HH:mm")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v).strip()
    return "" if s in ("NULL", "None") else s


def norm_num(s):
    """'0045' -> '45', '45.0' -> '45'; sayı değilse sadeleştirilmiş metin."""
    s = fold(s)
    m = re.fullmatch(r"0*(\d+)(?:\.0+)?", s)
    if m:
        return m.group(1) or "0"
    return s


def norm_key(v):
    return norm_num(val_str(v))


_AP_VALUE = re.compile(r"0*(\d+)\s*/\s*0*(\d+)")


def split_ap(text):
    """'103/117' -> ('103', '117'); uymuyorsa None."""
    m = _AP_VALUE.fullmatch(text.strip()) if text else None
    if not m:
        return None
    return (m.group(1) or "0", m.group(2) or "0")


# ---------------------------------------------------------------- alan tahmini
_GUESS = {
    "ilce": ["ilce", "ilceadi", "ilce_adi", "ilceler", "district"],
    "mahalle": ["mahalle", "mahalleadi", "mahalle_adi", "mah", "mahadi", "koy", "koyadi",
                "mahallekoy", "mahalle_koy", "koymahalle"],
    "ada": ["ada", "adano", "ada_no", "adanum"],
    "parsel": ["parsel", "parselno", "parsel_no", "parselnum", "parsl"],
    "adaparsel": ["adaparsel", "ada_parsel", "adaparselno", "ada_parsel_no", "adapar"],
    "beyan": ["beyan", "beyanlar", "beyanbilgisi", "beyan_bilgisi", "serh", "serhler",
              "serhbeyan", "serh_beyan", "aciklama"],
}
_PERSON_EXACT = {"ad", "adi", "soyad", "soyadi", "isim", "malik", "malikler", "sahip",
                 "maliki", "adsoyad", "ad_soyad", "adi_soyadi", "adisoyadi", "malik_adi",
                 "malikadi", "malik_ad", "hissedar", "unvan", "malik_unvan"}
_PERSON_PART = ("malik", "soyad", "adsoyad", "sahib", "hissedar", "isim")
_PERSON_NOT = ("baba", "anne", "hisse", "oran", "pay", "tckimlik", "kimlik", "vergi",
               "tarih", "_id", "turu", "tip")
_HISSE = ("hisseoran", "hisse_oran", "hisseorani", "hisse_orani", "hisse", "hissepay",
          "hisse_pay", "pay")
_LINK_PART = ("zemin", "tapu", "parselno", "parsel", "anahtar", "kod", "key", "id")
_ID_FIELDS = {"fid", "ogc_fid", "ogr_fid", "objectid", "gid", "oid"}
_NO_AP = ("hisse", "oran", "pay", "tarih")
_OWNER_EXTRA = ("tc", "kimlik", "vergi")
# Ürün beyanı katmanında gösterilecek alanlar (öncelik sırasıyla)
_BEYAN_SHOW = ("bitki", "urun", "ekil", "tarih")
BEYAN_KEYS = ("beyan_layer", "beyan_key", "beyan_pkey", "beyan_fields")
_EMPTY_BEYAN = {"beyan_layer": "", "beyan_key": "", "beyan_pkey": "", "beyan_fields": []}


def _key(name):
    return re.sub(r"[^a-z0-9_]", "", fold(name))


def _bare(name):
    """ZEMIN_ID ile ZeminId'yi aynı saymak için: 'zeminid'"""
    return _key(name).replace("_", "")


def _link_fields(parcel_layer, other_layer):
    """İki katman arasındaki en anlamlı ortak anahtar alan çifti: (diğer, parsel) ya da None."""
    pmap = {_bare(n): n for n in parcel_layer.fields().names()
            if _key(n) not in _ID_FIELDS and _bare(n) != "id"}
    common = [n for n in other_layer.fields().names() if _bare(n) in pmap]
    for part in _LINK_PART:
        n = next((n for n in common if part in _bare(n)), None)
        if n:
            return n, pmap[_bare(n)]
    return None


def guess_beyan(layer):
    """Ürün beyanı katmanını bulur: adında 'beyan' geçen (en yeni yıl önce) ya da bitki/ürün alanı olan."""
    prj = QgsProject.instance()
    cands = []
    for other in prj.mapLayers().values():
        if other.id() == layer.id() or not hasattr(other, "fields"):
            continue
        keys = [_bare(n) for n in other.fields().names()]
        named = "beyan" in fold(other.name())
        crop = any("bitki" in k or "urun" in k for k in keys)
        if named or crop:
            cands.append((named, crop, fold(other.name()), other))
    cands.sort(key=lambda c: (c[0], c[1], c[2]), reverse=True)
    for _, _, _, other in cands:
        link = _link_fields(layer, other)
        if not link:
            continue
        fields = []
        for part in _BEYAN_SHOW:
            for n in other.fields().names():
                b = _bare(n)
                if part in b and not b.endswith("id") and n not in fields:
                    fields.append(n)
        if fields:
            return {"beyan_layer": other.id(), "beyan_key": link[0], "beyan_pkey": link[1],
                    "beyan_fields": fields}
    return dict(_EMPTY_BEYAN)


def beyan_layer(cfg):
    lid = cfg.get("beyan_layer")
    return QgsProject.instance().mapLayer(lid) if lid else None


def beyan_mode(cfg, parcel_fields, beyan_fields):
    return bool(beyan_fields is not None
                and cfg.get("beyan_key") in beyan_fields.names()
                and cfg.get("beyan_pkey") in parcel_fields.names()
                and any(n in beyan_fields.names() for n in cfg.get("beyan_fields", [])))


def _fmt_thousands(x):
    s = f"{x:,.0f}" if abs(x - round(x)) < 0.005 else f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def beyan_text(values):
    """[(alan adı, ham değer)] -> 'NARENCİYE · 10.500 m² · 16/3/2026'"""
    parts = []
    for name, v in values:
        s = val_str(v)
        if not s:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool) and "alan" in _bare(name):
            s = _fmt_thousands(float(v)) + " m²"
        elif s.endswith(" 00:00:00"):
            s = s[:-9]
        parts.append(s)
    return " · ".join(parts)


def guess_person_fields(layer):
    out = []
    for n in layer.fields().names():
        k = _key(n)
        if any(x in k for x in _PERSON_NOT):
            continue  # baba/anne adı, hisse, TC vb. isim araması için uygun değil
        if k in _PERSON_EXACT or any(p in k for p in _PERSON_PART):
            out.append(n)
    return out


def _guess_hisse(layer):
    keys = {_key(n): n for n in layer.fields().names()}
    return next((keys[c] for c in _HISSE if c in keys), "")


def guess_owner(layer):
    """Ayrı malik tablosunu bulmaya çalışır: önce proje ilişkileri, sonra ortak anahtar alan."""
    empty = {"owner_layer": "", "owner_key": "", "parcel_key": "", "owner_search": [], "owner_hisse": ""}
    prj = QgsProject.instance()
    try:
        rels = prj.relationManager().referencedRelations(layer)
    except Exception:  # noqa
        rels = []
    for rel in rels:
        child = rel.referencingLayer()
        pairs = rel.fieldPairs()
        if child is None or child.id() == layer.id() or not pairs:
            continue
        persons = guess_person_fields(child)
        if not persons:
            continue
        ck, pk = next(iter(pairs.items()))
        return {"owner_layer": child.id(), "owner_key": ck, "parcel_key": pk,
                "owner_search": persons, "owner_hisse": _guess_hisse(child)}
    # İlişki yoksa: kişi alanı olan, parsel katmanıyla aynı adlı anahtar alanı paylaşan tablo
    # fid / id gibi her tabloda farklı anlama gelen sıra numaraları bağlantı olamaz;
    # zemin / tapu / parsel numarası gibi anlamlı anahtarlar öncelikli.
    pnames = {_key(n): n for n in layer.fields().names()
              if _key(n) not in _ID_FIELDS and _key(n) != "id"}
    for other in prj.mapLayers().values():
        if other.id() == layer.id() or not hasattr(other, "fields"):
            continue
        if hasattr(other, "isSpatial") and other.isSpatial():
            continue  # malik tablosu geometrisiz olur
        persons = guess_person_fields(other)
        if not persons:
            continue
        common = [n for n in other.fields().names() if _key(n) in pnames]
        for part in _LINK_PART:
            n = next((n for n in common if part in _key(n)), None)
            if n:
                return {"owner_layer": other.id(), "owner_key": n, "parcel_key": pnames[_key(n)],
                        "owner_search": persons, "owner_hisse": _guess_hisse(other)}
    return empty


def guess_config(layer):
    names = [f.name() for f in layer.fields()]
    keys = {n: _key(n) for n in names}
    cfg = {}
    for role, cands in _GUESS.items():
        hit = next((n for n in names if keys[n] in cands), None)
        if hit is None and role == "ada":
            hit = next((n for n in names if keys[n].startswith("ada") and "parsel" not in keys[n]), None)
        elif hit is None and role == "parsel":
            hit = next((n for n in names if keys[n].startswith("parsel")), None)
        elif hit is None and role == "adaparsel":
            hit = next((n for n in names if "ada" in keys[n] and "parsel" in keys[n]), None)
        elif hit is None:
            hit = next((n for n in names if keys[n].startswith(cands[0])), None)
        cfg[role] = hit or ""
    cfg["search"] = guess_person_fields(layer)
    if is_parcel(cfg):
        cfg.update(guess_owner(layer))
        cfg.update(guess_beyan(layer))
    else:  # parsel katmanı değil: katmanın kendi sütunlarıyla genel arama
        cfg.update({"owner_layer": "", "owner_key": "", "parcel_key": "",
                    "owner_search": [], "owner_hisse": ""})
        cfg.update(_EMPTY_BEYAN)
    return cfg


def is_parcel(cfg):
    """Ada/parsel alanı eşleşmişse katman parsel katmanıdır (özet sütunlar + malik/beyan).
    Değilse genel moddadır: sonuç tablosu katmanın kendi sütunlarını gösterir."""
    return bool(cfg.get("ada") or cfg.get("parsel") or cfg.get("adaparsel"))


def display_columns(layer, cfg):
    """Sonuç tablosu sütunları: [(anahtar, başlık)]"""
    if is_parcel(cfg):
        return list(PARCEL_COLS)
    out = []
    for i, f in enumerate(layer.fields()):
        if _key(f.name()) in _ID_FIELDS:
            continue
        out.append((f.name(), layer.attributeDisplayName(i)))
    return out


def owner_layer(cfg):
    lid = cfg.get("owner_layer")
    return QgsProject.instance().mapLayer(lid) if lid else None


def owner_mode(cfg, parcel_fields, owner_fields):
    return bool(owner_fields is not None
                and cfg.get("owner_key") in owner_fields.names()
                and cfg.get("parcel_key") in parcel_fields.names()
                and any(n in owner_fields.names() for n in cfg.get("owner_search", [])))


def load_config(layer):
    raw = layer.customProperty(PROP_KEY, "") or layer.customProperty(OLD_PROP_KEY, "")
    if raw:
        try:
            cfg = json.loads(raw)
        except (ValueError, TypeError):
            cfg = None
        if isinstance(cfg, dict):
            names = set(layer.fields().names())
            for r, _ in ROLES:
                if cfg.get(r) not in names:
                    cfg[r] = ""
            cfg["search"] = [n for n in cfg.get("search", []) if n in names]
            ol = owner_layer(cfg)
            if ol is None:
                cfg.update({"owner_layer": "", "owner_key": "", "parcel_key": "",
                            "owner_search": [], "owner_hisse": ""})
            else:
                onames = set(ol.fields().names())
                cfg["owner_search"] = [n for n in cfg.get("owner_search", []) if n in onames]
                for k in ("owner_key", "owner_hisse"):
                    if cfg.get(k) not in onames:
                        cfg[k] = ""
                if cfg.get("parcel_key") not in names:
                    cfg["parcel_key"] = ""
            if "beyan_layer" not in cfg:  # eski sürümde kaydedilmiş ayar
                cfg.update(guess_beyan(layer))
            bl = beyan_layer(cfg)
            if bl is None:
                cfg.update(_EMPTY_BEYAN)
            else:
                bnames = set(bl.fields().names())
                cfg["beyan_fields"] = [n for n in cfg.get("beyan_fields", []) if n in bnames]
                if cfg.get("beyan_key") not in bnames:
                    cfg["beyan_key"] = ""
                if cfg.get("beyan_pkey") not in names:
                    cfg["beyan_pkey"] = ""
            return cfg
    return guess_config(layer)


def save_config(layer, cfg):
    layer.setCustomProperty(PROP_KEY, json.dumps(cfg, ensure_ascii=False))
    layer.removeCustomProperty(OLD_PROP_KEY)


def has_saved_config(layer):
    return bool(layer.customProperty(PROP_KEY, "") or layer.customProperty(OLD_PROP_KEY, ""))


# ---------------------------------------------------------------- sorgu çözümleme
_AP_RE = re.compile(r"(\d+)\s*[/\-\\]\s*(\d+)")


def parse_query(text):
    """'ahmet yılmaz akçay 123/45' -> (['ahmet','yilmaz','akcay'], ('123','45'))"""
    q = fold(text)
    ap = None
    m = _AP_RE.search(q)
    if m:
        ap = (norm_num(m.group(1)), norm_num(m.group(2)))
        q = (q[:m.start()] + " " + q[m.end():]).strip()
    tokens = [t for t in re.split(r"[\s,;]+", q) if t]
    return tokens, ap


def _num_matcher(tok):
    """Rakam kelimesi: kısa sayılar tam sayı olarak (110 ≠ 1100, 12,5 içindeki 12 değil),
    6+ haneli sayılar (TC, zemin no) parça olarak da eşleşir."""
    n = norm_num(tok)
    if len(n) >= 6:
        return lambda hay: n in hay
    rx = re.compile(r"(?<!\d)(?<!\d[.,])0*" + re.escape(n) + r"(?!\d)(?![.,]\d)")
    return lambda hay: rx.search(hay) is not None


def _no_geom_flag():
    try:
        return Qgis.FeatureRequestFlag.NoGeometry
    except AttributeError:
        return QgsFeatureRequest.NoGeometry


def _request(fields, names=None):
    req = QgsFeatureRequest()
    req.setFlags(_no_geom_flag())
    if names is not None:
        req.setSubsetOfAttributes(sorted({fields.indexOf(n) for n in names if n}))
    return req


def _join_owners(lst):
    if len(lst) <= MAX_OWNERS_SHOWN:
        return ", ".join(lst)
    return ", ".join(lst[:MAX_OWNERS_SHOWN]) + f" … (+{len(lst) - MAX_OWNERS_SHOWN})"


# ---------------------------------------------------------------- arama dizini
class SearchIndex:
    """Parsel katmanının (ve varsa malik tablosunun) bellekteki aranabilir kopyası.

    Kurma işlemi arka planda (QgsTask) yapılabilir: yalnızca feature source kullanır."""

    def __init__(self):
        self.parcels = []   # (fid, hay, ap_pairs, key, mah_fold, (kisi, ilce, mah, ada, parsel, beyan))
        self.owners = {}    # key -> [(görünen ad, katlanmış ad+TC)]
        self.beyans = {}    # beyan anahtarı -> ['NARENCİYE · 10.500 m² · 16/3/2026', ...]
        self.omode = False
        self.bmode = False
        self.generic = False
        self.colkeys = []

    # -------------------------------------------------- kurma
    def build(self, source, fields, cfg, owner_source=None, owner_fields=None,
              is_cancelled=None, progress=None, total=0, owner_total=0,
              beyan_source=None, beyan_fields=None):
        names = fields.names()
        g = {r: (cfg.get(r) if cfg.get(r) in names else "") for r, _ in ROLES}
        person = [n for n in cfg.get("search", []) if n in names]
        self.generic = not is_parcel(cfg)
        self.omode = (not self.generic and owner_source is not None
                      and owner_mode(cfg, fields, owner_fields))
        pkey = cfg.get("parcel_key") if self.omode else ""
        self.bmode = (not self.generic and beyan_source is not None
                      and beyan_mode(cfg, fields, beyan_fields))
        bpkey = cfg.get("beyan_pkey") if self.bmode else ""

        # Ürün beyanları (küçük tablo, önce okunur ki parsel aramasına katılsın)
        beyans = {}
        if self.bmode:
            bnames = beyan_fields.names()
            show = [n for n in cfg.get("beyan_fields", []) if n in bnames]
            bkey = cfg["beyan_key"]
            bix = {n: bnames.index(n) for n in show + [bkey]}
            for c, f in enumerate(beyan_source.getFeatures(_request(beyan_fields, show + [bkey]))):
                if c % 2000 == 0 and is_cancelled and is_cancelled():
                    return False
                a = f.attributes()
                k = norm_key(a[bix[bkey]])
                txt = beyan_text([(n, a[bix[n]]) for n in show])
                if k and txt:
                    lst = beyans.setdefault(k, [])
                    if txt not in lst:
                        lst.append(txt)
        self.beyans = beyans

        idx_all = [i for i, n in enumerate(names) if _key(n) not in _ID_FIELDS]
        idx_ap = [i for i in idx_all if not any(x in _key(names[i]) for x in _NO_AP)]
        ix = {n: names.index(n) for n in set(g.values()) | set(person) | {pkey, bpkey} if n}
        share = 50 if self.omode else 100
        self.colkeys = [names[i] for i in idx_all]  # genel modda sonuç sütunları

        parcels = []
        for c, f in enumerate(source.getFeatures(_request(fields))):
            if c % 1000 == 0:
                if is_cancelled and is_cancelled():
                    return False
                if progress and total:
                    progress(min(share, share * c / total))
            a = f.attributes()
            vals = [val_str(v) for v in a]
            hay = fold(" ".join(vals[i] for i in idx_all if vals[i]))
            if self.generic:
                aps = tuple(p for p in (split_ap(vals[i]) for i in idx_ap) if p)
                parcels.append((f.id(), hay, aps, "", "", tuple(vals[i] for i in idx_all)))
                continue

            def gv(role):
                return vals[ix[g[role]]] if g[role] else ""

            ada, parsel = gv("ada"), gv("parsel")
            aps = []
            if ada and parsel:
                aps.append((norm_num(ada), norm_num(parsel)))
            for i in idx_ap:
                p = split_ap(vals[i])
                if p and p not in aps:
                    aps.append(p)
            if not (ada and parsel):
                comb = split_ap(gv("adaparsel")) or (aps[0] if aps else None)
                if comb:
                    ada, parsel = ada or comb[0], parsel or comb[1]
            mah = gv("mahalle")
            kisi = " ".join(v for v in (vals[ix[n]] for n in person) if v)
            key = norm_key(a[ix[pkey]]) if pkey else ""
            if self.bmode:
                beyan = "; ".join(beyans.get(norm_key(a[ix[bpkey]]), []))
                if beyan:
                    hay += " " + fold(beyan)  # 'narenciye' yazınca beyanlı parseller de gelsin
            else:
                beyan = gv("beyan")
            parcels.append((f.id(), hay, tuple(aps), key, fold(mah),
                            (kisi, gv("ilce"), mah, ada, parsel, beyan)))
        self.parcels = parcels

        if self.omode:
            keys = {p[3] for p in parcels if p[3]}
            onames = owner_fields.names()
            osearch = [n for n in cfg.get("owner_search", []) if n in onames]
            extra = [n for n in onames if any(x in _key(n) for x in _OWNER_EXTRA)
                     and n not in osearch]
            hisse = cfg.get("owner_hisse") if cfg.get("owner_hisse") in onames else ""
            okey = cfg["owner_key"]
            wanted = osearch + extra + [okey] + ([hisse] if hisse else [])
            oix = {n: onames.index(n) for n in wanted}
            owners = {}
            for c, f in enumerate(owner_source.getFeatures(_request(owner_fields, wanted))):
                if c % 2000 == 0:
                    if is_cancelled and is_cancelled():
                        return False
                    if progress and owner_total:
                        progress(min(99, 50 + 50 * c / owner_total))
                a = f.attributes()
                k = norm_key(a[oix[okey]])
                if k not in keys:
                    continue
                nm = " ".join(v for v in (val_str(a[oix[n]]) for n in osearch) if v)
                disp = nm
                if hisse:
                    h = val_str(a[oix[hisse]])
                    if h:
                        disp += f" ({h})"
                hay = fold(" ".join([nm] + [val_str(a[oix[n]]) for n in extra]))
                owners.setdefault(k, []).append((disp, hay))
            self.owners = owners
        return True

    # -------------------------------------------------- arama
    def owners_of_key(self, key):
        return [d for d, _ in self.owners.get(key, [])]

    def beyans_of_key(self, key):
        return list(self.beyans.get(key, []))

    def search(self, query, mahalle_filter=None, limit=500):
        """Kurallar:
          * Harf içeren kelimeler: parselin herhangi bir özniteliğinde ya da malik adında geçmeli.
          * Rakam kelimeleri: herhangi bir öznitelikte tam sayı olarak geçmeli (110 ≠ 1100).
          * '110/2' biçimi: ada=110 ve parsel=2 (ayrı sütunlar ya da tek 'Ada/Parsel' sütunu).
        Dönüş: (sonuç listesi, limit aşıldı mı)"""
        tokens, ap = parse_query(query)
        if not tokens and not ap:
            return [], False
        text = [t for t in tokens if not t.isdigit()]
        nums = [_num_matcher(t) for t in tokens if t.isdigit()]
        # kişiye ait sayılabilecek sayılar: TC / vergi no gibi uzun numaralar
        pnums = [_num_matcher(t) for t in tokens if t.isdigit() and len(norm_num(t)) >= 6]
        mf = fold(mahalle_filter) if mahalle_filter else ""
        use_owner = self.omode and bool(text or pnums)

        def ok(h):
            return all(t in h for t in text) and all(m(h) for m in nums)

        res = []
        for fid, hay, aps, key, mah_f, d in self.parcels:
            if mf and mah_f != mf:
                continue
            if ap and ap not in aps:
                continue
            rows = []
            if use_owner:
                for odisp, ohay in self.owners.get(key, ()):
                    # malik satırı: en az bir kelime kişinin kendisine ait olmalı
                    if not (any(t in ohay for t in text) or any(m(ohay) for m in pnums)):
                        continue
                    if ok(ohay + " " + hay):
                        rows.append(odisp)
            if not rows and ok(hay):
                # malik tablosu varsa asıl kaynak odur (birleştirmeyle gelen alan tek malik gösterir)
                kisi = _join_owners(self.owners_of_key(key)) if self.omode else ""
                kisi = kisi or d[0]
                rows.append(kisi)
            for kisi in rows:
                if self.generic:
                    rec = dict(zip(self.colkeys, d))
                    rec["fid"] = fid
                    res.append(rec)
                else:
                    res.append({"fid": fid, "kisi": kisi, "ilce": d[1], "mahalle": d[2],
                                "ada": d[3], "parsel": d[4], "beyan": d[5]})
                if len(res) >= limit:
                    return res, True
        return res, False


def search(source, fields, cfg, query, mahalle_filter=None, limit=500, is_cancelled=None,
           owner_source=None, owner_fields=None):
    """Tek seferlik arama (dizini kurup arar). Panel kalıcı dizin kullanır."""
    idx = SearchIndex()
    bl = beyan_layer(cfg)
    if not idx.build(source, fields, cfg, owner_source, owner_fields, is_cancelled,
                     beyan_source=bl, beyan_fields=bl.fields() if bl else None):
        return [], False
    return idx.search(query, mahalle_filter, limit)
