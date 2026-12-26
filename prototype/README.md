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

The first run embeds about 13,000 law passages, and the benchmark adds 200 contracts. That is slow without a GPU. The result is cached, so later runs start fast.

Each request has a context of 8,192 tokens. A prompt that does not fit is refused with an error and is never cut. Six requests at once need roughly 7 to 8 GB of memory for this 7B model. This is an estimate. With less memory, lower `OLLAMA_NUM_PARALLEL` or try a smaller model with `--model`.

## Choose the model for your computer

```bash
cd dataset
python3 tools/select_model.py --dry-run                            # one minute, no model needed
python3 tools/select_model.py --models-dir /path/for/the/models    # several hours, best overnight
```

The script downloads three models and, if the connection drops, tries again until they are complete. Then it checks each one, runs all core questions with them and picks one. Only a model that fits fully on the graphics card can win, and the others stay in the table to compare. If none fits, the one with the largest share on the card wins. Of the models that fit, the one with the most correct answers wins. If two are within 2 answers of each other, the faster one wins. Then it compares the winner with plain RAG and with the model alone. It starts its own Ollama server, and after a stop the same command goes on where it was. The result is `summary.md` in `legal-ai-run` in your home folder.

## Where the demo keeps its files

| Folder | What is in it | Change it with |
| --- | --- | --- |
| `legal-ai-demo` in your home folder | Encrypted matters and the audit log | `--run-dir` |
| `legal-ai-keys` in your home folder | The keys | `--key-dir` |

The program does not start if one of them is inside OneDrive or inside this repo, or if one is inside the other. OneDrive would copy the keys to the cloud, and it could bring back a key that was destroyed.

## What to try in the demo

| To see | Type |
| --- | --- |
| A normal question | `What is the current indemnity cap?` |
| An old draft, marked as old | `/old What indemnity cap did the draft dated 3 March 2025 have?` |
| A lawyer who changes team in the middle of a session | `/as edward.tam M-2025-014`, ask, `/move edward.tam dr`, ask again |
| An invented judgment, quoted by paragraph | `What does [2024] HKCFI 91182 say about a figure in an earlier draft?` |
| A law that does not exist | `What does Cap. 9999 say about phantom waivers?` |
| The same lawyer asking for a matter that conflicts with his old one | `/grant edward.tam M-2025-021` |
| A client who withdraws a matter | note an audit code, `/revoke M-2025-014`, ask again |
| A hostile bundle | `/as cheryl.fong M-2025-022`, `What is the binding liability cap under Clause 9.1?` |
| Who wrote each paper, and what binds | `/papers` |
| A claim of the other side, marked as theirs | `What does the opposing letter say about Clause 9.1?` |
| The citation check on your own words | `/check Clause 9.1 caps it at HK$35 million. \| shall not exceed HK$35,000,000`, then change the clause or a digit |
| The audit of a request made before the withdrawal | `/audit <code>` |

Other commands: `/leave`, `/who`, `/log`, `/help`, `/quit`.

## Where each requirement is met

| | What the code does | Where |
| --- | --- | --- |
| R1 house style | A fixed template per team, plus style notes learned from closed matters. A partner approves each note, and amounts are refused. Notes are used only inside their team and never across a conflict | `App.add_style` |
| R2 withdrawal | Each matter, and the style learned from it, has its own key. Erasing removes access, key, data and the copy in memory. Access is checked before and after each answer, so an answer still being written when access ends is withheld. The gate remembers every matter a lawyer has opened, so a change of team cannot lead to the opposing side | `App.revoke`, `App.ask`, `gate.py` |
| R3 offline | Everything talks to 127.0.0.1 only | `llm.py` |
| R4 proof | The quote must be word for word in the source. Every amount, date, time limit and other number of a claim must be inside that same quote, compared by value in English and Chinese. Every law, case, section and clause it names must belong to the quoted source. The log is hash-chained and holds no client text or file names | `verify.py`, `values.py`, `names.py`, `audit.py` |
| R5 hostile files | White and tiny type in a PDF is set aside, and scans are straightened before OCR. Document text cannot leave its source block. Instructions in documents raise a warning. Dates come from the text and not the file. Old drafts are left out unless asked for, and then marked. Contracts are cut by clause. A version list says who wrote each paper: code puts "The other side says:" in front of the other side's claims, and only a signed or confirmed paper is shown as binding | `seed.py`, `ingest.py`, `llm.py` |

## Limits

- The checks prove that a quote is real. They do not prove that the sentence around it reads the law correctly. A claim that says the opposite of its quote, such as "No notice is needed", passes.
- An answer in memory when a matter is withdrawn is withheld, but the text stays in that request until the model stops (10 minutes at most, the request timeout).
- Someone who holds the log could guess the text behind the hash of a short passage. In production, use a keyed hash with the key kept elsewhere.
- Users, teams and conflicts live in memory. A real system needs them in a database, with sign-in, and with the keys on a separate device.
- Text hidden in other ways, such as behind a picture or outside the page, is not detected. It would still be treated as data and never as an instruction.
- Whether the style notes improve the writing has not been measured.
- The Employment and IP teams are there to test conflicts inside one team.
