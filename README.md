# private-legal-ai-hk

A private AI assistant for a Hong Kong law firm. It answers in English and Traditional Chinese from one client matter's files and from Hong Kong law, shows the exact quote behind every claim, and runs with the network off.

This is a working prototype with its test dataset and a four-page design note. It is not legal advice, and it holds no real client data.

## The problem

A law firm with 60 lawyers wants AI help but may not send client files to the cloud. The whole system has to fit on one server for HK$250,000. It must meet five requirements at the same time:

| | Requirement |
| --- | --- |
| R1 | Answers follow each team's house style, learned from its closed matters |
| R2 | A client can withdraw a matter within 15 minutes, together with everything learned from it. A lawyer who changes team loses access at once |
| R3 | Everything runs offline, within the budget, with six requests at the same time |
| R4 | Every section, case and clause can be checked against its source, and past answers can be audited |
| R5 | Scans, wrong dates, old drafts and hidden instructions in documents do not mislead it |

These pull against each other. A model trained on past matters gives good style, for example, but it cannot forget one client in 15 minutes.

## How it works

![Architecture: a question passes the access gate, search in one matter plus public law, the local model, the citation check and the gate again](docs/architecture.png)

- **One matter per request.** There is nothing to combine across clients.
- **No training on client files.** Style is kept as short notes under the matter's own key. Deleting the key removes the files, the index and the style together.
- **Code checks the citations, not another model.** The quote must be word for word in the source. Every case, section and amount in a claim must be there too.
- **The audit log keeps hashes, not client text.** It can still show which passages an answer used after the matter is erased.

The diagram shows the full design. The [design note](docs/design-note.pdf) has the reasons, the rejected options, the parts list (HK$204,606) and the memory and speed calculations.

## Try it in five minutes, without any model

You need Python 3.10 or newer, and `pdftotext` (part of Poppler) for the two PDFs.

```bash
git clone https://github.com/prachyabiswas/private-legal-ai-hk
cd private-legal-ai-hk/prototype
pip install cryptography numpy pytest

python3 -m pytest -q
python3 demo.py --dataset ../dataset --embedder hash --llm none
```

In this mode the demo only quotes the best matching sentence. The access rules, withdrawal, citation check and audit log are the real ones. The two scanned images are skipped, because reading them needs an OCR tool. Try these lines in order:

```
What is the current indemnity cap?
/as edward.tam M-2025-014
/move edward.tam dr
What is the current indemnity cap?
/as amy.wong M-2025-014
/revoke M-2025-014
What is the current indemnity cap?
/log
```

The first question gets a quote. After the move and after the withdrawal, the same question is refused.

To run it with real models, follow [`prototype/README.md`](prototype/README.md).

## What has been tested

| | Status |
| --- | --- |
| Automated tests | 44 of 44 pass on Python 3.10 to 3.13 |
| Access decisions | correct for all 176 test questions |
| Withdrawal of a matter | key, data and memory gone in under 0.01 seconds in the prototype |
| Answer quality, citation accuracy and speed with a real model | **not measured yet** |

The speed and memory figures in the design note are calculations, not measurements. The benchmark script that will measure them is ready: `dataset/tools/run_full_benchmark.py`.

## The dataset

**[hk-legal-ai-dataset-csv.zip](dataset/hk-legal-ai-dataset-csv.zip)** (8 MB) has everything as CSV files. The same files are in [`dataset/csv/`](dataset/csv), and [`dataset/README.md`](dataset/README.md) explains every column.

| File | Rows | One row is |
| --- | ---: | --- |
| `law_sections.csv` | 5,973 | a section, schedule paragraph or heading of a Hong Kong ordinance, in English or Chinese |
| `contracts.csv` | 510 | a full commercial contract |
| `matter_documents.csv` | 39 | a document in one of 7 fictional client matters |
| `questions.csv` | 176 | a test question, who asks it, and the expected result |
| `matters.csv` | 47 | a matter, its team and its conflicts |
| `lawyers.csv` | 70 | a lawyer and the matters he or she may open |
| `events.csv` | 4 | a change during the test: a lawyer moves team, or a client withdraws a matter |
| `access_tests.csv` | 3 | an access request that must be refused |
| `style_notes.csv` | 4 | a house-style note from a closed matter |

```python
import pandas as pd

questions = pd.read_csv("dataset/csv/questions.csv")
law = pd.read_csv("dataset/csv/law_sections.csv")

print(questions["type"].value_counts())
print(law[(law["chapter"] == "Cap. 71") & (law["location"] == "s. 7")][["language", "text"]])
```

Use Python or a database for `contracts.csv`. Excel cuts a cell at 32,767 characters, and 258 of the contracts are longer than that.

### What is real and what is fictional

| Part | Source |
| --- | --- |
| Hong Kong law | **Real.** Caps. 26, 32, 57, 71, 609, 622 and 623, from the government's bulk files on DATA.GOV.HK. The text was compared with those files on 23 December 2026 and matches in full |
| Contracts | **Real.** 510 US contracts in English, from the CUAD dataset |
| Matters, lawyers, questions, events, style notes | **Fictional.** Written for this project. Every name, amount and case number is invented |

The fictional documents include traps on purpose: instructions to the AI in plain text and in hidden white text, a file whose date is wrong, noisy scans, and old drafts that a newer draft has replaced.

### Check it

```bash
cd dataset
python3 tools/setup_timestamps.py        # once after cloning: gives one test file its wrong date back
python3 tools/check_dataset.py           # expected answers are in their source files, secrets stay in their own matter
python3 tools/export_csv.py --check      # the CSV files match the source files exactly
python3 tools/smoke_with_prototype.py    # access rules and search on every question, no model needed
```

## Layout

```
prototype/     the assistant, its demo and its tests
dataset/       the CSV files, the source files and the scripts that build and check them
docs/          the design note and the architecture picture
```

## Limits

- The checks prove that a quote is real, not that the answer reads the law correctly. A lawyer decides.
- The prototype keeps its keys in files and its users in memory. A real system needs sign-in, a database and a separate key device.
- There are no court judgments in the dataset, so real case citations are not tested. Questions about invented cases are.
- The contracts are American. They add volume and realistic drafting, not Hong Kong law.
- The Dispute Resolution team has one matter with four documents, fewer than the other teams.
- 10 of the 48 contract questions already show the answer in the contract's title. They test search, not reading.
- The law files are reformatted copies and not official. Only [Hong Kong e-Legislation](https://www.elegislation.gov.hk) has legal status.

## Licences and credit

- **Hong Kong law:** Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK. Copyright belongs to the Government of the Hong Kong Special Administrative Region.
- **Contracts:** Contract Understanding Atticus Dataset (CUAD), The Atticus Project, CC BY 4.0. Hendrycks, Burns, Chen and Ball, NeurIPS 2021.
- **Prototype, design note, fictional data and scripts:** Prachya Biswas. No licence has been chosen yet, so please ask before reusing them.

Keep [`NOTICE.md`](dataset/NOTICE.md) and [`LICENSES.md`](dataset/LICENSES.md) with any copy of the data.
