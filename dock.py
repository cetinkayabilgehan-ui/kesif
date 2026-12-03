# -*- coding: utf-8 -*-
"""Keşif - arama paneli."""

import json
import os
import time

from qgis.PyQt.QtCore import QSettings, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QGuiApplication
try:
    from qgis.PyQt.QtGui import QAction  # Qt6
except ImportError:
    from qgis.PyQt.QtWidgets import QAction  # Qt5
from qgis.PyQt.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDockWidget,
                                 QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                                 QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                                 QToolButton, QVBoxLayout, QWidget)
from qgis.core import (Qgis, QgsApplication, QgsDistanceArea, QgsExpression,
                       QgsFeatureRequest, QgsMapLayerProxyModel, QgsProject, QgsTask,
                       QgsVectorLayer, QgsVectorLayerFeatureSource, QgsWkbTypes)
from qgis.gui import QgsFilterLineEdit, QgsMapLayerComboBox, QgsRubberBand

from .exporters import write_kmz, write_xlsx
from .settings_dialog import SettingsDialog
from .utils import (ROLES, SearchIndex, beyan_layer, beyan_mode, beyan_text, display_columns,
                    fold, is_parcel, load_config, norm_key, norm_num, owner_layer, owner_mode,
                    val_str)

TITLE = "Keşif"
FID_ROLE = Qt.ItemDataRole.UserRole
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
_NUM = __import__("re").compile(r"-?\d+(?:[.,]\d+)?")


class SortItem(QTableWidgetItem):
    """Sayıları sayısal, metinleri Türkçe-duyarsız sıralar."""

    def __lt__(self, other):
        a, b = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                pass
        return super().__lt__(other)


def _sort_key(text):
    t = text.strip()
    if t and _NUM.fullmatch(t):
        try:
            return (0, float(t.replace(",", ".")), "")
        except ValueError:
            pass
    n = norm_num(t)
    if n.isdigit():
        return (0, float(n), "")
    return (1, 0.0, fold(t))


def _layer_filter():
    try:
        return Qgis.LayerFilter.HasGeometry
    except AttributeError:
        return QgsMapLayerProxyModel.HasGeometry


def _geom_kind(lyr):
    """'polygon' / 'line' / 'point'"""
    gt = lyr.geometryType()
    s = str(gt).lower()
    if "polygon" in s or gt == 2:
        return "polygon"
    if "line" in s or gt == 1:
        return "line"
    return "point"


def _tr_num(x, dec=2):
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


