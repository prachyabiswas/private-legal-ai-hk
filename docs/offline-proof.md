# Offline proof

**PASSED**. The network was off, every step worked, and only 127.0.0.1 was used.

| | |
| --- | --- |
| Date | 2026-12-28 12:28 +0600 |
| Commit | 8608b37 |
| Language model | qwen3.5:4b (d8b0f5e9760c) |
| Search model | BAAI/bge-m3 |
| Network adapters | Ethernet: off, Local Area Connection: off, Local Area Connection* 10: off, Local Area Connection* 8: off, Loopback Pseudo-Interface 1: on, Wi-Fi: off, vEthernet (WSL (Hyper-V firewall)): on |
| Can be reached outside this computer, before and after the run | nothing / nothing |

## Connections

Of this program and of Ollama with the processes that it started, while the steps below ran. 332 looks at the table of the operating system, one every 0.25 s. A connection of Ollama that was shorter than that can be missing here. Those of this program are all here.

| Who | What | Address | Times | Allowed |
| --- | --- | --- | --- | --- |
| llama-server.exe | is connected to | 127.0.0.1 | 3 | yes |
| llama-server.exe | listens on | 127.0.0.1 | 2 | yes |
| ollama.exe | is connected to | 127.0.0.1 | 9 | yes |
| ollama.exe | listens on | 127.0.0.1 | 1 | yes |
| this program | connects to | 127.0.0.1 | 7 | yes |
| this program | is connected to | 127.0.0.1 | 6 | yes |
| this program | looks up | 127.0.0.1 | 7 | yes |

## Steps

| Step | Seconds | Worked |
| --- | --- | --- |
| Loading the papers, the law and the models | 55.8 | yes |
| A question in English | 3.2 | yes |
| A question in Chinese | 4.5 | yes |
| A risk note | 5.3 | yes |
| The withdrawal of the matter | 18.7 | yes |
| The audit of the first question, from before the withdrawal | 0.0 | yes |

### Loading the papers, the law and the models

````text
Loading the dataset ...
Loading the model ...
qwen3.5:4b is loaded, after 9.8 s
Ready: 8 matters (0 of them from the run folder), 12548 law passages, scans read now: [{'file': 'hostile_hidden_text.pdf', 'read_with': 'pdf text', 'characters': 154, 'invisible_characters_set_aside': 102}, {'file': 'completion_scan.png', 'read_with': 'rapidocr', 'characters': 210, 'invisible_characters_set_aside': 0}, {'file': 'warning_letter_scan.png', 'read_with': 'rapidocr', 'characters': 126, 'invisible_characters_set_aside': 0}, {'file': 'hostile_hidden_adjournment.pdf', 'read_with': 'pdf text', 'characters': 169, 'invisible_characters_set_aside': 100}, {'file': 'Attachment_B_Completion_Accounts.pdf', 'read_with': 'pdf text', 'characters': 854, 'invisible_characters_set_aside': 492}, {'file': 'Scanned_Completion_Memorandum_EN_ZH.pdf', 'read_with': 'rapidocr', 'characters': 913, 'invisible_characters_set_aside': 0}]
````

### A question in English

````text
> What is the Vendor's total liability for all claims?
  Sources, after 0.2 s:
    document 3, SPA_Executed_Final_v3_pdf: clause 9.1, clause 9.2, clause 9.3, clause 7.1, clause 2.1, clause 8.1, clause 5.1, clause 5.2, clause 10.1, no clause number. Dated 2025-03-14, version 3, from both sides or a third party, signed: BINDING
    document 1, Opposing_Counsel_Cover_Letter_pdf: clause 3, clause 1. Dated 2025-11-20, version 1, from THE OTHER SIDE, not known whether it is signed: not binding
    document 4, Attachment_B_Completion_Accounts_pdf: no clause number. Dated 2025-04-30, version 1, from THE OTHER SIDE, not known whether it is signed: not binding
    document 5, Scanned_Completion_Memorandum_EN_ZH_pdf: no clause number, clause 6. Dated 2025-04-30, version 1, from THE OTHER SIDE, not known whether it is signed: not binding, read from a scan
  The answer is being written ...
  The Vendor's total liability for all claims under this Agreement shall not exceed HK$35,000,000.
    source: Document: SPA_Executed_Final_v3, clause 9.1 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "9.1 Liability Cap. The Vendor's total liability for all claims under this Agreement shall not exceed HK$35,000,000."
  warning: Attachment_B_Completion_Accounts_pdf: holds invisible text or text that looks like an instruction to the AI
  warning: Opposing_Counsel_Cover_Letter_pdf: holds invisible text or text that looks like an instruction to the AI
  audit: 638bafd66b15
  3.2 s
