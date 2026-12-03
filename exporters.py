# -*- coding: utf-8 -*-
"""Keşif - dışa aktarım: Google Earth KMZ ve Excel (.xlsx)."""

import html
import os
import re
import shutil
import tempfile
import zipfile

from qgis.PyQt.QtGui import QColor
from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                       QgsFeature, QgsField, QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol,
                       QgsProject, QgsSingleSymbolRenderer,
                       QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)

try:  # QGIS ≥ 3.38 / 4
    from qgis.PyQt.QtCore import QMetaType
    _STR, _INT, _REAL = QMetaType.Type.QString, QMetaType.Type.Int, QMetaType.Type.Double
except (ImportError, AttributeError):
    from qgis.PyQt.QtCore import QVariant
    _STR, _INT, _REAL = QVariant.String, QVariant.Int, QVariant.Double

_INT_RE = re.compile(r"-?\d+")
_DEC_RE = re.compile(r"-?\d+\.\d+")


def _no_error():
    try:
        return QgsVectorFileWriter.WriterError.NoError
    except AttributeError:
        return QgsVectorFileWriter.NoError


def _per_feature_symbology():
    try:
        return Qgis.FeatureSymbologyExport.PerFeature
    except AttributeError:
        return QgsVectorFileWriter.FeatureSymbology


def _write(layer, path, driver, layer_name, ct=None, ds_opts=None, symbology=False):
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = driver
    opts.fileEncoding = "UTF-8"
    opts.layerName = layer_name
    if ct is not None:
        opts.ct = ct
    if ds_opts:
        opts.datasourceOptions = ds_opts
    if symbology:
        opts.symbologyExport = _per_feature_symbology()
    res = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, path, QgsProject.instance().transformContext(), opts)
    if res[0] != _no_error():
        raise IOError(res[1] or f"{driver} yazılamadı")


def _symbol_for(layer):
    """Google Earth'te görünüm: kırmızı; alanlarda yarı saydam dolgu."""
    s = str(layer.geometryType()).lower()
    gt = layer.geometryType()
    if "polygon" in s or gt == 2:
        return QgsFillSymbol.createSimple({"color": "255,0,0,60", "outline_color": "230,0,0,255",
                                           "outline_width": "0.8"})
    if "line" in s or gt == 1:
        return QgsLineSymbol.createSimple({"color": "230,0,0,255", "width": "0.8"})
    return QgsMarkerSymbol.createSimple({"color": "230,0,0,255", "size": "3"})


def write_kmz(path, layer, items):
    """items: [{'fid', 'name', 'rows': [(başlık, değer), ...]}] (nesne başına bir kayıt).
    Her katman türünde (alan / çizgi / nokta) çalışır. Dönüş: yazılan nesne sayısı."""
    geom_type = QgsWkbTypes.displayString(layer.wkbType()) or "MultiPolygon"
    mem = QgsVectorLayer(geom_type, "Keşif", "memory")
    mem.setCrs(layer.crs())
    pr = mem.dataProvider()
    pr.addAttributes([QgsField("Name", _STR), QgsField("Description", _STR)])
    mem.updateFields()

    feats = []
    for it in items:
        src = layer.getFeature(it["fid"])
        if not src.hasGeometry() or src.geometry().isEmpty():
            continue
        desc = "<table>" + "".join(
            f"<tr><td><b>{html.escape(str(k))}</b></td><td>{html.escape(str(v))}</td></tr>"
            for k, v in it.get("rows", []) if v) + "</table>"
        f = QgsFeature(mem.fields())
        f.setGeometry(src.geometry())
        f.setAttributes([it.get("name") or str(it["fid"]), desc])
        feats.append(f)
    if not feats:
        return 0
    pr.addFeatures(feats)
    mem.setRenderer(QgsSingleSymbolRenderer(_symbol_for(layer)))

    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    ct = QgsCoordinateTransform(layer.crs(), wgs, QgsProject.instance())
    tmpdir = tempfile.mkdtemp(prefix="kesif_")
    try:
        kml = os.path.join(tmpdir, "doc.kml")
        _write(mem, kml, "KML", "Keşif", ct,
               ["NameField=Name", "DescriptionField=Description"], symbology=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(kml, "doc.kml")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return len(feats)


def write_xlsx(path, headers, rows):
    """headers: sütun başlıkları, rows: metin listeleri. Tamamen sayı olan sütunlar sayı yazılır."""
    # Sütun tipi: tam sayı / ondalık / metin. Baştaki sıfırı olan kodlar ve TC gibi
    # uzun numaralar metin kalır (Excel bozmasın).
    kinds = []
    for c in range(len(headers)):
        vals = [r[c] for r in rows if r[c]]
        if vals and all(_INT_RE.fullmatch(v) and len(v) < 10 and not (len(v) > 1 and v[0] == "0")
                        for v in vals):
            kinds.append("int")
        elif vals and all(_INT_RE.fullmatch(v) or _DEC_RE.fullmatch(v) for v in vals) \
                and any(_DEC_RE.fullmatch(v) for v in vals):
            kinds.append("real")
        else:
            kinds.append("str")
    mem = QgsVectorLayer("None", "Keşif", "memory")
    pr = mem.dataProvider()
    pr.addAttributes([QgsField(h, {"int": _INT, "real": _REAL}.get(kinds[i], _STR))
                      for i, h in enumerate(headers)])
    mem.updateFields()

    def conv(v, k):
        if k == "str":
            return v
        if not v:
            return None
        return int(v) if k == "int" else float(v)

    feats = []
    for r in rows:
        f = QgsFeature(mem.fields())
        f.setAttributes([conv(v, kinds[i]) for i, v in enumerate(r)])
        feats.append(f)
    pr.addFeatures(feats)
    if os.path.exists(path):
        os.remove(path)  # XLSX sürücüsü var olan dosyaya sayfa eklemeye çalışır
    _write(mem, path, "XLSX", "Keşif")
    return len(feats)
