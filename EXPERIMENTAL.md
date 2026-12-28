# BallonsTranslator · experimental

[English](#english) · [Magyar](#magyar) · [21 pull requests / 21 átvett PR](#pr)

## English

**Baseline:** [upstream v1.5.28](https://github.com/dmMaze/BallonsTranslator/commit/116e188f8bf262fabba8f2b3fc86e490c31f29f7). The fork's [dev snapshot](https://github.com/teherauto/BallonsTranslator/compare/116e188f8bf262fabba8f2b3fc86e490c31f29f7...e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19) already included optional per-character Stroke outlines, including distorted glyph layouts, and uppercase, lowercase and sentence case buttons. The [experimental changes](https://github.com/teherauto/BallonsTranslator/compare/e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19...experimental) add the features below and the [21 community contributions](#pr).

### Draw and edit speech bubbles

- **Shape Fill:** choose an ellipse, rectangle, thought or shout bubble. Drag to create it, then move or resize it later. The project stores the editable geometry for each page.
- **Tails:** adjust the tip, width, length, angle and bend. Pin the tips while moving the body, add more tails or switch an individual tail to lightning without redrawing the bubble.
- **Text:** create a text box inside the bubble or link an existing one. Move them together and fit the text to the body, excluding the tails. Save reusable presets under My Styles.
- **Paint preview:** use the separate translation opacity slider to position bubbles around translated text. It affects the preview, not the exported text.

### Archive pages in GIMP

From the folder menu, export the current page or all pages. Batch export creates one XCF per page in a new folder. You need a local **GIMP 3.2+** installation with Python batch support to create the files. You can then edit them without BallonsTranslator.

- **Layers:** translations are editable text layers. Bubbles have vector paths. Drawings, erasures, retouching and masks are grouped separately where the project retains them. The original image is kept.
- **Fonts:** the exporter checks the selected face's family, style, full and PostScript names. It tolerates unambiguous spacing, hyphen and underscore differences. Fonts are not embedded. Keep licensed copies and make them available to GIMP.
- **Limits:** this is a one-way export. The bubble and text are not linked in GIMP. Editable text is unrotated, with the angle in the layer name. A hidden image preserves the rendered translation, including rotation and effects. Previously flattened strokes cannot be separated reliably.

### Editing and reliability

At zero glyph slant, horizontal text now accounts for ink extending beyond the usual bounds so accents are not clipped. Lasso boundaries remain in effect when editing detected regions. Drawing controls and saved settings were adjusted for the combined tools. Hungarian labels and regression tests cover the new workflows, including an optional GIMP reopen-and-edit test.

## Magyar

**Kiindulópont:** az [eredeti v1.5.28 kiadás](https://github.com/dmMaze/BallonsTranslator/commit/116e188f8bf262fabba8f2b3fc86e490c31f29f7). A fork [dev ágán](https://github.com/teherauto/BallonsTranslator/compare/116e188f8bf262fabba8f2b3fc86e490c31f29f7...e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19) már elérhető volt a karakterenkénti körvonal torzított betűknél is, valamint a nagybetűs, kisbetűs és mondatkezdő nagybetűs átalakítás. Az [experimental ág](https://github.com/teherauto/BallonsTranslator/compare/e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19...experimental) ezen felül az alábbi fejlesztéseket és [21 közösségi PR](#pr) módosításait tartalmazza.

### Szövegbuborékok rajzolása és szerkesztése

- **Alakzat rajzolása:** válassz elliptikus, téglalap alakú, gondolat- vagy kiabálásbuborékot. Húzással rajzolhatod meg, később pedig áthelyezheted és átméretezheted. A projekt oldalanként tárolja a szerkeszthető alakzatokat.
- **Farkak:** állítható a csúcs helye, a szélesség, a hossz, a szög és a görbület. A csúcsok a buboréktest mozgatásakor rögzíthetők. Több farok is hozzáadható, és bármelyik külön villám alakúra váltható.
- **Szöveg:** létrehozhatsz új szövegdobozt a buborékon belül, vagy hozzárendelhetsz egy meglévőt. Együtt mozgathatod őket, a szöveget pedig a buboréktesthez tördelheted. A farkak nem számítanak bele a szövegterületbe. A saját stílusok későbbre elmenthetők.
- **Rajzolási előnézet:** a fordítás átlátszóságát külön csúszkával állíthatod, így a szöveg köré rajzolhatod a buborékot. Ez nem módosítja az exportált szöveg átlátszóságát.

### Archiválás GIMP-ben

A mappaikon menüjéből az aktuális oldalt vagy a teljes projektet exportálhatod. A kötegelt export új mappában, oldalanként külön XCF-fájlt készít. Ehhez helyben telepített **GIMP 3.2+** és annak Python-támogatása szükséges. Az elkészült fájlok a BallonsTranslator nélkül is szerkeszthetők.

- **Rétegek:** a fordítás szerkeszthető szövegrétegekre kerül, a buborékokhoz vektoros útvonalak tartoznak. A rajzok, radírozások, retusálások és maszkok külön csoportokba kerülnek, amennyiben a projekt még külön tárolja őket. Az eredeti kép is megmarad.
- **Betűtípusok:** az exportáló a családnév, a stílus, a teljes név és a PostScript-név alapján keres. Egyértelmű találatnál a szóköz, kötőjel és aláhúzás eltéréseit is kezeli. A betűkészletek nem ágyazódnak be, ezért a licencüknek megfelelően őrizd meg és tedd őket elérhetővé a GIMP számára.
- **Korlátok:** az export egyirányú. A buborék és a szöveg kapcsolata nem él tovább a GIMP-ben. A szerkeszthető szöveg forgatás nélkül kerül át, a szög a réteg nevében szerepel. A forgatást és az effektusokat rejtett képréteg őrzi. A korábban összeolvasztott ecsetvonások nem választhatók szét megbízhatóan. [Részletes XCF-útmutató](doc/ui/xcf_export.hu.md)

### Szerkesztés és megbízhatóság

A vízszintes szövegdoboz 0°-os karakterdőlésnél is figyelembe veszi a betűk tényleges helyigényét, így az ékezetek nem vágódnak le. A felismert területek szerkesztésekor megmarad a lasszó határa. Az egyesített rajzeszközök vezérlői és mentett beállításai is javultak. Az új funkciókhoz magyar feliratok és automatizált tesztek készültek, köztük egy külön bekapcsolható GIMP-es visszanyitási és szerkesztési próba.

## PR

Integrated from [dmMaze/BallonsTranslator](https://github.com/dmMaze/BallonsTranslator) into this fork. Inclusion here does not imply upstream acceptance.
Az alábbi módosítások ebbe a forkba kerültek be. Ez nem jelenti azt, hogy az eredeti projekt is elfogadta őket.

| PR | English | Magyar |
| --- | --- | --- |
| [#1357](https://github.com/dmMaze/BallonsTranslator/pull/1357) | Rectangle, lasso and polygon selections with contextual tips. | Téglalap, lasszó és sokszög alapú kijelölés, helyzetfüggő súgóval. |
| [#1358](https://github.com/dmMaze/BallonsTranslator/pull/1358) | Paint connected mask regions with live previews and bucket cursors. Shift toggles region mode for inpainting brushes. | Összefüggő maszkrégiók festése élő előnézettel és vödörkurzorral. A retusálóecseteknél a Shift váltja a régiómódot. |
| [#1387](https://github.com/dmMaze/BallonsTranslator/pull/1387) | Add or remove individual detected regions before inpainting. | A felismert foltok egyenként hozzáadhatók vagy eltávolíthatók retusálás előtt. |
| [#1319](https://github.com/dmMaze/BallonsTranslator/pull/1319) | Optional [screentone preservation](doc/modules/inpaint_screentones.md) for two LaMa models, off by default. | Választható [raszterminta-megőrzés](doc/modules/inpaint_screentones.md) két LaMa-modellhez, alapból kikapcsolva. |
| [#1356](https://github.com/dmMaze/BallonsTranslator/pull/1356) | [CTD padding](doc/modules/ctd_padding.md) for new horizontal boxes, 0–64 px, default 0. | Az új vízszintes [CTD-keretek bővítése](doc/modules/ctd_padding.md) 0–64 képponttal, alapérték: 0. |
| [#1433](https://github.com/dmMaze/BallonsTranslator/pull/1433) | Keep tilted Koharu text lines within their detection boxes. | A Koharu által felismert ferde szövegsorok a kereten belül maradnak. |
| [#1382](https://github.com/dmMaze/BallonsTranslator/pull/1382) | Vectorized repetition filtering in Manga OCR. | A Manga OCR hatékonyabban szűri az ismétlődő szövegrészleteket. |
| [#1392](https://github.com/dmMaze/BallonsTranslator/pull/1392) | Report processing failures, restore prior text on OCR failure and distinguish partial Google translation failures. | Feldolgozási hibák jelzése, korábbi szöveg visszaállítása OCR-hibánál és a részleges Google-fordítási hibák külön jelzése. |
| [#1403](https://github.com/dmMaze/BallonsTranslator/pull/1403) | Duplicate text blocks. | Szövegdobozok megkettőzése. |
| [#1411](https://github.com/dmMaze/BallonsTranslator/pull/1411) | Paste text blocks at their original coordinates. | Szövegdobozok beillesztése az eredeti helyükre. |
| [#1405](https://github.com/dmMaze/BallonsTranslator/pull/1405) | Option to wrap only at word boundaries for each text block. | Dobozonként beállítható tördelés kizárólag szóhatáron. |
| [#1402](https://github.com/dmMaze/BallonsTranslator/pull/1402) | Interpret zero letter spacing in old projects as normal spacing. | Régi projektekben a nulla betűköz normál térközt jelent. |
| [#1440](https://github.com/dmMaze/BallonsTranslator/pull/1440) | Preserve empty text block height. | Az üres szövegdobozok magasságának megőrzése. |
| [#1426](https://github.com/dmMaze/BallonsTranslator/pull/1426) | Show the original page to the left or right of the edited page. | Az eredeti oldal a szerkesztett oldal bal vagy jobb oldalán jeleníthető meg. |
| [#1422](https://github.com/dmMaze/BallonsTranslator/pull/1422) | Allow narrower side panels by wrapping controls onto multiple rows. | Keskenyebb oldalpanelek, több sorba tördelődő vezérlőkkel. |
| [#1425](https://github.com/dmMaze/BallonsTranslator/pull/1425) | Remember side panel widths. | Az oldalpanelek szélességének megjegyzése. |
| [#1427](https://github.com/dmMaze/BallonsTranslator/pull/1427) | Close the project without quitting the application. | A projekt bezárása a programból való kilépés nélkül. |
| [#1395](https://github.com/dmMaze/BallonsTranslator/pull/1395) | Match the widths of the global search and replace fields. | Azonos szélességű kereső- és cseremező a globális keresésben. |
| [#1421](https://github.com/dmMaze/BallonsTranslator/pull/1421) | Fix window positioning with an auto-hidden top taskbar on Windows, Qt 5 and 6. | Ablakpozíció javítása automatikusan elrejtett felső Windows-tálcánál Qt 5 és 6 alatt. |
| [#1273](https://github.com/dmMaze/BallonsTranslator/pull/1273) | Add a Japanese interface. | Japán kezelőfelület hozzáadása. |
| [#1439](https://github.com/dmMaze/BallonsTranslator/pull/1439) | Update the Korean translation for v1.5.28. | A koreai fordítás frissítése a v1.5.28 kiadáshoz. |
