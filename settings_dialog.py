# -*- coding: utf-8 -*-
"""Alan eşleştirme penceresi: parsel alanları + isteğe bağlı ayrı malik tablosu."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel,
                                 QListWidget, QListWidgetItem, QPushButton, QTabWidget,
                                 QVBoxLayout)
from qgis.core import Qgis, QgsMapLayerProxyModel, QgsProject
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox

from .utils import ROLES, guess_config, load_config, save_config


def _vector_filter():
    try:
        return Qgis.LayerFilter.VectorLayer
    except AttributeError:
        return QgsMapLayerProxyModel.VectorLayer


def _fill_fields(lst, layer, checked=()):
    lst.clear()
    if layer is None:
        return
    for f in layer.fields():
        alias = f.alias()
        it = QListWidgetItem(f.name() + (f"  ({alias})" if alias else ""))
        it.setData(Qt.ItemDataRole.UserRole, f.name())
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if f.name() in checked else Qt.CheckState.Unchecked)
        lst.addItem(it)


def _checked(lst):
    return [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
            if lst.item(i).checkState() == Qt.CheckState.Checked]


class SettingsDialog(QDialog):
    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.setWindowTitle(f"Keşif – Alan eşleştirme ({layer.name()})")
        self.resize(480, 580)
        lay = QVBoxLayout(self)

        # --- Parsel katmanı
        grp = QGroupBox("Parsel katmanı alanları")
        gl = QVBoxLayout(grp)
        form = QFormLayout()
        self.combos = {}
        for role, label in ROLES:
            cb = QgsFieldComboBox()
            cb.setAllowEmptyFieldName(True)
            cb.setLayer(layer)
            self.combos[role] = cb
            form.addRow(label + ":", cb)
        gl.addLayout(form)
        note = QLabel("<small>Arama zaten katmanın <b>tüm</b> özniteliklerinde yapılır; bu eşleştirme "
                      "sonuç tablosundaki sütunlar ve 110/2 gibi ada/parsel araması içindir.</small>")
        note.setWordWrap(True)
        gl.addWidget(note)
        gl.addWidget(QLabel("Ad-soyad / malik alanları (parsel katmanında varsa):"))
        self.lst = QListWidget()
        gl.addWidget(self.lst, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(grp, "Parsel katmanı")
        lay.addWidget(self.tabs, 1)

        # --- Ayrı malik tablosu
        self.grp_owner = QGroupBox("Ayrı malik / hisse tablosu (bir parselde çok malik varsa)")
        self.grp_owner.setCheckable(True)
        ol = QVBoxLayout(self.grp_owner)
        oform = QFormLayout()
        self.cmb_owner = QgsMapLayerComboBox()
        self.cmb_owner.setFilters(_vector_filter())
        self.cmb_owner.setExceptedLayerList([layer])
        self.cmb_owner.setAllowEmptyLayer(True)
        oform.addRow("Malik tablosu:", self.cmb_owner)
        self.cmb_okey = QgsFieldComboBox()
        oform.addRow("Tablodaki bağlantı alanı:", self.cmb_okey)
        self.cmb_pkey = QgsFieldComboBox()
        self.cmb_pkey.setLayer(layer)
        oform.addRow("Parseldeki bağlantı alanı:", self.cmb_pkey)
        self.cmb_hisse = QgsFieldComboBox()
        self.cmb_hisse.setAllowEmptyFieldName(True)
        oform.addRow("Hisse alanı (isteğe bağlı):", self.cmb_hisse)
        ol.addLayout(oform)
        ol.addWidget(QLabel("Malik ad-soyad alanları:"))
        self.lst_owner = QListWidget()
        ol.addWidget(self.lst_owner, 1)
        hint = QLabel("<small>İpucu: Proje Özellikleri › İlişkiler'de parsel ile malik tablosu "
                      "arasında ilişki tanımlıysa “Otomatik tahmin et” bunu kendisi bulur.</small>")
        hint.setWordWrap(True)
        ol.addWidget(hint)
        self.tabs.addTab(self.grp_owner, "Malik tablosu")
        self.cmb_owner.layerChanged.connect(self._owner_changed)

        # --- Ürün beyanı katmanı
        self.grp_beyan = QGroupBox("Ürün beyanı katmanı (beyan sütununda ve aramada kullanılır)")
        self.grp_beyan.setCheckable(True)
        bl = QVBoxLayout(self.grp_beyan)
        bform = QFormLayout()
        self.cmb_beyan = QgsMapLayerComboBox()
        self.cmb_beyan.setFilters(_vector_filter())
        self.cmb_beyan.setExceptedLayerList([layer])
        self.cmb_beyan.setAllowEmptyLayer(True)
        bform.addRow("Beyan katmanı:", self.cmb_beyan)
        self.cmb_bkey = QgsFieldComboBox()
        bform.addRow("Beyandaki bağlantı alanı:", self.cmb_bkey)
        self.cmb_bpkey = QgsFieldComboBox()
        self.cmb_bpkey.setLayer(layer)
        bform.addRow("Parseldeki bağlantı alanı:", self.cmb_bpkey)
        bl.addLayout(bform)
        bl.addWidget(QLabel("Gösterilecek beyan alanları (örn. bitki adı, ekilen alan, tarih):"))
        self.lst_beyan = QListWidget()
        bl.addWidget(self.lst_beyan, 1)
        self.tabs.addTab(self.grp_beyan, "Ürün beyanı")
        self.cmb_beyan.layerChanged.connect(self._beyan_changed)

        btn_guess = QPushButton("Otomatik tahmin et")
        btn_guess.clicked.connect(lambda: self._apply(guess_config(layer)))
        lay.addWidget(btn_guess)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._apply(load_config(layer))

    def _owner_changed(self, lyr, checked=()):
        for cb in (self.cmb_okey, self.cmb_hisse):
            cb.setLayer(lyr)
        _fill_fields(self.lst_owner, lyr, checked)

    def _beyan_changed(self, lyr, checked=()):
        self.cmb_bkey.setLayer(lyr)
        _fill_fields(self.lst_beyan, lyr, checked)

    def _apply(self, cfg):
        for role, cb in self.combos.items():
            cb.setField(cfg.get(role, "") or "")
        _fill_fields(self.lst, self.layer, set(cfg.get("search", [])))
        olyr = QgsProject.instance().mapLayer(cfg.get("owner_layer") or "")
        self.grp_owner.setChecked(olyr is not None)
        self.cmb_owner.blockSignals(True)
        self.cmb_owner.setLayer(olyr)
        self.cmb_owner.blockSignals(False)
        self._owner_changed(olyr, set(cfg.get("owner_search", [])))
        self.cmb_okey.setField(cfg.get("owner_key", "") or "")
        self.cmb_pkey.setField(cfg.get("parcel_key", "") or "")
        self.cmb_hisse.setField(cfg.get("owner_hisse", "") or "")
        blyr = QgsProject.instance().mapLayer(cfg.get("beyan_layer") or "")
        self.grp_beyan.setChecked(blyr is not None)
        self.cmb_beyan.blockSignals(True)
        self.cmb_beyan.setLayer(blyr)
        self.cmb_beyan.blockSignals(False)
        self._beyan_changed(blyr, set(cfg.get("beyan_fields", [])))
        self.cmb_bkey.setField(cfg.get("beyan_key", "") or "")
        self.cmb_bpkey.setField(cfg.get("beyan_pkey", "") or "")

    def config(self):
        cfg = {role: cb.currentField() for role, cb in self.combos.items()}
        cfg["search"] = _checked(self.lst)
        olyr = self.cmb_owner.currentLayer()
        if self.grp_owner.isChecked() and olyr is not None:
            cfg.update({"owner_layer": olyr.id(), "owner_key": self.cmb_okey.currentField(),
                        "parcel_key": self.cmb_pkey.currentField(),
                        "owner_search": _checked(self.lst_owner),
                        "owner_hisse": self.cmb_hisse.currentField()})
        else:
            cfg.update({"owner_layer": "", "owner_key": "", "parcel_key": "",
                        "owner_search": [], "owner_hisse": ""})
        blyr = self.cmb_beyan.currentLayer()
        if self.grp_beyan.isChecked() and blyr is not None:
            cfg.update({"beyan_layer": blyr.id(), "beyan_key": self.cmb_bkey.currentField(),
                        "beyan_pkey": self.cmb_bpkey.currentField(),
                        "beyan_fields": _checked(self.lst_beyan)})
        else:
            cfg.update({"beyan_layer": "", "beyan_key": "", "beyan_pkey": "", "beyan_fields": []})
        return cfg

    def accept(self):
        save_config(self.layer, self.config())
        super().accept()
