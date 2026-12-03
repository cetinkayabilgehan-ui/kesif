# -*- coding: utf-8 -*-
"""
Keşif - QGIS kadastro parsel arama eklentisi
Copyright (C) 2026 Bilgehan Çetinkaya

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 2 of the License, or
(at your option) any later version.
"""


def classFactory(iface):
    from .plugin import KesifPlugin
    return KesifPlugin(iface)
