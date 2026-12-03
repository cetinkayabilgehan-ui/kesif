# -*- coding: utf-8 -*-
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .dock import KesifDock
from .locator_filter import ParselLocatorFilter

ICON = os.path.join(os.path.dirname(__file__), "icon.svg")
MENU = "&Keşif"


class KesifPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None
        self.locator = None

    def initGui(self):
        self.dock = KesifDock(self.iface, self.iface.mainWindow())
        self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.hide()

        self.action = QAction(QIcon(ICON), "Keşif", self.iface.mainWindow())
        self.action.setToolTip("Keşif – katmanda her bilgiyle ara, sonuca git")
        self.action.setCheckable(True)
        self.action.toggled.connect(self.dock.setVisible)
        self.dock.visibilityChanged.connect(self.action.setChecked)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToVectorMenu(MENU, self.action)
        self.iface.registerMainWindowAction(self.action, "")  # Ayarlar > Klavye kısayolları'ndan atanabilir

        self.locator = ParselLocatorFilter(lambda: self.dock)
        self.iface.registerLocatorFilter(self.locator)

    def unload(self):
        if self.locator:
            self.iface.deregisterLocatorFilter(self.locator)
            self.locator = None
        if self.action:
            self.iface.unregisterMainWindowAction(self.action)
            self.iface.removePluginVectorMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
        if self.dock:
            self.dock.cleanup()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
