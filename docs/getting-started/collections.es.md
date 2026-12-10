# Tus propios documentos

## Una carpeta { #a-directory }

Pásale una carpeta a `palimpsesto scan`. La recorre entera, por orden de
nombre, buscando los ficheros cuya extensión sabe leer, y se salta los
nombres que empiezan por punto.

```console
$ palimpsesto scan --jobs 0 --ext pdf --format jsonl --output reports.jsonl papers/
palimpsesto: papers/broken.pdf: cannot open PDF: Failed to load document (PDFium: Data format error).
palimpsesto: 27 documents in 23 s: 18 clean, 2 review, 5 flagged, 2 could not be scanned
```

- `--jobs 0` analiza un documento por procesador. Los informes salen en el
  mismo orden que uno a uno.
- `--ext pdf` deja fuera los demás formatos que haya en la carpeta.
- `--format jsonl` escribe un informe por línea según termina cada documento,
  así que el fichero se puede leer mientras el análisis sigue y conserva lo
  terminado si se interrumpe.
- Un fichero que no se puede leer se nombra en la salida de errores y aparece
  en el informe con el veredicto `error`, de modo que el informe da cuenta de
  todos los documentos.
- En una terminal, una línea de progreso dice cuántos van, cuánto falta y
  cuántos se han marcado.

Con la configuración por defecto, cuenta con uno o dos segundos por artículo y
procesador.

Para usar una lista de ficheros en lugar de una carpeta, pásala con `-T`:

```console
$ find /data -name '*.pdf' -newer last-run > todo.txt
$ palimpsesto scan -T todo.txt -f jsonl -o reports.jsonl
```

## Leer los resultados { #reading-the-results }

```console
$ jq -r 'select(.verdict == "flagged") | .source' reports.jsonl
$ jq -r 'select(.verdict == "error") | [.source, .error] | @tsv' reports.jsonl
$ jq -r '.verdict' reports.jsonl | sort | uniq -c
```

Los documentos `flagged` tienen texto oculto que parece una instrucción: ábrelos
primero. Los `review` tienen texto oculto que no lo parece, que en un conjunto
de artículos corrientes son unos pocos de cada cien, casi siempre etiquetas de
figuras y encabezados. Las [limitaciones](../limitations.md) explican qué no
descarta un veredicto `clean`.

## Medir el detector { #measuring-the-scanner }

Si sabes qué documentos llevan un prompt oculto, ponlos en `bad/` y el resto
en `good/`, y deja que `palimpsesto evaluate` cuente:

```console
$ palimpsesto evaluate --jobs 0 --jsonl results.jsonl my-corpus/
profile: standard
documents: 25   could not be scanned: 2
bad:  5/5 detected (something concealed reported), 5/5 flagged as instruction
good: 2/20 false alarms (something concealed reported), 0/20 flagged as instruction
time: median 2.49 s per document, 621 pages
```

Después enumera por nombre los documentos que se le escaparon, los detectados
pero no marcados y los avisos erróneos. Un `MANIFEST.jsonl` junto a `bad/` y
`good/`, con un `{"file": ..., "technique": ..., "language": ...}` por
documento, desglosa los recuentos por cada clave. La configuración funciona
como en `scan`, así que medir el efecto de un ajuste es una ejecución más con
`--config`.

Las cifras del [artículo](../about/paper.md) se midieron así.
