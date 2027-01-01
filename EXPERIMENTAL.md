# BallonsTranslator · experimental

[English](#english) · [Magyar](#magyar) · [21 pull requests / 21 átvett PR](#pr)

## English

**Baseline:** [upstream v1.5.28](https://github.com/dmMaze/BallonsTranslator/commit/116e188f8bf262fabba8f2b3fc86e490c31f29f7). The fork's [dev snapshot](https://github.com/teherauto/BallonsTranslator/compare/116e188f8bf262fabba8f2b3fc86e490c31f29f7...e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19) already included optional per-character Stroke outlines, including distorted glyph layouts, and uppercase, lowercase and sentence case buttons. The [experimental changes](https://github.com/teherauto/BallonsTranslator/compare/e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19...experimental) add the features below and the [21 community contributions](#pr).

### Check source and translation

1. Open **Settings → General → Spell Checker**, enable checking and accept the optional `chunspell` installation if prompted. Tick each language to download its dictionary. Checking works offline after installation.
2. Under **F5 → Translation**, choose the source and target languages. Each editor follows its own language. Without a matching enabled dictionary, the field is left unchecked.
3. For multilingual dialogue, right-click the field and choose **Spell check language**. The override is saved with that block and field only. **Follow F5** restores automatic selection.

Korean uses the [LibreOffice Hunspell dictionary](https://github.com/LibreOffice/dictionaries/tree/master/ko_KR). For Japanese, simplified Chinese and traditional Chinese, the app builds local Hunspell files from [MeCab IPADIC](https://github.com/taku910/mecab/tree/master/mecab-ipadic), [Jieba](https://github.com/fxsjy/jieba) and [Jieba-TW](https://github.com/APCLab/jieba-tw), respectively. It splits unspaced text into dictionary entries. A wrong character that still forms a valid word can go unnoticed, and names or sound effects may be flagged. This is not a grammar checker.

### Read manga left to right

Press **F5** and choose **Mirror pages (read left to right)**. A fresh run applies to the selected range, Continue to unfinished pages, and Render to the entire project. The default keeps each page's current setting. Select **Use original orientation** to reset the processed pages.

The **Mirror** switch beside the bottom sliders toggles just the current page. Save to retain the setting. Artwork, masks, drawings and bubbles flip horizontally. A translation in the upper right moves to the upper left without reversing the letters. The result image and XCF follow this setting. Source files, OCR input and page order stay unchanged. Lettering baked into the artwork flips with the picture.

### Draw and edit speech bubbles

- **Shape Fill:** choose an ellipse, rectangle, thought or shout bubble. Drag to create it, then move or resize it later. The project stores the editable geometry for each page.
- **Tails:** adjust the tip, width, length, angle and bend. Pin the tips while moving the body, add more tails or switch an individual tail to lightning without redrawing the bubble.
- **Corners:** hold **Ctrl** and drag a corner of a rectangular bubble to move it on its own, so it can follow a slanted panel or caption box.
- **Connected bubbles:** drop an orange tail tip inside another bubble to join them. A chain shares the outline and fill of its earliest drawn member, on the page and in the XCF export; each bubble keeps its own text. Drag the tip out to disconnect.
- **Text:** create a text box inside the bubble or link an existing one. Move them together and fit the text to the body, excluding the tails. Save reusable presets under My Styles and apply one from the **Load style** list. Presets keep the shape of dragged corners.
- **Paint preview:** use the separate translation opacity slider to position bubbles around translated text. It affects the preview, not the exported text.

### Archive pages in GIMP

From the folder menu, export the current page or all pages. Batch export creates one XCF per page in a new folder. You need a local **GIMP 3.2+** installation with Python batch support to create the files. You can then edit them without BallonsTranslator.

- **Layers:** translations are editable text layers. Bubbles have vector paths. Drawings, erasures, retouching and masks are grouped separately where the project retains them. The original image is kept.
- **Fonts:** the exporter checks the selected face's family, style, full and PostScript names. It tolerates unambiguous spacing, hyphen and underscore differences. Fonts are not embedded. Keep licensed copies and make them available to GIMP.
- **Limits:** this is a one-way export. The bubble and text are not linked in GIMP. Editable text is unrotated, with the angle in the layer name. A hidden image preserves the rendered translation, including rotation and effects. Previously flattened strokes cannot be separated reliably.

### Recognise the original font

Select one or more text boxes and choose **Recognise Font** from the canvas menu, or use **Tools** for the selection or the whole document. The lettering on the source page is compared with your installed and custom fonts, using the OCR text. Font, size, weight, italic, letter and line spacing, alignment and colour are applied to the box, which is resized around its centre to fit the translation at that size. A text style is added for each newly found font family; existing styles stay unchanged.

- Fonts excluded under **Font Exclusion** and fonts without the Latin characters of the source text are not proposed. Missing accented letters do not rule a font out; the summary lists them. Vertical text is skipped.
- Boxes on the same page with matching source glyphs at the same size share a font search. The program measures colour and alignment separately. It tries successful families first on subsequent searches in the same run.
- Weak matches leave the existing formatting intact and are listed in the summary. Short captions, effects and noisy artwork can still mislead the matcher.
- Mixed formatting inside a box becomes one style. There is no undo. Other pages' result images are updated when you render them again: press **F5**, choose **Render** and tick **Render without update text style**.

**Large font folders.** Choose **Tools → Index Font Library...** and pick the folder. Every OTF, TTF and TTC file in it, its subfolders and the system font folders is indexed once; fonts are not loaded into the program. Recognition then shortlists faces from the index, compares them in detail, and copies only a winner into `fonts/recognised` (unless a family of that name is already installed). Index the folder again after adding fonts; unchanged files are skipped, and a cancelled run resumes. The index takes roughly 17 MB per 1,000 faces in `config/font_index`. **Font Candidates...** offers up to five alternatives for boxes recognised in the current session. **Stop Using Font Library** returns to installed fonts only. GIMP needs a copied font installed in the operating system.

### Editing and reliability

At zero glyph slant, horizontal text now accounts for ink extending beyond the usual bounds so accents are not clipped. Lasso boundaries remain in effect when editing detected regions. Drawing controls and saved settings were adjusted for the combined tools. Hungarian labels and regression tests cover the new workflows, including an optional GIMP reopen-and-edit test.

**Faster page switching.** Saved text is now laid out once per box instead of after every formatting step. On a 96-page test project, switching pages with saving dropped from about 550 ms to about 260 ms; without saving the gain is smaller. Times depend on the computer and project. A vertical box with ruby text that is too small for its content may auto-enlarge to a slightly different width than before.

**Safer saving.** Images are written to a temporary file first, so an interrupted save keeps the previous file. Changing the extension no longer alters a folder name containing the same text, for images or exported text styles. A failed project save reports the file path and the cause instead of dumping the whole project.

## Magyar

**Kiindulópont:** az [eredeti v1.5.28 kiadás](https://github.com/dmMaze/BallonsTranslator/commit/116e188f8bf262fabba8f2b3fc86e490c31f29f7). A fork [dev ágán](https://github.com/teherauto/BallonsTranslator/compare/116e188f8bf262fabba8f2b3fc86e490c31f29f7...e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19) már elérhető volt a karakterenkénti körvonal torzított betűknél is, valamint a nagybetűs, kisbetűs és mondatkezdő nagybetűs átalakítás. Az [experimental ág](https://github.com/teherauto/BallonsTranslator/compare/e71e0af882cf1db84e9f9fcfd13e9fb74f8f4b19...experimental) ezen felül az alábbi fejlesztéseket és [21 közösségi PR](#pr) módosításait tartalmazza.

### Az eredeti és a fordítás helyesírás-ellenőrzése

1. A **Beállítások → Általános → Helyesírás ellenőrzés** részen kapcsold be az ellenőrzést. Ha a program felajánlja, telepítsd a `chunspell` csomagot. Pipáld ki a kívánt nyelveket a szótárak letöltéséhez. Utána az ellenőrzés internet nélkül is működik.
2. Az **F5 → Fordítás** résznél állítsd be a forrás- és célnyelvet. Az Eredeti és a Fordítás mező külön követi a két beállítást. Ha nincs hozzá bekapcsolt szótár, a program kihagyja az adott mezőt.
3. Többnyelvű párbeszédnél kattints jobb gombbal a mezőbe, és válaszd a **Helyesírás-ellenőrzés nyelve** menüt. A projekt csak az adott blokk adott mezőjéhez menti a választást. Az **Alapértelmezett követése (F5)** visszaállítja az automatikus nyelvválasztást.

A koreai ellenőrzés a [LibreOffice Hunspell-szótárát](https://github.com/LibreOffice/dictionaries/tree/master/ko_KR) használja. A japánhoz a [MeCab IPADIC](https://github.com/taku910/mecab/tree/master/mecab-ipadic), az egyszerűsített kínaihoz a [Jieba](https://github.com/fxsjy/jieba), a hagyományos kínaihoz a [Jieba-TW](https://github.com/APCLab/jieba-tw) szóanyagából készül helyben Hunspell-szótár. A program a szóköz nélküli szöveget szótári elemekre bontja. Ha egy téves karakterrel is értelmes szó jön ki, a hiba rejtve maradhat, míg neveket vagy hangutánzó szavakat tévesen aláhúzhat. Az ellenőrzés a nyelvtant nem vizsgálja.

### Manga olvasása balról jobbra

Az **F5** ablakában válaszd a **Tükrözés (balról jobbra olvasás)** lehetőséget. Új futtatásnál a kijelölt oldaltartományra, folytatásnál a befejezetlen oldalakra, rendereléskor a teljes projektre vonatkozik. Alapból megmarad az egyes oldalak beállítása. Az **Eredeti tájolás visszaállítása** kikapcsolja a tükrözést a feldolgozott oldalakon.

Az alsó csúszkák melletti **Tükrözés** kapcsoló csak az aktuális oldalra hat. A beállítást a projekt mentése őrzi meg. A rajz, a maszkok, a rajzolt alakzatok és a buborékok vízszintesen tükröződnek. A jobb felső fordítás bal felülre kerül, de a betűk nem fordulnak meg. A mentett eredménykép és az XCF is ezt követi. A forrásfájlok, az OCR bemenete és az oldalsorrend nem változik. A képbe rajzolt feliratok a rajzzal együtt tükröződnek.

### Szövegbuborékok rajzolása és szerkesztése

- **Alakzat rajzolása:** válassz elliptikus, téglalap alakú, gondolat- vagy kiabálásbuborékot. Húzással rajzolhatod meg, később pedig áthelyezheted és átméretezheted. A projekt oldalanként tárolja a szerkeszthető alakzatokat.
- **Farkak:** állítható a csúcs helye, a szélesség, a hossz, a szög és a görbület. A csúcsok a buboréktest mozgatásakor rögzíthetők. Több farok is hozzáadható, és bármelyik külön villám alakúra váltható.
- **Sarkok:** a **Ctrl** nyomva tartásával a téglalap alakú buborék sarkai külön húzhatók, így a buborék ferde panelhez vagy feliratdobozhoz igazítható.
- **Összekötött buborékok:** ha a farok narancssárga végpontját egy másik buborékba húzod, a kettő összekapcsolódik. A lánc a legkorábban rajzolt tagjának körvonalát és kitöltését kapja az oldalon és az XCF-exportban is, a szöveg viszont buborékonként külön marad. A végpont kihúzásával bontható.
- **Szöveg:** létrehozhatsz új szövegdobozt a buborékon belül, vagy hozzárendelhetsz egy meglévőt. Együtt mozgathatod őket, a szöveget pedig a buboréktesthez tördelheted. A farkak nem számítanak bele a szövegterületbe. A saját stílusok elmenthetők, és a **Stílus betöltése** listából alkalmazhatók. Az elmozgatott sarkok alakját is megőrzik.
- **Rajzolási előnézet:** a fordítás átlátszóságát külön csúszkával állíthatod, így a szöveg köré rajzolhatod a buborékot. Ez nem módosítja az exportált szöveg átlátszóságát.

### Archiválás GIMP-ben

A mappaikon menüjéből az aktuális oldalt vagy a teljes projektet exportálhatod. A kötegelt export új mappában, oldalanként külön XCF-fájlt készít. Ehhez helyben telepített **GIMP 3.2+** és annak Python-támogatása szükséges. Az elkészült fájlok a BallonsTranslator nélkül is szerkeszthetők.

- **Rétegek:** a fordítás szerkeszthető szövegrétegekre kerül, a buborékokhoz vektoros útvonalak tartoznak. A rajzok, radírozások, retusálások és maszkok külön csoportokba kerülnek, amennyiben a projekt még külön tárolja őket. Az eredeti kép is megmarad.
- **Betűtípusok:** az exportáló a családnév, a stílus, a teljes név és a PostScript-név alapján keres. Egyértelmű találatnál a szóköz, kötőjel és aláhúzás eltéréseit is kezeli. A betűkészletek nem ágyazódnak be, ezért a licencüknek megfelelően őrizd meg és tedd őket elérhetővé a GIMP számára.
- **Korlátok:** az export egyirányú. A buborék és a szöveg kapcsolata nem él tovább a GIMP-ben. A szerkeszthető szöveg forgatás nélkül kerül át, a szög a réteg nevében szerepel. A forgatást és az effektusokat rejtett képréteg őrzi. A korábban összeolvasztott ecsetvonások nem választhatók szét megbízhatóan. [Részletes XCF-útmutató](doc/ui/xcf_export.hu.md)

### Eredeti betűtípus felismerése

Jelölj ki egy vagy több szövegdobozt, és válaszd a vászon helyi menüjében a **Betűtípus felismerése** pontot, vagy az **Eszközök** menüből indítsd a kijelölésre vagy a teljes dokumentumra. A program a forrásoldal feliratát a telepített és egyéni betűtípusokkal veti össze az OCR szövege alapján. A doboz megkapja a betűtípust, méretet, vastagságot, döntést, betű- és sorközt, igazítást és színt, majd a közepe körül átméreteződik, hogy a fordítás ezzel a mérettel elférjen benne. Minden újonnan talált betűcsaládhoz új szövegstílus készül, a meglévők nem változnak.

- A **Betűtípus kizárás** listáján szereplő és a forrásszöveg latin betűit nem tartalmazó betűtípusok nem jönnek szóba. A hiányzó ékezetes betűk miatt egy betűtípus nem esik ki; az összegzés felsorolja őket. A függőleges szöveg kimarad.
- Az egy oldalon ismétlődő, azonos méretű és alakú betűk alapján a program közösen keres betűtípust a hasonló dobozokhoz. A színt és az igazítást külön méri. Ugyanazon futtatás alatt a következő kereséseknél a már bevált betűcsaládokkal kezd.
- Gyenge találatnál megmarad a korábbi formázás, és az összegzés jelzi az érintett oldalakat. Rövid feliratoknál, hangutánzó szavaknál és zsúfolt háttérnél előfordulhat téves felismerés.
- A dobozon belüli vegyes formázás egységes lesz. Visszavonás nincs. A többi oldal eredményképe az újrarendereléskor frissül: **F5**, **Render**, a **Renderelés szövegstílus frissítése nélkül** bejelölésével.

**Nagy betűtípuskönyvtár.** Az **Eszközök → Betűtípuskönyvtár indexelése...** pontban válaszd ki a mappát. A program egyszer indexeli a mappában, az almappáiban és a rendszer betűtípusmappáiban lévő OTF, TTF és TTC fájlokat, de nem tölti be őket. Felismeréskor az index alapján szűkít, a jelölteket részletesen összeveti, és csak a nyertest másolja a `fonts/recognised` mappába (ha azonos nevű család már telepítve van, azt használja). Új betűtípusok után indexeld újra a mappát: a változatlan fájlok kimaradnak, a megszakított indexelés folytatódik. Az index 1000 betűtípusonként nagyjából 17 MB a `config/font_index` mappában. A **Betűtípus-jelöltek...** pont az aktuális munkamenetben felismert dobozokhoz legfeljebb öt lehetőséget kínál. A **Betűtípuskönyvtár mellőzése** visszaáll a telepített betűtípusokra. A GIMP-hez a bemásolt betűtípust a rendszerbe is telepíteni kell.

### Szerkesztés és megbízhatóság

A vízszintes szövegdoboz 0°-os karakterdőlésnél is figyelembe veszi a betűk tényleges helyigényét, így az ékezetek nem vágódnak le. A felismert területek szerkesztésekor megmarad a lasszó határa. Az egyesített rajzeszközök vezérlői és mentett beállításai is javultak. Az új funkciókhoz magyar feliratok és automatizált tesztek készültek, köztük egy külön bekapcsolható GIMP-es visszanyitási és szerkesztési próba.

**Gyorsabb oldalváltás.** A mentett szöveget a program dobozonként már csak egyszer tördeli, nem minden formázási lépés után. Egy 96 oldalas próbaprojekten a mentéssel járó oldalváltás kb. 550 ms-ról kb. 260 ms-ra csökkent, mentés nélkül a nyereség kisebb. Az idők géptől és projekttől függnek. Ha egy rubyt tartalmazó függőleges dobozba nem fér be a szöveg, az automatikus megnövelés a korábbitól kissé eltérő szélességet adhat.

**Biztonságosabb mentés.** A képek előbb ideiglenes fájlba kerülnek, így megszakított mentésnél megmarad a korábbi fájl. A kiterjesztés cseréje már nem módosítja az azonos karaktersort tartalmazó mappanevet sem a képeknél, sem a szövegstílusok exportálásakor. Sikertelen projektmentéskor a hibaüzenet a teljes projekt tartalma helyett a fájl útvonalát és az okot írja ki.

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
