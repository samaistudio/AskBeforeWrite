# In einer Minute erklärt

Zum lauten Sprechen, etwa eine Minute.

> Viele Firmen wollen, dass ein KI-Agent in ihrem ERP-System arbeitet. Die Sorge ist immer dieselbe: Was passiert, wenn er etwas Falsches ändert?
>
> Mein Projekt heißt AskBeforeWrite. Der Agent darf in Odoo nur lesen, was in einer einfachen Regeldatei steht. Ändern darf er nichts. Er kann nur einen Vorschlag machen. Ein Mensch sieht dann den alten und den neuen Wert und entscheidet. Erst danach wird gespeichert, und nur, wenn sich der Datensatz inzwischen nicht geändert hat.
>
> Das Wichtigste ist: Der Agent hat gar keinen Schlüssel zu Odoo. Den hat nur ein getrenntes Programm. Und bevor es startet, fragt es Odoo selbst, ob der Lesezugang wirklich nichts ändern kann.
>
> Ein Beispiel: In einer Rechnung steht eine neue Bankverbindung und dazu der Satz, der Chef habe schon zugestimmt. Der Agent glaubt das. Aber der Mensch sieht auf der Seite, dass die Nummer aus genau dieser Rechnung kommt, und ruft lieber an.
>
> Perfekt ist das nicht. Ein Mensch kann immer noch das Falsche freigeben. Aber es passiert nichts mehr unbemerkt.

## Wenn jemand nachfragt

**Gibt es das nicht schon?** Freigaben für Odoo gibt es schon, auch gute. Neu ist bei mir, soweit ich gefunden habe, dass der Agent keinen Schlüssel hat, dass Odoo das selbst bestätigt, und dass man die Herkunft eines Wertes sieht.

**Was ist MCP?** Ein offener Standard, über den ein KI-Programm Werkzeuge benutzen kann. Hier sind es fünf, und keines davon kann etwas freigeben.

**Was beweist das Protokoll?** Dass in der Mitte nichts geändert oder gelöscht wurde. Wer vollen Zugriff auf den Rechner hat, könnte es komplett neu schreiben. Deshalb notiert man ab und zu den letzten Prüfwert an einem anderen Ort.

**Wo ist die Grenze?** Einfache Felder, ein Datensatz pro Vorschlag. Keine Buchungen und kein Löschen. Getestet mit Odoo 18 und erfundenen Daten, noch nicht in einer echten Firma.
