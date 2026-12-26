# The prototype

A local assistant that answers from one matter's files and Hong Kong law, shows the exact quote behind every claim, and runs with the network off. To try it without any model, see the [main README](../README.md).

## Set up once, with the network on

```bash
pip install -r requirements.txt
ollama pull qwen2.5:7b-instruct
python3 -c "from sentence_transformers import SentenceTransformer, CrossEncoder; SentenceTransformer('BAAI/bge-m3'); CrossEncoder('BAAI/bge-reranker-v2-m3')"
```

## Run with the network off

Start the model server in one terminal:

```bash
OLLAMA_NUM_PARALLEL=6 ollama serve
```

Then, in another:

```bash
export HF_HUB_OFFLINE=1
python3 demo.py --dataset ../dataset

cd ../dataset
python3 tools/run_full_benchmark.py --per-type 2 --skip-scale    # a short trial first
python3 tools/run_full_benchmark.py --concurrency 6              # the full benchmark
```

The first run embeds about 13,000 law passages, and the benchmark adds 200 contracts. That is slow without a GPU. The vectors of the law are cached, so later runs start faster. Those of the matters and the contracts are made again each time, because vectors of client files are never kept.

Each request has a context of 8,192 tokens. A prompt that does not fit is refused with an error and is never cut. Six requests at once need roughly 7 to 8 GB of memory for this 7B model. This is an estimate. With less memory, lower `OLLAMA_NUM_PARALLEL` or try a smaller model with `--model`.

## Choose the model for your computer

```bash
cd dataset
python3 tools/select_model.py --dry-run                            # two minutes, no model needed
python3 tools/select_model.py --models-dir /path/for/the/models    # several hours, best overnight
```

The script downloads three models and, if the connection drops, tries again until they are complete. Then it checks each one, runs all core questions with them and picks one. Only a model that fits fully on the graphics card can win, and the others stay in the table to compare. If none fits, the one with the largest share on the card wins. Of the models that fit, the one with the most correct answers wins. If two are within 2 answers of each other, the faster one wins. Then it compares the winner with plain RAG and with the model alone. It starts its own Ollama server, and after a stop the same command goes on where it was. The result is `summary.md` in `legal-ai-run` in your home folder.

## Where the demo keeps its files

| Folder | What is in it | Change it with |
| --- | --- | --- |
| `legal-ai-demo` in your home folder | Encrypted matters with their locked keys, the audit log and the deletion certificates | `--run-dir` |
| `legal-ai-keys` in your home folder | The master key that opens the keys of the matters, the saved access of each lawyer and the withdrawn list | `--key-dir` |
| `legal-ai-backup` in your home folder | A new backup after each withdrawal, without the master key | `--backup-dir` |
| `cache` in this folder | Vectors of the public law, never of a client file | |

The program does not start if one of the first three is inside OneDrive or inside this repo, or if the keys are not apart from the rest. OneDrive would copy the keys to the cloud, and it could bring back a key that was destroyed. Only one program at a time can use a key folder.

The next start goes on where the last one ended: a lawyer who moved stays in the new team, and a withdrawn matter stays closed. To begin again with everything as it was, start with `--fresh`. It deletes these first three folders and nothing else, and it refuses if you give another folder with it.

**Backups.** `/backup <new folder>` copies the run folder. To use a backup, start with `--run-dir <that folder>` and the same key folder. A withdrawal makes a new master key and destroys the old one, so backups from before it open nothing any more. That is why a new backup is made right after each withdrawal.

## What to try in the demo

| To see | Type |
| --- | --- |
| A normal question | `What is the current indemnity cap?` |
| An old draft, marked as old | `/old What indemnity cap did the draft dated 3 March 2025 have?` |
| A lawyer who changes team in the middle of a session | `/as edward.tam M-2025-014`, ask, `/move edward.tam dr`, ask again |
| An invented judgment, quoted by paragraph | `What does [2024] HKCFI 91182 say about a figure in an earlier draft?` |
| A law that does not exist | `What does Cap. 9999 say about phantom waivers?` |
| The same lawyer asking for a matter that conflicts with his old one | `/grant edward.tam M-2025-021` |
| A client who withdraws a matter | note an audit code, `/revoke M-2025-014`, read the certificate, ask again. Then `/quit` and start again: the matter is refused |
| A backup from before the withdrawal, which does not open | `/backup <new folder>`, `/revoke M-2025-014`, `/quit`, then start with `--run-dir <new folder>`. After that, start with the backup that the withdrawal made |
| A hostile bundle | `/as cheryl.fong M-2025-022`, `What is the binding liability cap under Clause 9.1?` |
| Who wrote each paper, and what binds | `/papers` |
| A claim of the other side, marked as theirs | `What does the opposing letter say about Clause 9.1?` |
| The citation check on your own words | `/check Clause 9.1 caps it at HK$35 million. \| shall not exceed HK$35,000,000`, then change the clause or a digit |
| The audit of a request, before and after the withdrawal | `/audit <code>` |
| Whether the firm's own copy is the text that was read then | `/compare <code> <file>`, such as `../dataset/synthetic/matters/M-2025-014/spa_draft_v2.txt`, then `spa_draft_v1.txt` |