class KesifDock(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__(TITLE, parent)
        self.setObjectName("KesifDock")
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.cfg = {}
        self.cols = []
        self.results = []
        self.rb = None
        self.index = None
        self.index_sig = None
        self.task = None
        self._task_sig = None
        self.pending = False
        self._watched = []

        w = QWidget()
        # Kompakt görünüm: bir punto küçük yazı, dar boşluklar
        font = w.font()
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
            w.setFont(font)
        root = QVBoxLayout(w)
        root.setContentsMargins(3, 3, 3, 3)
        root.setSpacing(3)

        # Katman + ayar
        row = QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(QLabel("Katman:"))
        self.cmb_layer = QgsMapLayerComboBox()
        self.cmb_layer.setFilters(_layer_filter())
        row.addWidget(self.cmb_layer, 1)
        self.btn_cfg = QToolButton()
        self.btn_cfg.setText("⚙")
        self.btn_cfg.setToolTip("Alan eşleştirme")
        row.addWidget(self.btn_cfg)
        root.addLayout(row)

        # Arama satırı
        row = QHBoxLayout()
        row.setSpacing(3)
        self.txt = QgsFilterLineEdit()
        self.txt.setShowSearchIcon(True)
        self.txt.setPlaceholderText("Ad soyad, 110/2, mahalle, numara… her bilgi aranır")
        row.addWidget(self.txt, 1)
        self.btn_search = QPushButton("Ara")
        row.addWidget(self.btn_search)
        self.chk_live = QCheckBox("Yazarken")
        self.chk_live.setToolTip("Yazarken ara")
        self.chk_live.setChecked(True)
        row.addWidget(self.chk_live)
        root.addLayout(row)

        self.lbl_status = QLabel("")  # dizin durumu / sonuç sayısı
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        # Sonuçlar + detay
        split = QSplitter(Qt.Orientation.Vertical)
        self.tbl = QTableWidget(0, 0)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl.setSortingEnabled(True)
        self.tbl.setWordWrap(False)
        self.tbl.setAlternatingRowColors(True)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        split.addWidget(self.tbl)

        self.det = QTableWidget(0, 2)
        self.det.setHorizontalHeaderLabels(["Alan", "Değer"])
        self.det.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.det.horizontalHeader().setStretchLastSection(True)
        self.det.setWordWrap(True)
        split.addWidget(self.det)
        split.setSizes([300, 200])
        root.addWidget(split, 1)
        rh = self.fontMetrics().height() + 5
        for t in (self.tbl, self.det):
            t.verticalHeader().setVisible(False)
            t.verticalHeader().setMinimumSectionSize(rh)
            t.verticalHeader().setDefaultSectionSize(rh)

        # Düğmeler
        row = QHBoxLayout()
        row.setSpacing(3)
        self.btn_go = QPushButton("Git")
        self.btn_go.setToolTip("Seçili sonuca yakınlaş")
        self.btn_all = QPushButton("Tümünü seç")
        self.btn_all.setToolTip("Bütün sonuçları katmanda seç ve hepsini göster")
        self.btn_copy = QPushButton("KMZ kaydet")
        self.btn_copy.setToolTip("Seçili sonuçları (seçim yoksa tümünü) Google Earth KMZ dosyası olarak kaydet")
        self.btn_csv = QPushButton("Excel'e aktar")
        self.btn_csv.setToolTip("Sonuç listesini Excel (.xlsx) dosyası olarak kaydet")
        self.btn_clear = QPushButton("Temizle")
        self.btn_clear.setToolTip("Vurgulamayı ve sonuçları temizle")
        for b in (self.btn_search, self.btn_go, self.btn_all, self.btn_copy, self.btn_csv, self.btn_clear):
            b.setStyleSheet("padding: 2px 6px;")
        for b in (self.btn_go, self.btn_all, self.btn_copy, self.btn_csv, self.btn_clear):
            row.addWidget(b)
        root.addLayout(row)
        self.setWidget(w)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.run_search)

        # Sinyaller
        self.cmb_layer.layerChanged.connect(self.on_layer_changed)
        self.btn_cfg.clicked.connect(self.open_settings)
        self.btn_search.clicked.connect(self.run_search)
        self.txt.returnPressed.connect(self.run_search)
        self.txt.textChanged.connect(self.on_text_changed)
        self.txt.cleared.connect(self.clear_results)
        self.tbl.itemSelectionChanged.connect(self.on_row_selected)
        self.tbl.itemDoubleClicked.connect(lambda _it: self.go_current())
        self.btn_go.clicked.connect(self.go_current)
        self.btn_all.clicked.connect(self.select_all)
        self.btn_copy.clicked.connect(self.export_kmz)
        self.btn_csv.clicked.connect(self.export_excel)
        self.btn_clear.clicked.connect(self.clear_all)
        # Panoya kopyalama: detay tablosunda sağ tık
        act = QAction("Bilgileri kopyala", self.det)
        act.triggered.connect(self.copy_info)
        self.det.addAction(act)
        self.det.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        QgsProject.instance().readProject.connect(self._on_read_project)
        self.visibilityChanged.connect(lambda vis: vis and self.ensure_index())

        self.restore_layer()

    def _on_read_project(self, _doc):
        self.clear_highlight()
        self.restore_layer()

    def cleanup(self):
        try:
            QgsProject.instance().readProject.disconnect(self._on_read_project)
        except TypeError:
            pass
        self.timer.stop()
        self.invalidate_index()
        self._unwatch()
        self.clear_highlight()

    def _msg(self, text):
        bar = self.iface.messageBar()
        if bar is not None:
            bar.pushSuccess(TITLE, text)

    # ------------------------------------------------------------ arama dizini
    # Katman bir kez arka planda okunur, aramalar bellekten yapılır (600 bin kayıtta bile anlık).
    def _index_sig(self):
        lyr = self.layer()
        if lyr is None:
            return None
        return (lyr.id(), json.dumps(self.cfg, sort_keys=True))

    def index_ready(self):
        return self.index is not None and self.index_sig == self._index_sig()

    def invalidate_index(self, *_args):
        self.index = None
        self.index_sig = None
        if self.task is not None:
            try:
                self.task.cancel()
            except RuntimeError:
                pass
            self.task = None
            self._task_sig = None

    def _watch(self):
        """Veri değişince (düzenleme, kaydetme) dizini yenile."""
        self._unwatch()
        lyrs = [self.layer()]
        if is_parcel(self.cfg):
            lyrs += [owner_layer(self.cfg), beyan_layer(self.cfg)]
        for l in lyrs:
            if l is not None:
                l.dataChanged.connect(self.invalidate_index)
                self._watched.append(l)

    def _unwatch(self):
        for l in self._watched:
            try:
                l.dataChanged.disconnect(self.invalidate_index)
            except (TypeError, RuntimeError):
                pass
        self._watched = []

    def ensure_index(self):
        """Dizin hazırsa True döner; değilse (gerekirse) arka planda kurmaya başlar."""
        sig = self._index_sig()
        if sig is None:
            return False
        if self.index_ready():
            return True
        if self.task is not None and self._task_sig == sig:
            return False
        self.invalidate_index()
        lyr = self.layer()
        parcel = is_parcel(self.cfg)
        ol = owner_layer(self.cfg) if parcel else None
        bl = beyan_layer(self.cfg) if parcel else None
        src, fields, total = QgsVectorLayerFeatureSource(lyr), lyr.fields(), lyr.featureCount()
        osrc = QgsVectorLayerFeatureSource(ol) if ol is not None else None
        ofields = ol.fields() if ol is not None else None
        ototal = ol.featureCount() if ol is not None else 0
        bsrc = QgsVectorLayerFeatureSource(bl) if bl is not None else None
        bfields = bl.fields() if bl is not None else None
        cfg = dict(self.cfg)
        idx = SearchIndex()

        def run(task):
            return idx.build(src, fields, cfg, osrc, ofields, is_cancelled=task.isCanceled,
                             progress=task.setProgress, total=total, owner_total=ototal,
                             beyan_source=bsrc, beyan_fields=bfields)

        def done(exception, result=None):
            if self._task_sig != sig:
                return  # eski / iptal edilmiş görev
            self.task = None
            self._task_sig = None
            if exception is not None:
                self.lbl_status.setText(f"<span style='color:#c0392b'>Dizin hazırlanamadı: {exception}</span>")
                return
            if result:
                self.index, self.index_sig = idx, sig

                def tr(n):
                    return f"{n:,}".replace(",", ".")
                txt = f"Hazır: {tr(len(idx.parcels))} {'kayıt' if idx.generic else 'parsel'}"
                if idx.omode:
                    txt += f", {tr(sum(len(v) for v in idx.owners.values()))} malik"
                if idx.bmode:
                    txt += f", {tr(len(idx.beyans))} beyanlı parsel"
                self.lbl_status.setText(txt)
                if self.pending:
                    self.pending = False
                    self.run_search()

        self.task = QgsTask.fromFunction(f"{TITLE}: {lyr.name()} dizini", run, on_finished=done)
        self._task_sig = sig
        self.task.progressChanged.connect(
            lambda p: self._task_sig == sig and
            self.lbl_status.setText(f"Arama dizini hazırlanıyor… %{p:.0f}"))
        self.lbl_status.setText("Arama dizini hazırlanıyor…")
        QgsApplication.taskManager().addTask(self.task)
        return False

    # ------------------------------------------------------------ katman / ayar
    def layer(self):
        return self.cmb_layer.currentLayer()

    def restore_layer(self):
        prj = QgsProject.instance()
        lid = prj.readEntry("Kesif", "layer", "")[0] or \
            prj.readEntry("ParselKesif", "layer", "")[0]  # eski sürümün kaydı
        lyr = QgsProject.instance().mapLayer(lid) if lid else None
        if lyr is None:
            # Adında parsel/kadastro geçen ilk katmanı tercih et
            for l in QgsProject.instance().mapLayers().values():
                if isinstance(l, QgsVectorLayer) and l.isSpatial():
                    k = fold(l.name())
                    if any(x in k for x in ("parsel", "kadastro", "tapu", "malik")):
                        lyr = l
                        break
        if lyr is not None:
            self.cmb_layer.setLayer(lyr)
        self.on_layer_changed(self.layer())

    def on_layer_changed(self, layer):
        self.clear_highlight()
        if layer is None:
            self.cfg = {}
            self.cols = []
            self.clear_results()
            self.invalidate_index()
            self._unwatch()
            self.lbl_status.setText("Bir katman seçin.")
            return
        prj = QgsProject.instance()
        if prj.readEntry("Kesif", "layer", "")[0] != layer.id():
            prj.writeEntry("Kesif", "layer", layer.id())
        self.cfg = load_config(layer)
        # Sonuç sütunları seçili katmana göre: parsel katmanında özet, diğerlerinde kendi alanları
        self.cols = display_columns(layer, self.cfg)
        self.tbl.setSortingEnabled(False)
        self.tbl.setColumnCount(len(self.cols))
        self.tbl.setHorizontalHeaderLabels([c[1] for c in self.cols])
        self.tbl.setSortingEnabled(True)
        self.clear_results()
        self._watch()
        self._update_cfg_tooltip()
        self.lbl_status.setText("")
        if self.isVisible():
            self.ensure_index()

    def _update_cfg_tooltip(self):
        c = self.cfg
        if not is_parcel(c):
            self.btn_cfg.setToolTip("Alan eşleştirme\nBu katman genel modda: tüm öznitelikler aranır ve listelenir.\n"
                                    "Ada/parsel alanı seçilirse parsel moduna geçer.")
            return
        lines = [f"{lbl}: {c.get(r) or '—'}" for r, lbl in ROLES]
        ol, bl = owner_layer(c), beyan_layer(c)
        if ol is not None:
            lines.append(f"Malik tablosu: {ol.name()}")
        if bl is not None:
            lines.append(f"Ürün beyanı: {bl.name()}")
        self.btn_cfg.setToolTip("Alan eşleştirme\n" + "\n".join(lines))

    def open_settings(self):
        lyr = self.layer()
        if lyr is None:
            return
        dlg = SettingsDialog(lyr, self)
        if dlg.exec():
            self.on_layer_changed(lyr)

    # ------------------------------------------------------------ arama
    def on_text_changed(self, text):
        if self.chk_live.isChecked() and len(text.strip()) >= 3:
            self.timer.start()

    def run_search(self):
        self.timer.stop()
        lyr = self.layer()
        q = self.txt.text().strip()
        if lyr is None or not q:
            return
        if not self.ensure_index():
            self.pending = True  # dizin hazır olunca kendiliğinden aranır
            return
        t0 = time.time()
        res, over = self.index.search(q)
        self.fill_table(res)
        msg = f"<b>{len(res)}</b> sonuç ({time.time() - t0:.2f} sn)"
        if over:
            msg += " – ilk 500 gösteriliyor, kelime ekleyerek daraltın."
        self.lbl_status.setText(msg)
        if len(res) == 1:
            self.tbl.selectRow(0)  # tek sonuç: doğrudan git

    def fill_table(self, res):
        self.results = res
        self.tbl.setSortingEnabled(False)
        self.tbl.setRowCount(len(res))
        for r, rec in enumerate(res):
            for c, (key, _) in enumerate(self.cols):
                text = rec.get(key, "")
                it = SortItem(text)
                it.setData(FID_ROLE, rec["fid"])
                it.setData(SORT_ROLE, _sort_key(text))
                if len(text) > 30:
                    it.setToolTip(text)
                self.tbl.setItem(r, c, it)
        self.tbl.setSortingEnabled(True)
        self.tbl.resizeColumnsToContents()
        for c in range(self.tbl.columnCount()):
            if self.tbl.columnWidth(c) > 220:
                self.tbl.setColumnWidth(c, 220)
        self.det.setRowCount(0)

    def clear_results(self):
        self.results = []
        self.tbl.setRowCount(0)
        self.det.setRowCount(0)

    # ------------------------------------------------------------ seçim / harita
    def selected_fids(self):
        rows = sorted({i.row() for i in self.tbl.selectedIndexes()})
        return list(dict.fromkeys(self.tbl.item(r, 0).data(FID_ROLE) for r in rows))

    def on_row_selected(self):
        fids = self.selected_fids()
        if fids:
            self.show_details(fids[0])
            self.go_to(fids)

    def go_current(self):
        fids = self.selected_fids()
        if fids:
            self.go_to(fids)

    def go_to(self, fids):
        lyr = self.layer()
        if lyr is None or not fids:
            return
        req = QgsFeatureRequest().setFilterFids(fids)
        if not any(f.hasGeometry() and not f.geometry().isEmpty() for f in lyr.getFeatures(req)):
            self.lbl_status.setText("<span style='color:#b36b00'>Seçilen kaydın geometrisi boş, "
                                    "haritada gösterilemiyor.</span>")
            lyr.selectByIds(fids)
            return
        self.canvas.zoomToFeatureIds(lyr, fids)
        if self.canvas.scale() < 500:
            self.canvas.zoomScale(500)
        lyr.selectByIds(fids)
        self.highlight(lyr, fids)
        self.canvas.flashFeatureIds(lyr, fids)

    def highlight(self, lyr, fids):
        self.clear_highlight()
        self.rb = QgsRubberBand(self.canvas, lyr.geometryType())
        self.rb.setStrokeColor(QColor(230, 0, 0))
        self.rb.setFillColor(QColor(255, 0, 0, 40))
        self.rb.setWidth(3)
        self.rb.setIconSize(12)
        for fid in fids:
            f = lyr.getFeature(fid)
            if f.hasGeometry():
                self.rb.addGeometry(f.geometry(), lyr)

    def clear_highlight(self):
        if self.rb is not None:
            self.canvas.scene().removeItem(self.rb)
            self.rb = None

    def show_details(self, fid):
        lyr = self.layer()
        f = lyr.getFeature(fid)
        rows = []
        for i, fld in enumerate(lyr.fields()):
            v = val_str(f.attribute(i))
            if v:
                rows.append((lyr.attributeDisplayName(i), v))
        parcel = is_parcel(self.cfg)
        ol = owner_layer(self.cfg) if parcel else None
        if ol is not None and owner_mode(self.cfg, lyr.fields(), ol.fields()):
            raw = f[self.cfg["parcel_key"]]
            if self.index_ready() and self.index.omode:
                owners = self.index.owners_of_key(norm_key(raw))
            else:
                owners = self._owners_direct(ol, raw)
            for n, o in enumerate(owners, 1):
                rows.append((f"Malik {n}", o))
            if not owners:
                rows.append(("Malik", "— (malik tablosunda kayıt yok)"))
        bl = beyan_layer(self.cfg) if parcel else None
        if bl is not None and beyan_mode(self.cfg, lyr.fields(), bl.fields()):
            raw = f[self.cfg["beyan_pkey"]]
            if self.index_ready() and self.index.bmode:
                beyans = self.index.beyans_of_key(norm_key(raw))
            else:
                beyans = self._beyans_direct(bl, raw)
            for n, b in enumerate(beyans, 1):
                rows.append((f"Ürün beyanı {n}" if len(beyans) > 1 else "Ürün beyanı", b))
            if not beyans:
                rows.append(("Ürün beyanı", f"— ({bl.name()} içinde kayıt yok)"))
        if not f.hasGeometry() or f.geometry().isEmpty():
            rows.append(("Geometri", "— boş (haritada gösterilemez)"))
        else:
            da = QgsDistanceArea()
            da.setSourceCrs(lyr.crs(), QgsProject.instance().transformContext())
            da.setEllipsoid(QgsProject.instance().ellipsoid() or "NONE")
            kind = _geom_kind(lyr)
            if kind == "polygon":
                rows.append(("Hesaplanan alan (m²)", _tr_num(da.measureArea(f.geometry()))))
            elif kind == "line":
                rows.append(("Hesaplanan uzunluk (m)", _tr_num(da.measureLength(f.geometry()))))
            c = f.geometry().centroid().asPoint()
            rows.append((f"Merkez ({lyr.crs().authid()})", f"{c.x():.3f}, {c.y():.3f}"))
        self.det.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self.det.setItem(r, 0, QTableWidgetItem(k))
            it = QTableWidgetItem(v)
            it.setToolTip(v)
            self.det.setItem(r, 1, it)
        self.det.resizeColumnToContents(0)
        self.det.resizeRowsToContents()

    def _owners_direct(self, ol, raw):
        """Dizin hazır değilse malikleri doğrudan sorgula (veritabanında WHERE ile)."""
        c = self.cfg
        expr = QgsExpression.createFieldEqualityExpression(c["owner_key"], raw)
        req = QgsFeatureRequest().setFilterExpression(expr)
        out = []
        for of in ol.getFeatures(req):
            nm = " ".join(v for v in (val_str(of[n]) for n in c.get("owner_search", [])) if v)
            h = val_str(of[c["owner_hisse"]]) if c.get("owner_hisse") else ""
            out.append(nm + (f" ({h})" if h else ""))
        return out

    def _beyans_direct(self, bl, raw):
        c = self.cfg
        # anahtar tipleri farklı olabilir (metin '0123' / tamsayı 123): sayıya çevirip dene
        val = raw
        try:
            if bl.fields().field(c["beyan_key"]).isNumeric():
                val = int(norm_key(raw))
        except (ValueError, TypeError):
            pass
        req = QgsFeatureRequest().setFilterExpression(
            QgsExpression.createFieldEqualityExpression(c["beyan_key"], val))
        out = []
        for bf in bl.getFeatures(req):
            t = beyan_text([(n, bf[n]) for n in c.get("beyan_fields", [])])
            if t and t not in out:
                out.append(t)
        return out

    def show_feature(self, layer, fid, rec=None):
        """Konum çubuğundan (locator) gelen sonucu panelde göster."""
        if layer is not self.layer():
            self.cmb_layer.setLayer(layer)
        self.show()
        self.raise_()
        if not any(r["fid"] == fid for r in self.results):
            self.fill_table([rec or self._record(layer, fid)])
        for r in range(self.tbl.rowCount()):
            if self.tbl.item(r, 0).data(FID_ROLE) == fid:
                self.tbl.selectRow(r)
                break

    def _record(self, layer, fid):
        f = layer.getFeature(fid)
        names = layer.fields().names()
        if not is_parcel(self.cfg):
            rec = {n: val_str(f[n]) for n in names}
        else:
            def g(n):
                return val_str(f[n]) if n and n in names else ""
            rec = {k: g(self.cfg.get(k)) for k, _ in ROLES}
            rec["kisi"] = " ".join(v for v in (g(n) for n in self.cfg.get("search", [])) if v)
        rec["fid"] = fid
        return rec

    def select_all(self):
        lyr = self.layer()
        fids = list(dict.fromkeys(r["fid"] for r in self.results))
        if lyr and fids:
            self.go_to(fids)

    # ------------------------------------------------------------ dışa aktarım
    def copy_info(self):
        lines = [f"{self.det.item(r, 0).text()}: {self.det.item(r, 1).text()}"
                 for r in range(self.det.rowCount())]
        if lines:
            QGuiApplication.clipboard().setText("\n".join(lines))
            self._msg("Bilgiler panoya kopyalandı.")

    def _table_rows(self, only_selected=False):
        rows = range(self.tbl.rowCount())
        if only_selected:
            sel = sorted({i.row() for i in self.tbl.selectedIndexes()})
            rows = sel or rows
        return list(rows)

    def _save_path(self, title, default_name, filt, ext):
        last = QSettings().value("Kesif/lastDir", os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(self, title, os.path.join(last, default_name), filt)
        if not path:
            return None
        if not path.lower().endswith(ext):
            path += ext
        QSettings().setValue("Kesif/lastDir", os.path.dirname(path))
        return path

    def _kmz_items(self):
        """Tablo satırlarını (seçili ya da tümü) nesne başına KMZ kaydına çevirir."""
        parcel = is_parcel(self.cfg)
        items = {}
        for r in self._table_rows(only_selected=True):
            fid = self.tbl.item(r, 0).data(FID_ROLE)
            vals = [(h, self.tbl.item(r, c).text()) for c, (_, h) in enumerate(self.cols)]
            it = items.get(fid)
            if it is None:
                if parcel:
                    rec = {k: self.tbl.item(r, c).text() for c, (k, _) in enumerate(self.cols)}
                    name = f"{rec['ada']}/{rec['parsel']}" if rec["ada"] or rec["parsel"] else str(fid)
                    if rec["mahalle"]:
                        name += f" – {rec['mahalle']}"
                else:
                    name = next((v for _, v in vals if v), str(fid))
                items[fid] = {"fid": fid, "name": name, "rows": vals}
            elif parcel and vals[0][1]:
                # aynı parselin diğer malikleri tek kayıtta birleşsin
                h, v = it["rows"][0]
                if vals[0][1] not in v.split(", "):
                    it["rows"][0] = (h, f"{v}, {vals[0][1]}" if v else vals[0][1])
        return list(items.values())

    def export_kmz(self):
        lyr = self.layer()
        if lyr is None or not self.results:
            return
        items = self._kmz_items()
        path = self._save_path("KMZ kaydet", "kesif.kmz", "Google Earth KMZ (*.kmz)", ".kmz")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            n = write_kmz(path, lyr, items)
        except (OSError, IOError) as e:
            QMessageBox.warning(self, TITLE, f"KMZ yazılamadı:\n{e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        if n == 0:
            QMessageBox.information(self, TITLE, "Seçilen kayıtların geometrisi boş; KMZ oluşturulmadı.")
            return
        self._msg(f"{n} nesne KMZ olarak kaydedildi: {path}")

    def export_excel(self):
        if not self.results:
            return
        path = self._save_path("Excel'e aktar", "kesif.xlsx", "Excel (*.xlsx)", ".xlsx")
        if not path:
            return
        rows = [[self.tbl.item(r, c).text() for c in range(len(self.cols))] for r in self._table_rows()]
        try:
            n = write_xlsx(path, [c[1] for c in self.cols], rows)
        except (OSError, IOError) as e:
            QMessageBox.warning(self, TITLE,
                                f"Excel dosyası yazılamadı (dosya Excel'de açık olabilir):\n{e}")
            return
        self._msg(f"{n} satır Excel'e aktarıldı: {path}")

    def clear_all(self):
        self.clear_highlight()
        lyr = self.layer()
        if lyr:
            lyr.removeSelection()
        self.txt.clear()
        self.clear_results()

    def closeEvent(self, e):
        self.clear_highlight()
        super().closeEvent(e)
