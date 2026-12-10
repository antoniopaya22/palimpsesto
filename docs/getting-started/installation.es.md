# Instalación

palimpsesto necesita Python 3.11 o posterior. El paquete se llama
`palimpsesto-scan`; instala la orden `palimpsesto` y el módulo `palimpsesto`.

=== "pip"

    ```console
    $ pip install palimpsesto-scan
    ```

=== "pipx (solo la orden)"

    ```console
    $ pipx install palimpsesto-scan
    ```

=== "uv"

    ```console
    $ uv tool install palimpsesto-scan     # la orden
    $ uv add palimpsesto-scan              # como dependencia de tu proyecto
    ```

=== "Desde el repositorio"

    ```console
    $ pip install "palimpsesto-scan @ git+https://github.com/antoniopaya22/palimpsesto"
    ```

Compruébalo:

```console
$ palimpsesto --version
palimpsesto 0.1.0
```

Las únicas dependencias son [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)
y NumPy. Las dos se distribuyen ya compiladas.

## Etapas opcionales

Dos extras activan etapas que el perfil por defecto no necesita.

| Extra | Añade | Necesita además |
| --- | --- | --- |
| `ocr` | Leer la página dibujada con Tesseract, para detectar fuentes que muestran un texto y codifican otro, y texto dibujado como imagen. | Tesseract: `apt install tesseract-ocr`, `brew install tesseract` o el [instalador de Windows](https://github.com/UB-Mannheim/tesseract/wiki), con los paquetes de los idiomas que analices. |
| `classifier` | Un modelo multilingüe pequeño que juzga si el texto oculto es una instrucción, para redacciones que las reglas no conocen. | `transformers` y `torch`, que instala el extra; el modelo se descarga la primera vez. |

```console
$ pip install "palimpsesto-scan[ocr]"
$ pip install "palimpsesto-scan[classifier]"
$ pip install "palimpsesto-scan[ocr,classifier]"
```

Después se activan con `--ocr`, `--detector classifier` o el perfil
`thorough`; ver [configuración](../configuration.md).

## Para desarrollo

```console
$ git clone https://github.com/antoniopaya22/palimpsesto
$ cd palimpsesto
$ pip install -e ".[dev]"
$ pytest
```

Los tests no necesitan nada más que el extra `dev`: los documentos de prueba
se construyen en código, y las etapas de OCR y clasificador se prueban con
sustitutos.
