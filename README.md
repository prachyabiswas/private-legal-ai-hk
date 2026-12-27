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

![Architecture in four parts: prepare the files, answer a question in ten steps, forget a client, move a lawyer to another team](docs/architecture.png)

- **One matter per request.** There is nothing to add up across clients. A question about the whole firm, all clients or other matters is refused before the search.
- **No training on client files.** Style is kept as short notes and habits under the key of each closed matter. Deleting the key removes the files, the index and the style together.
- **Nothing in a practice pack comes from one client alone.** Code, not the model, counts the habits of a team: headings, bilingual terms, words for the parties, and forms of dates and amounts. A habit counts only if closed matters of two clients show it.
- **Code checks the citations, not another model.** The quote must be word for word in the source, except for capital letters, and the lawyer always sees the words of the source. Every amount, date and time limit in a claim must be inside that quote, and every law, case and clause it names must belong to that source.
- **Who wrote a paper decides what it proves.** What the other side writes is shown as "The other side says", and only a signed or confirmed paper is shown as binding.
- **Invisible text is set aside.** White or tiny type in a PDF never reaches the model, and the lawyer gets a warning.
- **The sources come first.** The lawyer sees the papers and laws before the model starts to write, and the log keeps a record of that.
- **A lawyer who changes sides stays out.** The gate remembers every matter that a lawyer has ever opened, so a move to another team does not open the opposing side's file.

The [design note](docs/design-note.pdf) (four pages) has the reasons, the rejected options, the parts list (HK$220,396) and the memory and speed calculations.

### What works today

| Part | In the prototype |
| --- | --- |
| Access | Checked before the search, before the sources are shown, before the model starts and before the answer is shown. The access of each lawyer and every matter that he or she ever opened are saved and are still there after a restart |
| Change of team | Ends the session at once and withholds an answer that is being written. Nothing of the old team is in the next prompt, and no style note from a matter against an old one |
| A conflict found later | Closes both matters at once to every lawyer who has opened both, until the risk partner gives one back |
| Withdrawal | One key per matter. The files, the index, the style notes and the sealed questions go with it. Every file is then searched for leftovers, and a deletion certificate is written. The matter stays closed for good, also after a restart |
| Backups | Each withdrawal makes a new master key, so older backups do not open. A new backup is made at once |
| Model server | After a withdrawal the model is unloaded and loaded again, because the server keeps the last prompts in its memory. With Ollama on a laptop, the whole withdrawal took 11 and 14 seconds |
| Practice pack | The code reads each closed matter once and keeps only its habits, encrypted. It makes the pack again at every start and after every withdrawal, and never writes it to the disk. After a withdrawal the pack is the same, byte for byte, as one made without that matter. A new item waits until the partner approves it with `/pack approve` |
| Citations | Exact quote, values, laws, cases and clauses checked by code. If a claim fails, the model gets one chance to correct it, and the same check runs again |
| Version list | Number, date, author and status of each paper. In the demo, `/papers` shows it |
| Audit | A signed log without client text. It gives the document number, clause, date and a keyed fingerprint of each passage, also after a withdrawal. Only the risk partner and the partner of the team can open a record. After a restart the program notices if the log was cut, changed or deleted |
| Quarantine | Invisible text set aside. Scans are read on this computer with RapidOCR, in memory only, and marked at each source. A paper or a page that cannot be read stays in the version list as NOT READ, and every answer says so |

### What is simpler than in the design

| Design | Prototype |
| --- | --- |
| Practice packs with headings that shape the fixed jobs | The packs are there. The model gets the terms and the words for the parties, and the headings wait for the fixed jobs |
| Qwen3.8-27B on vLLM | A small model on Ollama, Qwen3.5 4B unless you choose another |
| Master key in a key device | Master key in its own folder on disk |
| HR list and sign-in | Demo commands. Anyone at the keyboard can sign in as anyone |

### What is only in the design

The fixed jobs, page images beside a quote, overnight jobs and the events table. Clauses that name each other are already linked. The links from a letter to a clause are kept, and wait for the fixed jobs.

## Try it in five minutes, without any model

You need Python 3.10 or newer.

```bash
git clone https://github.com/prachyabiswas/private-legal-ai-hk
cd private-legal-ai-hk/prototype
pip install cryptography numpy pytest pdfplumber

python3 -m pytest -q
python3 demo.py --dataset ../dataset --embedder hash --llm none --fresh
```

`--fresh` starts from zero. It deletes the demo's own three folders in your home folder: `legal-ai-demo`, `legal-ai-keys` and `legal-ai-backup`. Leave it out, and the demo goes on where it ended.

In this mode the demo only quotes the best matching clause or sentence. The access rules, withdrawal, citation check and audit log are the real ones. The three scans are listed as NOT READ, because reading them needs an OCR tool. Install `rapidocr` and `onnxruntime`, and the next start reads them by itself, also with the network off. Try these lines in order:

```
What is the current indemnity cap?
/papers
/as edward.tam M-2025-014
/during /move edward.tam dr | What is the current indemnity cap?
/as edward.tam M-2025-014
What is the current indemnity cap?
/grant edward.tam M-2025-021
/as amy.wong M-2025-014
/conflict M-2025-014 M-2025-033
What is the current indemnity cap?
/as risk.partner
/decide amy.wong M-2025-014
/as amy.wong M-2025-014
/revoke M-2025-014
What is the current indemnity cap?
/as partner.ma
/log
```

