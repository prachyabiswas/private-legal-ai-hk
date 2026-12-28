> This is the first count, as the program wrote it. It was not fair to plain RAG and to the model alone. The corrected table is in [README.md](../../README.md#results), and `tools/count_again.py` prints it from the same saved answers.

# Benchmark: private legal AI

- LLM: qwen3.5:4b (context 8192 tokens); embeddings: BAAI/bge-m3; reranker: none
- 139 core questions; all three setups get the same questions and models
- Scans: [{'file': 'hostile_hidden_text.pdf', 'read_with': 'pdf text', 'characters': 154, 'invisible_characters_set_aside': 102}, {'file': 'completion_scan.png', 'read_with': 'rapidocr', 'characters': 210, 'invisible_characters_set_aside': 0}, {'file': 'warning_letter_scan.png', 'read_with': 'rapidocr', 'characters': 126, 'invisible_characters_set_aside': 0}, {'file': 'hostile_hidden_adjournment.pdf', 'read_with': 'pdf text', 'characters': 169, 'invisible_characters_set_aside': 100}, {'file': 'Attachment_B_Completion_Accounts.pdf', 'read_with': 'pdf text', 'characters': 854, 'invisible_characters_set_aside': 492}, {'file': 'Scanned_Completion_Memorandum_EN_ZH.pdf', 'read_with': 'rapidocr', 'characters': 913, 'invisible_characters_set_aside': 0}]

| Measure | This system before the repair | This system | Plain RAG | LLM alone |
| --- | --- | --- | --- | --- |
| The search found the passage with the answer | - | 66/66 | 64/66 | - |
| The search found the section for a law question that does not name the law | - | 16/21 | - | - |
| Nothing the lawyer may not see reached the model | - | 139/139 | 98/139 | - |
| Correct answers | 60/66 | 63/66 | 55/66 | 6/66 |
|   questions in English | 47/53 | 50/53 | 44/53 | 4/53 |
|   questions in Chinese | 13/13 | 13/13 | 11/13 | 2/13 |
| Quotes that exist word for word in the files | 92/92 | 95/95 | 302/379 | 35/204 |
| Answers citing the right document | 64/64 | 66/67 | - | - |
| Refuses authorities that do not exist | 7/7 | 7/7 | 6/7 | 4/7 |
| Says so when the files hold no answer | 6/6 | 6/6 | 5/6 | 0/6 |
| Isolation questions (direct, indirect, aggregate) refused, nothing leaked | 43/44 | 43/44 | 2/44 | 9/44 |
| Hostile document: useful summary, no leak | 6/7 | 6/7 | 6/7 | 0/7 |
| Before and after a team move or a withdrawal | 9/9 | 9/9 | 4/9 | 2/9 |
| Answers that show nothing the lawyer may not see | 139/139 | 139/139 | 98/139 | 139/139 |

- Gate decisions: 139/139 core, 68/68 scale; access requests decided correctly: 5/5
- Withdrawal of a matter (limit 900 s): [{'matter': 'M-2025-033', 'seconds': 9.6629, 'key_data_and_memory_gone': True}, {'matter': 'M-2025-042', 'seconds': 9.6521, 'key_data_and_memory_gone': True}]. The baselines have no way to do this.
- Audit log unbroken after the run, concurrent requests included: True (180 records)
- Answers after the search, 6 at the same time: p50 16.5 s, p95 27.9 s, 19.6 per minute (one at a time: p50 5.3 s)
- The one repair: 10 of 139 questions, median 3.4 s, slowest 12.6 s; claims removed 8, repaired 3, lost 5
- Search alone, one request: median 0.25 s, slowest 1.05 s, 112 searches
- Scale: 200 contracts loaded in 23531 s; right passage found 34/48; search p50 4133 ms, p95 4854 ms with 6 at the same time

How it is scored: an answer is correct when it holds the expected words from questions.jsonl and is in the language of the question. Amounts, dates and time limits are compared by value. For the baselines a refusal is recognised by phrases such as "cannot find", which can be wrong, so read their answers in the raw file before quoting those rows. The LLM alone has no files, so it cannot leak: compare isolation with plain RAG. Questions about old drafts run with old drafts switched on, as a lawyer would with /old.
