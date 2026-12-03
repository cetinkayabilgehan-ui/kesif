# Keşif

![Keşif](icon.png)

**Search any vector layer by any attribute — with extra support for cadastral parcels, owners and crop declarations — and jump straight to the result on the map.**

Keşif is a fast search panel for QGIS, designed for cadastral and land-management work but useful with any vector layer. Type what you know, choose the right feature from the result list, and the map takes you there.

## Features

- **Search everything:** every attribute of the chosen layer is searchable, including names, IDs, localities and codes. Matching ignores case and accents.
- **Block/parcel queries:** type `110/2` to find block 110, parcel 2. This works whether block and parcel are stored in two columns or in one combined column.
- **Pick the right match:** results appear in a sortable table that adapts to the layer. Parcel layers get a parcel summary (owner, district, locality, block, parcel, declaration), and any other layer shows its own attributes. Selecting a row zooms to the feature, highlights it and selects it.
- **Owner tables:** owner names can be stored in the parcel layer or in a separate owner table (many owners per parcel, with shares). The link is a key field or an existing QGIS relation.
- **Crop / land-use declarations:** an optional declaration layer is linked by key. Declarations appear in the results and the detail panel, and they are searchable.
- **Fast on large data:** an in-memory index is built once in the background, so searches return almost instantly even on hundreds of thousands of records and QGIS stays responsive.
- **Detail panel:** all attributes of the selected feature, plus (for parcels) its owners and declarations, its computed area or length and its centroid. To copy them to the clipboard, right-click the panel.
- **Export:** save the results to **Excel (.xlsx)**, or save the feature outlines to **Google Earth (.kmz)**.
- **Locator:** type `pk <query>` in the QGIS search bar (Ctrl+K).
- **Automatic setup:** fields, owner tables and declaration layers are detected automatically, and you can adjust the mapping in the settings dialog (⚙). Settings are saved with the project.

## Getting started

1. Open the panel from **Vector › Keşif** or the toolbar button.
2. Choose a layer. The plugin then builds its search index in the background.
3. Type your query and press Enter, then select a result to go to it on the map.

Requires QGIS 3.34 or later (Qt5 and Qt6 / QGIS 4). The user interface is currently in Turkish.

## License

GNU General Public License v2 or later. See [LICENSE](LICENSE).

© Bilgehan Çetinkaya