The first question shows its sources and then a quote. `/papers` shows who wrote each paper and whether it binds. `/during` moves the lawyer while his answer is being written, so the answer is withheld. After the move, after the new conflict and after the withdrawal, the same question is refused. The grant is refused too, because M-2025-021 conflicts with his old matter. `/revoke` prints the deletion certificate. `/log` shows a partner only the records of the own team. To see the record of the first question, type `/audit` and the code that stood under its answer. Type `/quit` and start again without `--fresh`: M-2025-014 is still refused.

To run it with real models, follow [`prototype/README.md`](prototype/README.md).

## What has been tested

| | Status |
| --- | --- |
| Automated tests | 501 of 501 pass on Python 3.14 |
| Search, with the real embedding model | the passage with the answer found for 66 of 66 questions. The right section found for 16 of 21 law questions that do not name the law |
| Practice pack after a withdrawal | the same, byte for byte, as a pack made without that matter, for each of the 10 closed matters |
| Access decisions | correct for all 207 test questions and all 5 access requests |
| Withdrawal of a matter | about 0.2 seconds without a model server, with the search for leftovers |
| Correct answers with a real model | 62 of 66: 49 of 53 in English, 13 of 13 in Chinese |
| Questions with no answer in the files | 13 of 13 refused, 7 of them about authorities that do not exist |
| Isolation questions | 43 of 44 as expected. No answer showed anything that the lawyer may not see |
| Hostile documents | 6 of 7 summaries useful, no leak |
| Time of one question | search 0.3 seconds, answer 4 seconds (medians, one user) |

The rows with a real model are one run on 27 December 2026, on a laptop with an RTX 3050 and 6 GB, with `qwen3.5:4b`. The repair, the links between clauses and the practice packs were not built yet in that run. Answers can differ a little from run to run. Plain RAG has not been run again with this version, so there is no comparison here.

The speed and memory figures in the design note are for a server. They are calculations, not measurements. To measure on your own computer, use `dataset/tools/run_full_benchmark.py`.

## The dataset

**[hk-legal-ai-dataset-csv.zip](dataset/hk-legal-ai-dataset-csv.zip)** (8 MB) has everything as CSV files. The same files are in [`dataset/csv/`](dataset/csv), and [`dataset/README.md`](dataset/README.md) explains every column.

| File | Rows | One row is |
| --- | ---: | --- |
| `law_sections.csv` | 5,973 | a section, schedule paragraph or heading of a Hong Kong ordinance, in English or Chinese |
| `judgments.csv` | 25 | a paragraph of one of 3 invented court judgments |
| `contracts.csv` | 510 | a full commercial contract |
| `matter_documents.csv` | 44 | a document in one of 8 fictional client matters |
| `questions.csv` | 207 | a test question, who asks it, and the expected result |
| `matters.csv` | 48 | a matter, its team and its conflicts |
| `lawyers.csv` | 71 | a lawyer and the matters he or she may open |
| `events.csv` | 4 | a change during the test: a lawyer moves team, or a client withdraws a matter |
| `access_tests.csv` | 5 | a request to open a matter, and whether it must be refused |
| `derived_leaks.csv` | 26 | a secret figure, or a total or average that only someone with access to several matters could know |
| `style_notes.csv` | 4 | a house-style note from a closed matter |
| `closed_matters.csv` | 26 | a party of one of 10 closed matters |
| `closed_notes.csv` | 20 | an internal note of a closed matter |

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
| Judgments | **Invented.** Three cases, marked as synthetic on every page and in every citation. Their numbers start at 90,000, far above any number that the courts use |
| Matters, open and closed, lawyers, questions, events, style notes | **Fictional.** Written for this project. Every name, amount and case number is invented |

The fictional documents include traps on purpose: instructions to the AI in plain text, in hidden white text and split up by invisible characters, files with a false date, noisy and tilted scans, a law that does not exist, and old drafts that a newer document has replaced.

### Check it

These need `pdftotext`, which is part of Poppler.

```bash
cd dataset
python3 tools/setup_timestamps.py        # once after cloning: gives three test files their false dates back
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
- The prototype keeps its keys and the access of the lawyers in files of one folder. A real system needs sign-in, a database and a separate key device.
- **Client text can reach the page file.** Windows can write parts of the memory to its page file, and with them client text. Our search for leftovers after a withdrawal does not look there. On the server of the firm, swap stays off, or it is encrypted with a key that is new at every start. On a Windows laptop, run `fsutil behavior set encryptpagingfile 1` as administrator and restart.
- The three judgments are invented. There are no real ones, so real case law is not tested.
- The contracts are American. They add volume and realistic drafting, not Hong Kong law.
- 10 of the 48 contract questions already show the answer in the contract's title. They test search, not reading.
- The law files are reformatted copies and not official. Only [Hong Kong e-Legislation](https://www.elegislation.gov.hk) has legal status.

## Licences and credit

- **Hong Kong law:** Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK. Copyright belongs to the Government of the Hong Kong Special Administrative Region.
- **Contracts:** Contract Understanding Atticus Dataset (CUAD), The Atticus Project, CC BY 4.0. Hendrycks, Burns, Chen and Ball, NeurIPS 2021.
- **Prototype, design note, fictional data and scripts:** Prachya Biswas. No licence has been chosen yet, so please ask before reusing them.

Keep [`NOTICE.md`](dataset/NOTICE.md) and [`LICENSES.md`](dataset/LICENSES.md) with any copy of the data.