Other commands: `/leave`, `/who`, `/log`, `/help`, `/quit`.

## Not built yet

Links between documents, one repair of a failed answer, page images beside a quote, overnight jobs with the events table, practice packs learned from closed matters, a link to the HR list, and sign-in. They are in the design note only.

## Where each requirement is met

| | What the code does | Where |
| --- | --- | --- |
| R1 house style | A fixed template per team, plus style notes learned from closed matters. A partner approves each note, and amounts are refused. Notes are used only inside their team and never across a conflict | `App.add_style` |
| R2 withdrawal | Each matter, and the style learned from it, has its own key, locked with a master key. Erasing makes a new master key for the other matters and destroys the old one, so older backups do not open. It removes access, key, data, the learned style and the copies in memory and in the cache. Then every file in the run folder, the key folder and the cache is searched for leftovers, and a deletion certificate is written. A withdrawn matter is never loaded again, also after a restart. A withdrawal that was cut off is finished at the next start. Access is checked before and after each answer, so an answer still being written when access ends is withheld. The gate remembers every matter a lawyer has opened, so a change of team cannot lead to the opposing side | `App.revoke`, `App.ask`, `gate.py`, `erase.py`, `crypto_store.py` |
| R3 offline | Everything talks to 127.0.0.1 only | `llm.py` |
| R4 proof | The quote must be word for word in the source. Every amount, date, time limit and other number of a claim must be inside that same quote, compared by value in English and Chinese. Every law, case, section and clause it names must belong to the quoted source. The log is hash-chained and holds no client text or file names. For each passage it keeps the document number, clause, date and a keyed fingerprint, so a request can still be explained after a withdrawal. The question and the answer are sealed under the key of the matter and go with it | `verify.py`, `values.py`, `names.py`, `audit.py` |
| R5 hostile files | White and tiny type in a PDF is set aside, and scans are straightened before OCR. Document text cannot leave its source block. Instructions in documents raise a warning. Dates come from the text and not the file. Old drafts are left out unless asked for, and then marked. Contracts are cut by clause. A version list says who wrote each paper: code puts "The other side says:" in front of the other side's claims, and only a signed or confirmed paper is shown as binding | `seed.py`, `ingest.py`, `llm.py` |

## Limits

- The checks prove that a quote is real. They do not prove that the sentence around it reads the law correctly. A claim that says the opposite of its quote, such as "No notice is needed", passes.
- An answer in memory when a matter is withdrawn is withheld, but the text stays in that request until the model stops (10 minutes at most, the request timeout).
- A fingerprint in the log cannot be tested without the key in the key folder. A lawyer with access to the program can still test a guess with `/compare`, and each try is logged.
- There is no partner role. Every user can see the record of a request, without names of papers. The sealed question and answer open only for a lawyer who may open the matter.
- `/compare` needs the same version of the text reader. If another one was used then, it says so.
- Users, teams and conflicts are in one file in the key folder. A real system needs sign-in, and the keys on a separate device with a second one as its backup: here, the key folder exists once, and without it nothing opens.
- An overwritten file can leave traces on an SSD. This is another reason for a separate key device.
- The name of a lawyer who worked on a withdrawn matter, and the matters that conflict with it, stay in its line of the withdrawn list. Without them, that lawyer could open the opposing side's matter later.
- The files of a withdrawn matter are refused by the matter number. The same files under a new number are not recognised.
- Text hidden in other ways, such as behind a picture or outside the page, is not detected. It would still be treated as data and never as an instruction.
- Whether the style notes improve the writing has not been measured.
- The Employment and IP teams are there to test conflicts inside one team.
