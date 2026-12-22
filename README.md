# private-legal-ai-hk

A test dataset in English and Traditional Chinese for a private, offline legal assistant in a Hong Kong law firm. It tests whether the assistant can:

- quote the law and the client's documents exactly
- keep one client's matter away from lawyers who may not see it
- ignore instructions hidden in documents
- say that it does not know, instead of inventing a case or a clause

This repository holds the dataset. The assistant itself is not here yet.

## Download

**[hk-legal-ai-dataset-csv.zip](dataset/hk-legal-ai-dataset-csv.zip)** (8 MB) has everything as CSV files. The same files are in [`dataset/csv/`](dataset/csv).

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

Every column is explained in [`dataset/README.md`](dataset/README.md).

```python
import pandas as pd

questions = pd.read_csv("dataset/csv/questions.csv")
law = pd.read_csv("dataset/csv/law_sections.csv")

print(questions["type"].value_counts())
print(law[(law["chapter"] == "Cap. 71") & (law["location"] == "s. 7")][["language", "text"]])
```

Use Python or a database for `contracts.csv`. Excel cuts a cell at 32,767 characters, and 258 of the contracts are longer than that.

## What is real and what is fictional

| Part | Source |
| --- | --- |
| Hong Kong law | **Real.** Caps. 26, 32, 57, 71, 609, 622 and 623, from the government's bulk files on DATA.GOV.HK. The text was compared with those files on 23 December 2026 and matches in full |
| Contracts | **Real.** 510 US contracts in English, from the CUAD dataset |
| Matters, lawyers, questions, events, style notes | **Fictional.** Written for this project. Every name, amount and case number is invented |

The fictional documents include traps on purpose: instructions to the AI in plain text and in hidden white text, a file whose date is wrong, noisy scans, and old drafts that a newer draft has replaced.

## Layout

```
dataset/
  csv/                          the nine CSV files
  hk-legal-ai-dataset-csv.zip   the same files, zipped
  real/authority/               the law, one text file per ordinance and language
  real/cuad_contracts/          the contracts as text files
  synthetic/                    the fictional matters, with the original PDFs and scans
  tools/                        scripts that build and check the data
```

## Check it

You need Python 3 and `pdftotext` (part of Poppler), which reads the two PDFs.

```bash
cd dataset
python3 tools/setup_timestamps.py     # once after cloning: gives one test file its wrong date back
python3 tools/check_dataset.py        # expected answers are in their source files, secrets stay in their own matter
python3 tools/export_csv.py --check   # the CSV files match the source files exactly
```

## Limits

- There are no court judgments, so real case citations are not tested. Questions about invented cases are.
- The contracts are American. They add volume and realistic drafting, not Hong Kong law.
- The Dispute Resolution team has one matter with four documents, fewer than the other teams.
- 10 of the 48 contract questions already show the answer in the contract's title. They test search, not reading.
- The law files are reformatted copies and not official. Only [Hong Kong e-Legislation](https://www.elegislation.gov.hk) has legal status.

## Licences and credit

- **Hong Kong law:** Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK. Copyright belongs to the Government of the Hong Kong Special Administrative Region.
- **Contracts:** Contract Understanding Atticus Dataset (CUAD), The Atticus Project, CC BY 4.0. Hendrycks, Burns, Chen and Ball, NeurIPS 2021.
- **Fictional part and scripts:** Prachya Biswas. No licence has been chosen yet, so please ask before reusing them.

Keep [`NOTICE.md`](dataset/NOTICE.md) and [`LICENSES.md`](dataset/LICENSES.md) with any copy.
