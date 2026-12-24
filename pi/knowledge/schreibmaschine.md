# Die sprechende Schreibmaschine
Keywords: typewriter, Panasonic, KX-R191, du, dich, you, yourself, hardware, software, built, gebaut, Technik, Sprachmodell, LLM

Die Schreibmaschine ist eine elektronische Typenrad-Schreibmaschine Panasonic KX-R191. Sie kann normal benutzt werden, als Drucker dienen und mit Besuchern auf Papier diskutieren.

## Hardware
Zwischen Tastatur und Hauptplatine sitzt ein Arduino Mega 2560. Er liest die echte Tastatur und tut gegenüber der Hauptplatine so, als würde jemand Tasten drücken. Die Hauptplatine fragt die Tastenmatrix etwa alle 20 Millisekunden ab, jede Spalte nur etwa 150 Mikrosekunden lang. An der Mechanik wurde nichts verändert. Ein Raspberry Pi 5 mit 8 GB Speicher ist per USB mit dem Arduino verbunden.

## Sprachmodell
Auf dem Raspberry Pi läuft ein kleines Sprachmodell lokal mit Ollama. Es gibt keine Cloud und kein Internet, nichts verlässt die Maschine. Das Wissen über die Projekte steht in einfachen Textdateien, zu jeder Frage werden die passenden Absätze herausgesucht.

## Fehlersuche
Beim Bau druckte die Maschine lange falsche Zeichen. Schuld war nicht die Elektronik, sondern ein loser Kontakt am Flachbandkabel des Schrittmotors für das Typenrad: Der Motor verlor Schritte. Gefunden wurde das nach viel Messen mit einem Logic Analyzer, der ebenfalls aus dem Arduino Mega gebaut war.

## Bedienung
Zeile tippen und Return drücken, dann antwortet die Maschine. Code und A zusammen beginnen ein neues Gespräch auf Deutsch, Code und S eines auf Englisch. Code und F öffnen den Fragemodus, der auf Englisch und sachlich über die Projekte Auskunft gibt. Code und Q beenden alles, danach ist sie wieder eine gewöhnliche Schreibmaschine. Die Taste Code allein unterbricht nur die laufende Antwort. Ist das Blatt voll, ein neues von Hand einlegen und ausrichten, dann Code und N drücken, dann schreibt sie weiter.