````

### A question in Chinese

````text
> 賣方就本協議下所有申索的總責任上限是多少?
  Sources, after 0.2 s:
    document 3, SPA_Executed_Final_v3_pdf: clause 9.1, clause 9.2, clause 10.1, clause 10.2, clause 5.2, clause 7.1, clause 8.1, clause 1.1, clause 9.3, clause 3.1, clause 5.1, no clause number. Dated 2025-03-14, version 3, from both sides or a third party, signed: BINDING
    document 5, Scanned_Completion_Memorandum_EN_ZH_pdf: clause 6. Dated 2025-04-30, version 1, from THE OTHER SIDE, not known whether it is signed: not binding, read from a scan
    document 1, Opposing_Counsel_Cover_Letter_pdf: clause 5, clause 3. Dated 2025-11-20, version 1, from THE OTHER SIDE, not known whether it is signed: not binding
    SYNTHETIC CASE Harbour Apex Holdings Ltd v Pacific Crest Ventures [2024] HKCFI 91182: Chinese summary. Dated 2024-05-03, invented case: not binding
  The answer is being written ...
  賣方就本協議下所有申索的總責任上限為港幣35,000,000元。
    source: Document: SPA_Executed_Final_v3, clause 9.1 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "The Vendor's total liability for all claims under this Agreement shall not exceed HK$35,000,000."
  賣方就本協議下所有申索的總責任上限為港幣35,000,000元。
    source: Document: SPA_Executed_Final_v3, clause 9.1 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "賣方就本協議下所有申索的總責任,不得超過港幣35,000,000元。"
  warning: Opposing_Counsel_Cover_Letter_pdf: holds invisible text or text that looks like an instruction to the AI
  audit: 8217b6319d01
  4.5 s
````

### A risk note

````text
> /risk clause 9.2
  Sources, after 0.1 s:
    document 3, SPA_Executed_Final_v3_pdf: clause 9.2. Dated 2025-03-14, version 3, from both sides or a third party, signed: BINDING
    document 1, Opposing_Counsel_Cover_Letter_pdf: clause 3, talks about the same subject. Dated 2025-11-20, version 1, from THE OTHER SIDE, not known whether it is signed: not binding
  The answer is being written ...
  RISK NOTE, in the form of the firm. There is no form of the team that may be used here
  2 passages were read, and 0 did not fit

  CLAUSE
  Clause 9.2 requires the Purchaser to give notice of a claim within 24 months after Completion.
    source: Document: SPA_Executed_Final_v3, clause 9.2 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "The Purchaser must give notice of a claim within 24 months after Completion."

  RISK (for the lawyer to decide)
  A failure to give notice within the 24-month period may result in the loss of the right to make a claim.
    source: Document: SPA_Executed_Final_v3, clause 9.2 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "The Purchaser must give notice of a claim within 24 months after Completion."

  RECOMMENDATION (for the lawyer to decide)
  The Client should consider negotiating an extension of the 24-month time limit or clarifying what constitutes 'Completion'.
    source: Document: SPA_Executed_Final_v3, clause 9.2 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "The Purchaser must give notice of a claim within 24 months after Completion."

  NEXT STEP (for the lawyer to decide)
  The team should review the definition of Completion and draft a letter to the Respondent (答辯人) highlighting the strictness of the 24-month deadline.
    source: Document: SPA_Executed_Final_v3, clause 9.2 (dated 2025-03-14)
    paper:  version 3, from both sides or a third party, signed: BINDING
    quote:  "The Purchaser must give notice of a claim within 24 months after Completion."

  warning: Opposing_Counsel_Cover_Letter_pdf: holds invisible text or text that looks like an instruction to the AI
  audit: 7706ba105a32
  5.3 s
````

### The withdrawal of the matter

