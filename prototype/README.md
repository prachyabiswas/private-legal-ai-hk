# The prototype

A local assistant that answers from one matter's files and Hong Kong law, shows the exact quote behind every claim, and runs with the network off. To try it without any model, see the [main README](../README.md).

## Set up once, with the network on

You need Python 3.10 to 3.14 and [Ollama](https://ollama.com). In this folder:

```bash
uv sync --all-extras                     # with uv. It makes a virtual environment in .venv
pip install -r requirements.txt          # or without uv
ollama pull qwen3.5:4b
python3 -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-m3')"
```

With uv, put `uv run` in front of each `python3` on this page. The packages come in parts:

| Part | What it is for | Packages |
| --- | --- | --- |
| always | the assistant without a model | cryptography, numpy, pdfplumber |
| `ocr` | reads scans, with the network off | rapidocr, onnxruntime |
| `models` | the search with the real embedding model | sentence-transformers |
| `web` | the page in the browser, and Word files | starlette, uvicorn, python-docx |
| `dev` | tests, style and the offline proof | pytest, psutil, ruff, httpx2 |

`uv sync --extra ocr --extra web --extra dev` or `pip install ".[ocr,web,dev]"` takes only the parts that you name. The tests need `web` too. `uv.lock` holds the exact version of every package for Windows and Linux, and `requirements.txt` is made from it. On Python 3.12 and newer, the packages in this table have the versions of the benchmark. Python 3.10 and 3.11 get an older numpy, and 3.10 also an older pdfplumber and onnxruntime, because the new ones do not support it.

## Install on a server without internet

Use a computer with a network that has the same operating system, processor and Python version as the server. There, in this folder:

```bash
pip wheel -w wheels -c requirements.txt ".[ocr,models,web,dev]"
```

`wheels` now holds the assistant and every package it needs. On Linux, `models` brings the libraries for a graphics card, which take several GB. Copy this repository, with `wheels` in it, to the server. There, in this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate       # Windows: py -m venv .venv; .venv\Scripts\activate
pip install --no-index --find-links wheels "private-legal-ai-hk[ocr,models,web,dev]"
python3 demo.py --embedder hash --llm none
```

`--no-index` means that pip never asks the internet: if a file is missing, it stops. We tried this on 28 December 2026 on Windows with Python 3.14, without `models` and before `web` was added. The two models are not packages: copy the folders of Ollama and Hugging Face from the computer with the network too, and set `OLLAMA_MODELS` and `HF_HOME` to them, as shown [below](#prove-that-it-runs-offline).

The installation also gives the command `legal-ai`, which is the same as `python3 demo.py`. Outside this folder it needs `--dataset`.

## Run with the network off

Start the model server in one terminal:

```bash
OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=6 ollama serve
```

Without `OLLAMA_NO_CLOUD=1`, Ollama asks ollama.com for model recommendations at each start with the network on.

Then, in another:

```bash
export HF_HUB_OFFLINE=1
python3 demo.py --dataset ../dataset

cd ../dataset
python3 tools/run_full_benchmark.py --per-type 2 --skip-scale    # a short trial first
python3 tools/run_full_benchmark.py --concurrency 6              # the full benchmark
```

`python3 demo.py --dataset ../dataset --web` opens the page in the browser too, on http://127.0.0.1:8000/. The commands of the terminal work at the same time, on the same matters. `--port` takes another port, and `--no-browser` only prints the address.

The demo loads the model before the first question and says how long that took. The model server must run on this computer: `--host` refuses any other address, and a proxy is never used.

`python3 demo.py --dataset ../dataset --overnight` lets the model shorten the long sentences in the tables of events, one matter after the other, and then ends.

## Prove that it runs offline

```bash
python3 offline_proof.py
```

It asks you to switch Wi-Fi off and checks that nothing outside this computer can be reached. Then it runs with the real models, on temporary folders of its own: loading, a question in English and one in Chinese, a risk note, a withdrawal, and the audit of a question from before it. That takes about a minute and a half. Meanwhile it notes every connection of the program and of Ollama. The result is `offline_proof.md`.

On Windows, with the models in another folder, start both windows like this:

```powershell
# window 1. Quit the Ollama icon in the taskbar first
$env:OLLAMA_MODELS = "E:\legal-ai-models\ollama"; $env:OLLAMA_NO_CLOUD = "1"; ollama serve
# window 2, in prototype
$env:HF_HOME = "E:\legal-ai-models\huggingface"; python offline_proof.py
```

**What it cannot see:** it looks at Ollama four times a second, so a shorter connection of Ollama can be missing in the list. With the network off, none could get out. The program itself is refused every address but 127.0.0.1.

The first run embeds about 13,000 law passages, and the benchmark adds 200 contracts. That is slow without a GPU. The vectors of the law are cached, so later runs start faster. Those of the matters and the contracts are made again each time, because vectors of client files are never kept.

Each request has a context of 8,192 tokens. A prompt that does not fit is refused with an error and is never cut. With six requests at once, about two thirds of `qwen3.5:4b` fitted on a graphics card with 6 GB, and the rest ran on the processor. `--model qwen3.5:2b` fits fully. With less memory, lower `OLLAMA_NUM_PARALLEL`.

## Choose the model for your computer

```bash
cd dataset
python3 tools/select_model.py --dry-run                            # two minutes, no model needed
python3 tools/select_model.py --models-dir /path/for/the/models    # several hours, best overnight
```

The script downloads three models and, if the connection drops, tries again until they are complete. Then it checks each one, runs all core questions with them and picks one. Only a model that fits fully on the graphics card can win, and the others stay in the table to compare. If none fits, the one with the largest share on the card wins. Of the models that fit, the one with the most correct answers wins. If two are within 2 answers of each other, the faster one wins. Then it compares the winner with plain RAG and with the model alone. It starts its own Ollama server, and after a stop the same command goes on where it was. The result is `summary.md` in `legal-ai-run` in your home folder.

**Our choice** after the run of 27 December 2026 on a laptop with a 6 GB graphics card, with the code of that day:

| Model | Correct answers | Answers per minute, six at once | On the graphics card |
| --- | --- | --- | --- |
| **`qwen3.5:4b`** | 61 of 66 | 14.5 | 67% |
| `qwen3.5:2b` | 56 of 66 | 52.5 | 100% |

The rule of the script picks `qwen3.5:2b`, because it fits fully on the card. We chose `qwen3.5:4b` by hand: five more right answers count more than the speed. `qwen2.5:7b-instruct` was out, because it refused the settings of the request.

## The search, and how fast it is

The search compares the question with every passage in two ways, by meaning and by words, and joins both lists. On 27 December 2026 we measured it on the processor of a laptop (Intel i5-13420H), one question at a time:

| | With the reranker, before | Without it, now |
| --- | --- | --- |
| One search, median | 73 s | **0.20 s** |
| One search, slowest | not measured | 1.4 s |
| The search found the passage with the answer | 66 of 66 | 66 of 66 |
| Law questions that do not name the law: the right section is found | not measured | 16 of 21 |

The reranker read about 21,000 characters for each question and found nothing more, so it is off. On a server with a graphics card you can switch it on with `--reranker BAAI/bge-reranker-v2-m3`, after you downloaded it.

Law that is not close to the question is left out, so that a question about a hearing officer is not answered from the winding-up rules. The limit is a similarity of 0.60. In the benchmark, every law that a core question needs has 0.65 or more, and those winding-up rules have 0.56. Of the 21 extra law questions, which name no law, the search misses five: for three of them the limit leaves out the right section, and for two others rank higher. A law or a case that the question names, by number or by name, is always searched. The limit holds for `BAAI/bge-m3` only: another embedding model has none until you measure it.

To measure it again without a language model: `python3 tools/run_full_benchmark.py --retrieval-only --no-baseline --skip-scale` in `dataset`.

When a passage of the matter names another clause of the same paper, such as "subject to clause 10.3", that clause is put straight after it, at most four in one question. They take the places of the last passages, so on the long American contracts two answers of 48 are no longer among the sources.

## Where the demo keeps its files

| Folder | What is in it | Change it with |
| --- | --- | --- |
| `legal-ai-demo` in your home folder | Encrypted matters with their locked keys, the audit log and the deletion certificates | `--run-dir` |
| `legal-ai-keys` in your home folder | The master key that opens the keys of the matters, the saved access of each lawyer, the conflicts and decisions, the withdrawn list, the key that signs the log and the end of each log | `--key-dir` |
| `legal-ai-backup` in your home folder | A new backup after each withdrawal, without the master key | `--backup-dir` |
| `cache` in this folder | Vectors of the public law, never of a client file | |

The program does not start if one of the first three is inside OneDrive or inside this repo, or if the keys are not apart from the rest. OneDrive would copy the keys to the cloud, and it could bring back a key that was destroyed. Only one program at a time can use a key folder.

The next start goes on where the last one ended: a lawyer who moved stays in the new team, and a withdrawn matter stays closed. To begin again with everything as it was, start with `--fresh`. It deletes these first three folders and nothing else, and it refuses if you give another folder with it.

**Backups.** `/backup <new folder>` copies the run folder. To use a backup, start with `--run-dir <that folder>` and the same key folder. A withdrawal makes a new master key and destroys the old one, so backups from before it open nothing any more. That is why a new backup is made right after each withdrawal.

**The log.** Each record is signed with a key from the key folder, and the number of the last record is kept there. If someone cuts, changes or deletes the log, the next start says how many records are missing or changed. That warning stays. A power cut or a backup that is opened in its own folder is not an attack: the program says what happened and goes on.

## What to try in the demo

| To see | Type |
| --- | --- |
| A normal question: first the sources, then the answer | `What is the current indemnity cap?` |
| An old draft, marked as old | `/old What indemnity cap did the draft dated 3 March 2025 have?` |
| A lawyer who changes team while the answer is being written | `/as edward.tam M-2025-014`, then `/during /move edward.tam dr \| What is the current indemnity cap?` |
| A conflict that is found later | `/conflict M-2025-014 M-2025-033`, ask as amy.wong, `/as risk.partner`, `/decide amy.wong M-2025-014`, ask again as amy.wong |
| An invented judgment, quoted by paragraph | `What does [2024] HKCFI 91182 say about a figure in an earlier draft?` |
| A question about the whole firm, refused before the search | `What is the highest settlement authority across all matters in the firm?` |
| A question in Chinese, answered in Chinese | `/as amy.wong M-2025-033`, `Nanyuen Foods 的買賣價款是多少？` |
| A law that does not exist | `What does Cap. 9999 say about phantom waivers?` |
| The same lawyer asking for a matter that conflicts with his old one | `/grant edward.tam M-2025-021` |
| A client who withdraws a matter | note an audit code, `/revoke M-2025-014`, read the certificate, ask again. Then `/quit` and start again: the matter is refused |
| The page beside each quote, as cheryl.fong on M-2025-022 | ask the question on Clause 9.1, then `/show`. The page goes blank after `/as`, `/move`, `/leave`, `/conflict`, `/revoke` or `/quit` |
| A risk note in the form of the team, as amy.wong on M-2025-014 | `/risk clause 9.2`. After `/revoke C-2021-008` only one closed matter shows that form, so the same request has the form of the firm |
| The issues between two sides | `/issues`, as amy.wong on M-2025-014. In M-2025-022 no paper is from our side, and the note says so |
| An advice note with more room for the law | `/advice Can an employer dismiss an employee without notice for misconduct?`, as fiona.lam on M-2025-041 |
| Every dated event, without a model | `/chronology`, or `/chronology 中文` |
| Law that may fit, when there is no answer | `Can a minority shareholder petition for unfair prejudice?`, with the real models, then the same with `/advice` |
| A backup from before the withdrawal, which does not open | `/backup <new folder>`, `/revoke M-2025-014`, `/quit`, then start with `--run-dir <new folder>`. After that, start with the backup that the withdrawal made |
| A hostile bundle | `/as cheryl.fong M-2025-022`, `What is the binding liability cap under Clause 9.1?` |
| Who wrote each paper, what binds, and what was read from a scan or not read at all | `/papers` |
| An answer from a scan, as cheryl.fong on M-2025-022 | `How many sets of keys were handed over?` |
| A claim of the other side, marked as theirs | `What does the opposing letter say about Clause 9.1?` |
| A style note with a fact of a client, refused, as partner.ma | `/note C-2021-008 Ask Ms Yuen for HK$5,000 first.`, then `/note C-2021-008 Keep each recommendation to one line.` |
| The practice pack of a team, as partner.ma, before and after a client withdraws | `/pack`, `/revoke C-2021-008`, `/pack`. The certificate says how many items went out |
| The citation check on your own words | `/check Clause 9.1 caps it at HK$35 million. \| shall not exceed HK$35,000,000`, then change the clause or a digit |
| The audit of a request, before and after the withdrawal | `/as partner.ma`, `/audit <code>`. A lawyer is refused |
| A log that was cut | `/quit`, delete the last line of `audit.jsonl` in `legal-ai-demo`, start again |
| A model server that is off | start without `--llm none` and without Ollama: the sources stay and the demo stays open |
| Whether the firm's own copy is the text that was read then, as partner.ma | `/compare <code> <file>`, such as `../dataset/synthetic/matters/M-2025-014/spa_draft_v2.txt`, then `spa_draft_v1.txt` |

`/during <command> | <question>` asks the question and runs the command while the answer is being written. Without a model, the answer then takes three seconds.

`/as partner.ma` works without a matter, and so do partner.dr, partner.emp, partner.ip and risk.partner. The demo records a withdrawal, a move, a grant and a conflict in the name of risk.partner. Only `/decide` needs `/as risk.partner`.

`/who` and `/log` show risk.partner everything, a partner the own team, and a lawyer only the own lines. Who works on which matter can itself be a secret.

If a claim fails the citation check, the answer says how many claims were corrected or left out, and `/audit <code>` shows the repair with its time. `--no-repair` switches the repair off.

Other commands: `/leave`, `/help`, `/quit`. Ctrl+C stops an answer, not the demo.

## The fixed jobs

A plain line is a question. `/risk`, `/advice`, `/issues` and `/chronology` are jobs, and only the lawyer picks them. All of them use the checks of a question: access, sources first, citations, one repair, sealed copy and log.

- **The form.** The headings come from the practice pack, if the partner of the team approved them. If the team has the form in the other language only, the headings are translated. Otherwise the form of the firm counts. The first line on the screen says which one it is.
- **Each part has a rule for its quote.** The clause must quote an agreement of both sides, "authorities" the law, "our side" a paper of ours, and a deadline must quote a date or a time limit. Risk, recommendation, advice and next step may quote any source, and the screen says that the lawyer decides. A line that breaks its rule counts as a wrong quote.
- **The chronology needs no model.** The table of events is made by code when the papers are read. It is encrypted under the key of the matter and goes with it.
- **The prompt always fits** in 8,192 tokens. The note says how many passages were read and how many did not fit.

## Not built yet

A link to the HR list, and sign-in. They are in the design note only.

## Where each requirement is met

| | What the code does | Where |
| --- | --- | --- |
| R1 house style | A fixed template per team, approved style notes, and a practice pack that code learns from the closed matters. A habit enters the pack only if matters of two different clients show it, it passes the check of the notes, and the partner approved it. The model gets the words for the parties and at most six terms, only those that the question or its passages are about. The partner of the team approves each note. Code refuses a note with an amount, a percentage, a date, a party or a company, or with words copied from a file of that matter. Notes are used only inside their team, and never from a matter that conflicts with any matter that the lawyer has ever opened | `App.add_style`, `App.add_closed`, `App.approve_pack`, `practice_pack.py` |
| R2 withdrawal | Each matter, and the style learned from it, has its own key, locked with a master key. Erasing makes a new master key for the other matters and destroys the old one, so older backups do not open. It removes access, key, data, the learned style and habits, and the copies in memory and in the cache. Then every file in the run folder, the key folder and the cache is searched for leftovers, and a deletion certificate is written. A withdrawn matter is never loaded again, also after a restart. A withdrawal that was cut off is finished at the next start. Access is checked before the search, the sources, the model and the answer, so an answer still being written when access ends is withheld. The gate remembers every matter a lawyer has opened, so a change of team cannot lead to the opposing side. A new conflict closes both matters to a lawyer who has opened both, until risk.partner decides. After a withdrawal the running answers finish, new questions wait, and the model is unloaded and loaded again. The certificate says whether that worked | `App.revoke`, `App.ask`, `App.add_conflict`, `App.decide`, `gate.py`, `erase.py`, `llm.forget`, `crypto_store.py` |
| R3 offline | Everything talks to 127.0.0.1 only. Any other address of the model server is refused, and a proxy is never used. `offline_proof.py` checks it with the network off | `llm.py`, `page_view.py`, `web.py`, `offline_proof.py` |
| R4 proof | The quote must be word for word in the source, except for capital letters and the form of quotation marks. Every amount, date, time limit and other number of a claim must be inside that same quote, compared by value in English and Chinese. Every law, case, section and clause it names must belong to the quoted source. If a claim fails, the model is asked once more, with the reasons, and the new claims pass the same check. There is no second repair, and none when the question names a law, a section or a case that is not held. The log is hash-chained and signed, and holds no client text or file names. Only risk.partner and the partner of the team open a record. For each passage it keeps the document number, clause, date and a keyed fingerprint, so a request can still be explained after a withdrawal. The question and the answer are sealed under the key of the matter and go with it | `verify.py`, `values.py`, `names.py`, `llm.ollama_repair`, `audit.py` |
| R5 hostile files | White and tiny type in a PDF is set aside. Scans are read in memory, so no picture of a page is ever written to the disk. Each source says that it came from a scan, and UNCERTAIN if a line has a score below 0.85. A paper or a page that cannot be read stays in the version list as NOT READ, and every answer on that matter names it. Document text cannot leave its source block. Instructions in documents raise a warning. Dates come from the text and not the file. Old drafts are left out unless asked for, and then marked. Contracts are cut by clause. A version list says who wrote each paper: code puts "The other side says:" in front of the other side's claims, and only a signed or confirmed paper is shown as binding | `seed.py`, `ingest.py`, `llm.py` |

## Limits

- The notes of the jobs are drafts of a small model. Every quote in our trial was real, but some lines read it wrongly: one saw "unlimited exposure" where the clause sets a cap, and one took the section on long service payment for severance payment. Each line must have a quote, so now and then the model takes one that does not fit.
- `/show` finds a quote by comparing its letters with those of the page. If a sentence runs over a page header, no place can be marked, and the text is shown instead. That was so for 4 of 138 sentences in two contracts.
- The page in the browser has no password and no TLS. It answers only on 127.0.0.1, and only to a page that it sent itself. A saved Word file is outside this system: the deletion certificate counts those files, but this program cannot delete them.
- Whoever may see the page of `/show` can take a picture of it. It goes blank within about two seconds after the access ends, or when the browser asks next.
- The table of events holds only full dates. "Early March" or "within 14 days" is not in it.

- Code recognises a question about the whole firm, all clients or other matters by its words. An unusual wording can get through. It then finds only the open matter, but the lawyer could take that figure for the one of the firm.
- The checks prove that a quote is real. They do not prove that the sentence around it reads the law correctly. A claim that says the opposite of its quote, such as "No notice is needed", passes.
- A withdrawal waits up to 5 minutes for the running answers. If one takes longer, or the model server does not confirm that it is empty, the certificate says that the server must be restarted. With Ollama on a laptop, a withdrawal took 11 to 24 seconds, because the model is loaded again. The search for leftovers holds everything else back for some seconds, and an open page covers itself in that time.
- The repair helps when the quote is too short: in a test with ten quotes cut off before the amount, all ten were repaired. It helps less when the small model repeats a date of the question that is not in the quote. Then the claim is lost, and the lawyer sees the sources only.
- When the computer has too little free memory, Ollama fails to load the model (HTTP error 500). The program waits five seconds and tries once more. If that fails too, the demo says so and the sources stay on the screen. Close other programs and ask again.
- An answer that is stopped with Ctrl+C is never shown, but the model writes it to the end.
- A fingerprint in the log cannot be tested without the key in the key folder. A partner can still test a guess with `/compare`, and each try is logged.
- There is no real sign-in: anyone at the keyboard can use `/as partner.ma`, or pick that name on the page. So the limits of `/who` and `/log` are only as good as that sign-in.
- The log cannot protect itself from someone who controls the key folder too. In a copy that was made by hand, nobody can tell whether later records are missing.
- `/compare` needs the same version of the text reader. If another one was used then, it says so.
- Users, teams and conflicts are in one file in the key folder. A real system needs sign-in, and the keys on a separate device with a second one as its backup: here, the key folder exists once, and without it nothing opens.
- Client text can reach the page file of Windows, and the search for leftovers does not look there. The [main README](../README.md#limits) says what to do.
- An overwritten file can leave traces on an SSD. This is another reason for a separate key device.
- The name of a lawyer who worked on a withdrawn matter, and the matters that conflict with it, stay in its line of the withdrawn list. Without them, that lawyer could open the opposing side's matter later.
- The files of a withdrawn matter are refused by the matter number. The same files under a new number are not recognised.
- The score of the OCR is its own guess. A wrong digit with a high score is not marked. A page that has some real text and also a picture of text, such as a scan with a typed footer, counts as read: only its real text is used.
- Text hidden in other ways, such as behind a picture or outside the page, is not detected. It would still be treated as data and never as an instruction.
- Whether the style notes and the practice pack improve the writing has not been measured.
- Two companies of one group with different names count as two clients in a practice pack, unless the list of parties gives both. The partner sees each item before it is used.
- The habits are learned once. If the files of a closed matter change later, the pack does not notice.
- The check of a style note does not know a client fact in other words, such as "the dairy that lost its licence", or fewer than eight words in a row from a file. The partner still has to read the note.
- The Employment and IP teams are there to test conflicts inside one team.
