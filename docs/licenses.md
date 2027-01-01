# Licenses of what the image contains

RagItUp itself has the [MIT license](../LICENSE) ([0063](decisions/0063-mit-license.md)). None of the parts below prevents that, because the app uses them without changing them.

## Models

| Model | Used for | License |
| --- | --- | --- |
| [Docling layout model "heron"](https://huggingface.co/docling-project/docling-layout-heron) | Finding headings, tables and columns on a page | Apache 2.0 |
| [Docling TableFormer](https://huggingface.co/docling-project/docling-models) | Reading tables | CDLA Permissive 2.0 |
| [PP-OCR of PaddlePaddle](https://github.com/PaddlePaddle/PaddleOCR), converted by [RapidOCR](https://github.com/RapidAI/RapidOCR) | Reading scans and pictures | Apache 2.0 |

## Python packages

Almost all have the MIT, BSD, Apache 2.0 or a similar license, which only asks to keep the license text. It is in the image, in the folder of each package. These ask for more:

| Package | License | What it means here |
| --- | --- | --- |
| psycopg, psycopg-binary, psycopg-pool | LGPL 3.0 | People must be able to replace the package with their own version. In the image it is a separate folder, so they can |
| certifi, tqdm | MPL 2.0 | Changes to their own files must be published. There are none |

This prints the license of every package:

```bash
docker compose run --rm --no-deps app python -c "
from importlib.metadata import distributions
for item in distributions():
    data = item.metadata
    known = [text for text in data.get_all('Classifier') or [] if text.startswith('License')]
    print(data['Name'], '|', data.get('License-Expression') or known or data.get('License'))"
```

## Programs and fonts of Debian

The image starts from `python:3.12-slim`, which is Debian 13. The licenses of its packages are in `/usr/share/doc`. Added to it are the Liberation fonts (SIL Open Font License 1.1), which stand in for Arial, Times New Roman and Courier New when a PDF is read.

## Pages of the dashboard

- **htmx:** Zero-Clause BSD
- **PDF.js:** Apache 2.0. Its decoders for scans and its two symbol fonts have BSD licenses. The texts are in `src/ragitup/static/pdfjs`
- **Fonts Inter and Source Serif 4:** SIL Open Font License 1.1. The texts are beside the fonts in `src/ragitup/static/fonts`

## Other containers

Docker downloads these from their makers. They are not part of the image.

| Container | License |
| --- | --- |
| Qdrant | Apache 2.0 |
| SeaweedFS | Apache 2.0 |
| PostgreSQL | PostgreSQL License |