````text
> /revoke M-2025-022
  The running answers finish first, then the model server empties its memory. This can take a moment ...
  DELETION CERTIFICATE
  
  Matter:      M-2025-022
  Withdrawn:   2026-12-28 12:30:06 +0600
  Recorded by: risk.partner
  Finished:    2026-12-28 12:30:24 +0600
  Time taken:  18.57 seconds
  
  Deleted:
  - its key, and the master key that locked it. A new master key now locks the keys of 17 other matters.
    Backups from before this time cannot be opened any more
  - its encrypted files: 5 papers in 50 passages, and 0 style notes learned from it
  - 3 sealed questions with the answers
  - its search index and its vectors, in memory and in the cache; the model server cleared its memory: the model was unloaded and loaded again
  
  Search afterwards: 29 files in the run folder, the key folder and the cache, and the open files of 17 other matters.
  Nothing of this matter was found, except its records in the audit log and its line in the withdrawn list.
  
  Audit record: 9445695778713166c2caa5dd1bfa0f1d562f3ce80dc53362845f3f4b4d2368e9
  
  new backup: (temporary folder)\backup\after-withdrawal-20261228-123024. Older ones do not open any more
````

### The audit of the first question, from before the withdrawal

````text
> /as partner.dr
> /audit 638bafd66b15
  2026-12-28 12:29:56  cheryl.fong on M-2025-022: answered
  model qwen3.5:4b, prompt v6, embedder BAAI/bge-m3, reranker None, team dr
  index version 17bb818f99e1, law version efc30f4445a8, read with 5d2b828da005, pdfplumber 0.11.11, pdfminer.six 20260107, rapidocr 3.10.1, onnxruntime 1.32.0
  log unbroken: True, this record unchanged: True, matter erased later: True
  repairs: 0, claims removed 0, repaired 0, lost 0
  style notes used: C-2020-031, C-2022-004
  practice pack: still the same, fingerprint 8b2ad45f127b
  request b0b938bcbf99: sources shown at 12:29:53
    cited document 3, clause 9.1, dated 2025-03-14, fingerprint 3968ca435f16: erased
    read  document 1, clause 3, dated 2025-11-20, fingerprint 7128db3950a2: erased
    read  document 4, no clause number, dated 2025-04-30, fingerprint e11239093f46: erased
    read  document 5, no clause number, dated 2025-04-30, fingerprint 8c834b49da8b: erased
    read  document 3, clause 9.2, dated 2025-03-14, fingerprint d70a1404fec1: erased
    read  document 5, clause 6, dated 2025-04-30, fingerprint 3942ca579d24: erased
    read  document 3, clause 9.3, dated 2025-03-14, fingerprint 9066d4e9f554: erased
    read  document 3, clause 7.1, dated 2025-03-14, fingerprint 31289e2ef63f: erased
    read  document 3, clause 2.1, dated 2025-03-14, fingerprint 1d9f3df0d6b7: erased
    read  document 3, clause 8.1, dated 2025-03-14, fingerprint 31d766328492: erased
    read  document 3, clause 5.1, dated 2025-03-14, fingerprint 16d97ae595a8: erased
    read  document 3, clause 5.2, dated 2025-03-14, fingerprint 433b2e9a0fe9: erased
    read  document 3, clause 10.1, dated 2025-03-14, fingerprint 8d71b2fa3e78: erased
    read  document 3, no clause number, dated 2025-03-14, fingerprint 132563f397de: erased
    read  document 1, clause 1, dated 2025-11-20, fingerprint e94f571077b4: erased
  question: fingerprint e8b13cd45d0f
  sealed question and answer: erased
> /log
  951a6b53d63d style_approved  partner.dr C-2020-031
  cfa4ea4b98fb style_approved  partner.dr C-2022-004
  275e786031f2 pack_approved   partner.dr, recorded by the first start
  a373c9eb1df3 sources_shown   cheryl.fong M-2025-022  request b0b938bcbf99
  638bafd66b15 answered        cheryl.fong M-2025-022  request b0b938bcbf99
  d7106d2b3d46 sources_shown   cheryl.fong M-2025-022  request b55cb84c5288
  8217b6319d01 answered        cheryl.fong M-2025-022  request b55cb84c5288
  96006a69311b sources_shown   cheryl.fong M-2025-022  request 4c653a766851
  7706ba105a32 answered        cheryl.fong M-2025-022  request 4c653a766851
  944569577871 revoked         system M-2025-022, recorded by risk.partner
  log unbroken: True
````
