# Primeros pasos

palimpsesto lee un documento como lo hace un modelo de lenguaje, cada carácter,
y después comprueba qué vería una persona que abriera el mismo fichero. Lo que
leería el modelo y no la persona se notifica: dónde está, cómo está escondido y
si parece una instrucción.

Es un paquete de Python con línea de órdenes. Nada sale de tu máquina: no hay
servicio al que llamar y, con la configuración por defecto, ningún modelo que
descargar.

<div class="grid cards" markdown>

-   **[Instalación](installation.md)**

    `pip install palimpsesto-scan`, y los extras opcionales para OCR y un
    clasificador.

-   **[Inicio rápido](quickstart.md)**

    Analiza un fichero, lee el informe y haz lo mismo desde Python.

-   **[Tus propios documentos](collections.md)**

    Analiza una carpeta de miles de PDF y mide el detector con documentos
    cuya respuesta conoces.

-   **[Cómo funciona](../how-it-works.md)**

    Por qué busca lo oculto antes que los prompts, y cómo decide que un
    texto está oculto.

</div>

## Tres formas de usarlo

| | Para | Empieza por |
| --- | --- | --- |
| Línea de órdenes | Un revisor, un editor, un trabajo de CI, una carpeta de envíos | [`palimpsesto scan`](../cli.md#scan) |
| Python | Una plataforma que recibe documentos y quiere un veredicto | [`Scanner`](../reference/scanning.md) |
| Servicio HTTP | Programas que no están en Python, o que no deben ejecutar un renderizador de PDF | [`palimpsesto serve`](../integration.md#http-service) |

Las tres dan el mismo [informe](../reports.md).

!!! note "Idioma"
    La guía, la referencia de la línea de órdenes y la de la API están en
    inglés.
