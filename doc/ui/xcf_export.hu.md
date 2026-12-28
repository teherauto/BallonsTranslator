# Réteges GIMP XCF-export

Az exporthoz helyben telepített GIMP 3.2 vagy újabb verzió szükséges, a hozzá tartozó
Python kötegelt feldolgozóval (`python-fu-eval`). Az elkészült fájlokban a képek,
szövegek és útvonalak be vannak ágyazva. A későbbi szerkesztéshez sem a projekt,
sem a BallonsTranslator, sem külön GIMP-bővítmény nem kell.

## Mentés

1. A bal felső mappaikon menüjében válaszd az **Aktuális oldal exportálása GIMP XCF-be…**
   vagy az **Összes oldal exportálása GIMP XCF-be…** lehetőséget.
2. Ha a program nem találja a GIMP-et, tallózd be a futtatható fájlját. Windows alatt
   a GIMP telepítési mappájában, a `bin` alatt keresd a `gimp-console-3.2.exe`
   vagy `gimp-3.2.exe` fájlt. Több telepítés esetén a `BT_GIMP_EXECUTABLE`
   környezeti változóban megadható a választott program teljes útvonala.
3. Egy oldalhoz fájlnevet, teljes projekthez szülőmappát válassz. A teljes export
   külön `XCF`, majd `XCF (2)` stb. mappákba kerül, oldalanként egy fájllal.
   A **Leállítás az oldal után** megtartja az addig elkészült fájlokat.
4. Archiválás előtt nyiss meg egy mintát a GIMP-ben, és ellenőrizd a betűtípusokat.
   A betűkészleteket az XCF nem helyettesíti: a használt fontokat a licencüknek
   megfelelően külön is őrizd meg.

## Eltérő betűtípusnevek

Az exportáló a projektben látható név mellett a Qt által kiválasztott változat
belső család-, stílus-, teljes és PostScript-nevét is keresi a GIMP-ben.
A szóközök, kötőjelek és aláhúzások eltéréseit csak egyértelmű találatnál
hagyja figyelmen kívül. Így például a `DejaVuSans-Bold` és a `DejaVu Sans Bold`
ugyanazt a változatot jelölheti. A GIMP továbbra is a saját nevét mutatja.

Ha a betűkészletet csak a BallonsTranslator látja, telepítsd a rendszerbe,
vagy add hozzá a GIMP betűkészletmappáihoz, majd ismételd meg az exportot.
Ha a pontos változat hiányzik, az exportáló másik változatot is választhat
ugyanabból a családból. Ha a család sem azonosítható, a program jelzi a helyettesítést.

## Rétegek és szerkesztés

- **Fordítás:** minden nem üres szövegdoboz külön GIMP-szövegréteg.
  A Szöveg eszközzel átírható. A vízszintes sorvégek rögzítettek, a buborék
  átméretezése nem tördeli újra automatikusan a GIMP-szöveget.
- **Szövegminta (rejtett):** a szöveg eredeti látványa átlátszó raszterrétegen.
  Az összehasonlításhoz kapcsold ki a Fordítás csoportot és be a Szövegmintát.
  A szövegforgatást a szerkeszthetőség megőrzése érdekében csak a mintára
  alkalmazzuk, a szög a szövegréteg nevében is szerepel. A speciális effektek,
  karakterenkénti formázás, betűhelyettesítés és térközök eltérhetnek.
- **Szövegbuborékok:** buborékonként egy vektorréteg és egy névvel azonosítható
  útvonal. Az Útvonalak panelen válaszd ki az útvonalat, majd az Útvonalak
  eszközzel mozgasd a csomópontokat. A farok a körvonal része. Ha a GIMP
  raszterizált állapotot jelez, a réteg helyi menüjében használd a
  „Revert Rasterize” műveletet. A szöveg és a buborék külön mozgatható.
- **Rajzolt objektumok:** az aktuális oldal élő ecsetvonásai és alakzatai külön
  képrétegek. A Radír rétegek kikapcsolásával ismét láthatóvá válik a törölt
  rajzrész. A korábban már háttérbe olvasztott rajzok eredeti objektumhatárai
  elvesztek; a maszkon kívüli eltérések külön képrétegre kerülnek RGB-oldalakon.
- **Törlőmaszkok:** az eredeti szürkeárnyalatos maszk rejtett másolata.
- **Retusálás:** a javított háttér és szerkeszthető rétegmaszkja. A munkamaszk
  a nem nulla értékeket fehérnek veszi, hogy a már összedolgozott élek ne
  keveredjenek kétszer. Átlátszó képnél a munkamaszk és az eredeti kép ki van
  kapcsolva, így megmarad a javított kép saját alfacsatornája.
- **Eredeti kép:** az érintetlen forrás külön rétegen.

Az export egyirányú. A GIMP-ben végzett módosításokat nem olvassa vissza a
BallonsTranslator. A vektorrétegekről lásd a [GIMP 3.2 kiadási megjegyzéseit](https://www.gimp.org/release-notes/gimp-3.2.html)
és a [GIMP vektorréteg API-ját](https://developer.gimp.org/api/3.0/libgimp/ctor.VectorLayer.new.html).

Fejlesztői ellenőrzés: `BT_TEST_GIMP=1 python -m pytest tests/test_xcf_export.py`.
Az integrációs teszt külön GIMP-folyamatban újranyitja az elkészült fájlokat,
majd szöveget és útvonalat módosít bennük.
