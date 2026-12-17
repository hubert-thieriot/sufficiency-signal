# Sufficiency Signal

How Swiss politics argues about using less. Code from a Prototype Fund project, in progress.

Each step is a module you can run on its own:

| Module | Does | Status |
|---|---|---|
| `collect` | Reads parliament business from [OpenParlData.ch](https://openparldata.ch): items, their texts and their authors | Client in place |
| `filter` | Keeps texts that touch on using less: phrases plus closeness in meaning. Settings in `settings/sufficiency/` | First version |
| `people` | Authors from the parliament data; names in the text found with Stanza, matched to members of the parliament | First version |
| `arguments` | For each text: theme, for or against, the reason given, an exact quote | To do |
| `report` | Browsing page and charts | To do |

Results and data are not kept in this repository.

## Licence

Code: MIT ([LICENSE](LICENSE)). Word lists, example sentences and labels: CC BY 4.0.

Data from OpenParlData.ch is under CC BY 4.0. Credit: "Source: OpenParlData.ch".

## Install

```bash
pip install -e ".[filter,people,dev]"
pytest
```

The filter's meaning score uses Cohere `embed-v4.0` (set `COHERE_API_KEY`). Another
embedding model can be plugged in; it then needs its own calibration
(`sufficiency_signal.filter.calibrate`).

```python
from sufficiency_signal.filter import CohereEmbedder, Gate

gate = Gate.from_settings("settings/sufficiency", CohereEmbedder())
verdict = gate.judge(text, language="de", collection="cantonal")
```

## A topic is a folder of settings

`settings/sufficiency/` holds everything specific to the topic: the phrase lists
(`phrases/`), anchor sentences per language (`anchors/`), and the cut-offs and
calibration (`gate.yaml`). Another topic is another folder.
