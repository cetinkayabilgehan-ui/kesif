# -*- coding: utf-8 -*-
"""QGIS sol alttaki konum çubuğu (Ctrl+K) için arama filtresi. Kullanım:  pk ahmet yılmaz"""

from qgis.core import QgsLocatorFilter, QgsLocatorResult, QgsProject


def _set_user_data(res, data):
    if hasattr(res, "setUserData"):
        res.setUserData(data)
    else:
        res.userData = data


def _get_user_data(res):
    ud = res.userData
    return ud() if callable(ud) else ud


class ParselLocatorFilter(QgsLocatorFilter):
    def __init__(self, dock_getter):
        super().__init__()
        self.dock_getter = dock_getter
        self._index = None
        self.setUseWithoutPrefix(False)

    def clone(self):
        return ParselLocatorFilter(self.dock_getter)

    def name(self):
        return "kesif"

    def displayName(self):
        return "Keşif (öznitelik / ada-parsel / malik)"

    def prefix(self):
        return "pk"

    def prepare(self, string, context):
        # Ana iş parçacığında çalışır: paneldeki hazır dizini al (yoksa kurmaya başlat)
        self._index = None
        dock = self.dock_getter()
        if dock is None or dock.layer() is None or len(string.strip()) < 2:
            return []
        if dock.ensure_index():
            self._index = dock.index
            self._layer_id = dock.layer().id()
        return []

    def fetchResults(self, string, context, feedback):
        if self._index is None:
            return
        res, _ = self._index.search(string, limit=30)
        for r in res:
            if feedback.isCanceled():
                return
            lr = QgsLocatorResult()
            lr.filter = self
            lr.displayString = r["kisi"] or f"{r['ada']}/{r['parsel']}"
            lr.description = f"{r['ilce']} / {r['mahalle']}  ada {r['ada']} parsel {r['parsel']}" + \
                (f"  · {r['beyan'][:60]}" if r["beyan"] else "")
            _set_user_data(lr, [self._layer_id, r["fid"], dict(r)])
            self.resultFetched.emit(lr)

    def triggerResult(self, result):
        layer_id, fid, rec = _get_user_data(result)
        lyr = QgsProject.instance().mapLayer(layer_id)
        dock = self.dock_getter()
        if lyr is not None and dock is not None:
            dock.show_feature(lyr, fid, rec)
