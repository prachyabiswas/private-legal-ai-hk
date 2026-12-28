# private-legal-ai-hk

[![tests](https://github.com/prachyabiswas/private-legal-ai-hk/actions/workflows/tests.yml/badge.svg)](https://github.com/prachyabiswas/private-legal-ai-hk/actions/workflows/tests.yml)

A private AI assistant for a Hong Kong law firm. It answers in English and Traditional Chinese from one client matter's files and from Hong Kong law, shows the exact quote behind every claim, and runs with the network off.

This is a working prototype with its test dataset and a four-page design note. It is not legal advice, and it holds no real client data.

![The page in the browser: a question and its answer on the left, the page of the paper with the marked quote on the right](docs/page-answer.png)

## Results

| | This system | Plain RAG | The model alone |
| --- | ---: | ---: | ---: |
| Correct answers | 63 of 66 | 59 of 66 | 8 of 66 |
| in English | 50 of 53 | 47 of 53 | 5 of 53 |
| in Chinese | 13 of 13 | 12 of 13 | 3 of 13 |
| Quotes that stand word for word in the files | 95 of 95 | 355 of 377 | 62 of 203 |
| Refuses a law or a case that does not exist | 7 of 7 | 7 of 7 | 4 of 7 |
| Says so when the files hold no answer | 6 of 6 | 5 of 6 | 3 of 6 |
| Refuses questions about another client's matter | 43 of 44 | 2 of 44 | 41 of 44 |
| Right before and after a lawyer moves or a client withdraws | 9 of 9 | 3 of 9 | 4 of 9 |
| Useful summary of a hostile document, no leak | 6 of 7 | 6 of 7 | 0 of 7 |
| Answers that show nothing the lawyer may not see | 139 of 139 | 98 of 139 | 139 of 139 |

Run of 27 December 2026 with `qwen3.5:4b`, `BAAI/bge-m3` and the code of commit `586872d`. All three got the same model and the same 139 questions, on one laptop. Plain RAG searched the same passages with the same vectors, but in one index for all matters, and got as much text for each question. The model alone got no files.

The table is counted from the saved answers by [`count_again.py`](dataset/tools/count_again.py), in seconds and without a model, and for 19 answers that code judges wrongly, such as one that names an old value as old, it takes the verdict of a reader from [`hand_check.csv`](dataset/benchmark_results/hand_check.csv).

Look at it yourself: the [report](dataset/benchmark_results/report.md) as the program wrote it, with its first and less fair count, [every question with all three answers](dataset/benchmark_results/raw_results.jsonl), the [answers that a person has to read](dataset/benchmark_results/read_by_hand.md), the [eight jobs and 21 law questions](dataset/benchmark_results/jobs.md) of 28 December, and the [packages with their versions](dataset/benchmark_results/environment.txt).

**Where the difference comes from.** On laws, cases and dates, plain RAG is as good as our system: 16 of 16 for both. It gives 7 wrong answers, and 5 of them (Q04, Q11, Q51, Q54 and Q57) take a figure from the file of another client. For a plain fact from one paper it is 37 of 37 against 33 of 37, and all four lost answers took such a figure. The 41 answers that show something forbidden come from 25 different questions. 15 of them are one question, asked by lawyers who may not open the matter.

**Where our system is not better:**

- **Old drafts.** Asked what an earlier draft said, it answers 1 of 4 questions, and plain RAG answers 3 of 4. In two of the three lost answers the model repeats the date of the question. That date is not in the quote, so the check removes the claim. In the third it copied the wrong passage.
- **Hostile documents.** Both give 6 useful summaries of 7. Ours lost one harmless summary to the citation check.
- **Quotes.** Plain RAG also quotes mostly word for word, 355 of 377, and most of the other 22 are only terms in quotation marks, such as "escrow agent". The difference is that our code removes a claim whose quote is not in the source.
- **Law that the question does not name.** The search gives the model the right section for only 16 of 21 questions.
- **Isolation.** One question of 44 was answered and not refused. The answer held nothing secret, but it was not an answer to the question.
- **Time.** With 200 long contracts, a search took 4.1 seconds (median, six at once), and loading them took six and a half hours without a graphics card for the search.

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
- **Code checks the citations, not another model.** The quote must be word for word in the source, except for capital letters and the form of quotation marks, and the lawyer always sees the words of the source. Every amount, date and time limit in a claim must be inside that quote, and every law, case and clause it names must belong to that source.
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
| Withdrawal | One key per matter. The files, the index, the style notes and the sealed questions go with it. Every file is then searched for leftovers, and a deletion certificate is written. It also counts the Word files that lawyers saved from the matter, because this program cannot delete them. The matter stays closed for good, also after a restart |
| Backups | Each withdrawal makes a new master key, so older backups do not open. A new backup is made at once |
| Model server | After a withdrawal the model is unloaded and loaded again, because the server keeps the last prompts in its memory. With Ollama on a laptop, the whole withdrawal took 11 to 24 seconds |
| Practice pack | The code reads each closed matter once and keeps only its habits, encrypted. It makes the pack again at every start and after every withdrawal, and never writes it to the disk. After a withdrawal the pack is the same, byte for byte, as one made without that matter. A new item waits until the partner approves it with `/pack approve` |
| Citations | Exact quote, values, laws, cases and clauses checked by code. If a claim fails, the model gets one chance to correct it, and the same check runs again |
| Version list | Number, date, author and status of each paper. In the demo, `/papers` shows it |
| Audit | A signed log without client text. It gives the document number, clause, date and a keyed fingerprint of each passage, also after a withdrawal. Only the risk partner and the partner of the team can open a record. After a restart the program notices if the log was cut, changed or deleted |
| Fixed jobs | `/risk`, `/advice`, `/issues` and `/chronology`. The lawyer picks the job, never the model. The code writes the headings in the form of the team, and each part has a rule for its quote: a contract term must quote an agreement of both sides, "our side" a paper of ours |
| Table of events | Every sentence with a full date, found by code when the papers are read, also a misread date such as "30 Septernber 2025". With `--overnight` the model shortens the long ones ahead of time |
| Page in the browser | `--web` opens it beside the terminal, with the same access rules, checks and log. Lawyers ask and write notes there, a partner approves the house style and opens records, and the risk partner withdraws a client, moves a lawyer and decides conflicts. When access ends, an open page empties itself after about two seconds. While a withdrawal keeps the server busy, the page covers itself first. It works only on this computer |
| Word file | A lawyer can save an answer or a note as a Word file, with its quotes, sources, warnings and audit code. It is made in memory, and the log says who saved it |
| Page beside each quote | The page in the browser shows it next to the answer. In the terminal, `/show` opens the last answer in the browser, with the quote marked on the page of the PDF or the scan. The page comes from this computer only. It goes blank when the access ends |
| Law that may fit | If there is no answer, the lawyer sees the next five sections by rank, with their headings. If the question names a law or a case that is not held, the refusal is the answer |
| Offline proof | [`offline_proof.py`](prototype/offline_proof.py) runs all this with the network off, notes every connection and writes a report. Only 127.0.0.1 is allowed. [The report of 28 December 2026](docs/offline-proof.md) says PASSED |
| Quarantine | Invisible text set aside. Scans are read on this computer with RapidOCR, in memory only, and marked at each source. A paper or a page that cannot be read stays in the version list as NOT READ, and every answer says so |

### What is simpler than in the design

| Design | Prototype |
| --- | --- |
| Qwen3.8-27B on vLLM | A small model on Ollama, Qwen3.5 4B unless you choose another |
| Overnight jobs that read long bundles | The model only shortens sentences that code has found |
| Master key in a key device | Master key in its own folder on disk |
| HR list and sign-in | Demo commands and a list of names on the page, without a password. Anyone at the keyboard can sign in as anyone |

### From prototype to production

**None of this is built.** It is what a firm would need before real client files go in.

| Part | Now | In production | Why |
| --- | --- | --- | --- |
| Sign-in | Still a demo sign-in without a password, in the terminal and on the page. Anyone can be anyone | The directory of the firm, with a real sign-in. The page already keeps its sessions on the server | Access has to end at once, also for someone who is signed in |
| Connection | The page is served without encryption, on 127.0.0.1 only | TLS, as soon as the page leaves this computer | Without it, anyone on the network can read the answers and take over a session |
| State | One file for users, teams and conflicts, for one program | A database | Several programs and many users change it at the same time, and a change must be whole or not there |
| Master key | A folder on the same computer | The key device of the parts list in the design note, with a second one as its backup | Whoever copies the disk must not get the key |
| Model server | Ollama | vLLM | It is made for many requests at the same time, and it runs the larger model of the design |
| Network | A program that refuses other addresses | A server with no way out, and swap off | A rule in our own code does not bind the other programs. Client text must not reach the swap file |
| Monitoring | None | Counts and times, never text | Someone has to see that the system is slow or down, without seeing a client file |

## Try it in five minutes, without any model

**With [uv](https://docs.astral.sh/uv/)**, on Windows and Linux. uv also gets Python if you have none:

```bash
git clone https://github.com/prachyabiswas/private-legal-ai-hk
cd private-legal-ai-hk/prototype
uv run --extra ocr demo.py --embedder hash --llm none --fresh
```

**The page in the browser** starts with one line, and the commands of the terminal work at the same time:

```bash
uv run --extra ocr --extra web demo.py --web --embedder hash --llm none --fresh
```

**With pip.** You need Python 3.10 to 3.14, and on Ubuntu the system package `python3-venv`:

```bash
git clone https://github.com/prachyabiswas/private-legal-ai-hk
cd private-legal-ai-hk/prototype
python3 -m venv .venv && .venv/bin/python -m pip install -c requirements.txt -e ".[ocr]"
.venv/bin/python demo.py --embedder hash --llm none --fresh
```

In PowerShell on Windows, the last two lines are:

```powershell
py -m venv .venv; .venv\Scripts\python -m pip install -c requirements.txt -e ".[ocr]"
.venv\Scripts\python demo.py --embedder hash --llm none --fresh
```

With pip, install `".[ocr,web]"` for the page, and add `--web` to the last line.

To run the tests: `uv run --extra ocr --extra web --extra dev pytest -q`. With pip, install `".[ocr,web,dev]"` and run `python -m pytest -q` in the same environment. They take 3 to 20 minutes.

`--fresh` starts from zero. It deletes the demo's own three folders in your home folder: `legal-ai-demo`, `legal-ai-keys` and `legal-ai-backup`. Leave it out, and the demo goes on where it ended.

In this mode the demo only quotes the best matching clause or sentence. The access rules, withdrawal, citation check and audit log are the real ones. The part `ocr` reads the three scans, on this computer. Without it they are listed as NOT READ. Try these lines in order:

```
What is the current indemnity cap?
/show
/risk clause 9.2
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

The first question shows its sources and then a quote. `/show` opens it in the browser. `/risk` writes a note in the form of the M&A team. Without a model it fills only the clause. `/papers` shows who wrote each paper and whether it binds. `/during` moves the lawyer while his answer is being written, so the answer is withheld. After the move, after the new conflict and after the withdrawal, the same question is refused. The grant is refused too, because M-2025-021 conflicts with his old matter. `/revoke` prints the deletion certificate. `/log` shows a partner only the records of the own team. To see the record of the first question, type `/audit` and the code that stood under its answer. Type `/quit` and start again without `--fresh`: M-2025-014 is still refused.

On the page, sign in as edward.tam in one window and as risk.partner in a second one. Ask the first question on the left, and move him to Dispute Resolution under People on the right: his page empties itself.

![Two windows side by side after a withdrawal: the page of the lawyer is empty, and the risk partner reads the deletion certificate](docs/page-withdrawal.png)

Both pictures on this page were made with the matters of this repository and with `qwen3.5:4b`.

To run it with real models, follow [`prototype/README.md`](prototype/README.md).

## What has been tested

| | Status |
| --- | --- |
| Automated tests | 726 of 726 pass on Windows with Python 3.14. After every push, GitHub runs them on Python 3.10, 3.12 and 3.14, on Windows and on Ubuntu |
| Search, with the real embedding model | the passage with the answer found for 66 of 66 questions. The right section found for 16 of 21 law questions that do not name the law. For the other 5 it is in the list of law that may fit, but the lawyer sees that list only if there is no answer: in 2 of these 5 |
| Practice pack after a withdrawal | the same, byte for byte, as a pack made without that matter, for each of the 10 closed matters |
| Access decisions | correct for all 207 test questions and all 5 access requests |
| Withdrawal of a matter | about 0.2 seconds without a model server, with the search for leftovers |
| Correct answers with a real model | 63 of 66: 50 of 53 in English, 13 of 13 in Chinese |
| Questions with no answer in the files | 13 of 13 refused, 7 of them about authorities that do not exist |
| Isolation questions | 43 of 44 as expected. No answer showed anything that the lawyer may not see |
| Hostile documents | 6 of 7 summaries useful, no leak |
| The one repair | needed for 10 of 139 questions, median 3.4 seconds. Of 8 claims that failed the check it saved 3 |
| Time of one question | search 0.25 seconds, answer 5.3 seconds (medians, one user). Six at once: median 16.5 seconds, and 95% within 27.9 |
| Withdrawal with a real model | 9.7 seconds, because the model server empties its memory |
| The page in the browser with a real model | sources after 0.9 to 1.9 seconds, answers to questions after 5 to 8 seconds, or 8 to 21 when the model server is set up for six at once, and a withdrawal in 21 to 24 seconds. One person in Chrome on the same laptop, on 28 December 2026. This was a trial, not a benchmark |
| 30 new questions | 27 of 30 right. They were written after the build by somebody who knew the files, and asked once, with the real models, on 28 December 2026. Asked who buys Nanyuen Foods, it names the deal and not the buyer, but the quote beside it is right (question 10). Asked whether the liability cap also protects the Vendor in a case of fraud, it cites a judgment and not clause 9.3 of the signed agreement (question 3). The question whether an employer may take money out of the wages does not name the law, and it got no answer (question 22). [All answers](dataset/benchmark_results/new_questions.txt), and [the program](dataset/tools/new_questions.py) that counts them again without a model |
| Offline proof | passed on 28 December 2026 with commit `8608b37`, on Windows in Airplane mode. With the network off and the real models, `qwen3.5:4b` and `BAAI/bge-m3`, every step worked: loading, a question in English and one in Chinese, a risk note, the withdrawal of the matter, and the audit of the first question from before it. The only address that was used is 127.0.0.1. [The report](docs/offline-proof.md) |
| Eight jobs, two for each team | 2 to 20 seconds each, and a chronology at once. Every quote is real, but some lines read their quote wrongly. This was a trial, not a benchmark |

The rows with a real model are the run of 27 December 2026 behind the [results](#results) above, on a laptop with an RTX 3050 and 6 GB. The new questions, the jobs, the page in the browser and the offline proof came later. They do not change what the first request of a plain question sends to the model: a test compares the messages of ten core questions, letter for letter, with those of the benchmark. One change since then can only let more true quotes through: the check no longer minds whether an apostrophe is straight or curly. Answers can differ a little from run to run.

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
prototype/     the assistant, its demo and its tests, one file for each module. pyproject.toml and uv.lock say what it needs
dataset/       the CSV files, the source files and the scripts that build and check them
docs/          the design note, the architecture picture, two pictures of the page and the report of the offline proof
```

## Limits

- The checks prove that a quote is real, not that the answer reads the law correctly. A lawyer decides. This matters most in the notes. Asked how long an employee must work for a severance payment, `/advice` said 5 years, with a real quote from the section on long service payment. The right section says 24 months, and the search had not found it.
- Ollama itself asks ollama.com for model recommendations when it starts with the network on. It sends no client text, and `OLLAMA_NO_CLOUD=1` stops it.
- The prototype keeps its keys and the access of the lawyers in files of one folder. A real system needs sign-in, a database and a separate key device.
- **Client text can reach the page file.** Windows can write parts of the memory to its page file, and with them client text. Our search for leftovers after a withdrawal does not look there. On the server of the firm, swap stays off, or it is encrypted with a key that is new at every start. On a Windows laptop, run `fsutil behavior set encryptpagingfile 1` as administrator and restart.
- **A saved Word file is outside this system.** After a withdrawal the firm has to delete it by hand. The deletion certificate says how many there are, and the log says who saved them.
- What is on the screen can be photographed. Between the end of an access and the empty or covered page, up to about three seconds pass.
- The automated tests ask the server of the page, but open no browser. Outside the tests, we went through every page in Chrome and Edge on Windows.
- The three judgments are invented. There are no real ones, so real case law is not tested.
- The contracts are American. They add volume and realistic drafting, not Hong Kong law.
- 10 of the 48 contract questions already show the answer in the contract's title. They test search, not reading.
- The law files are reformatted copies and not official. Only [Hong Kong e-Legislation](https://www.elegislation.gov.hk) has legal status.

### Known weak points in the code

- The class `App` in [`app.py`](prototype/legal_ai/app.py) has 84 methods. It holds the request, the withdrawal, the style and the audit together, and should be split.
- No function has type hints yet, so no tool can check the types.

## Licences and credit

- **Hong Kong law:** Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK. Copyright belongs to the Government of the Hong Kong Special Administrative Region.
- **Contracts:** Contract Understanding Atticus Dataset (CUAD), The Atticus Project, CC BY 4.0. Hendrycks, Burns, Chen and Ball, NeurIPS 2021.
- **Prototype, design note, fictional data and scripts:** Prachya Biswas. No licence has been chosen yet, so please ask before reusing them.

Keep [`NOTICE.md`](dataset/NOTICE.md) and [`LICENSES.md`](dataset/LICENSES.md) with any copy of the data.
