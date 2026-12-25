# Licences and sources

| Part | Source | Terms |
| --- | --- | --- |
| `real/authority/`, `csv/law_sections.csv` | Department of Justice, Hong Kong e-Legislation, via DATA.GOV.HK | Government copyright. Reuse is allowed under the DATA.GOV.HK terms below |
| `real/cuad_contracts/`, `csv/contracts.csv` | Contract Understanding Atticus Dataset (CUAD) v1, The Atticus Project | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit is required |
| `synthetic/`, the other CSV files, `tools/` | Prachya Biswas | No licence chosen yet. Ask before reusing |
| `tools/fonts/` | Subset of Noto Sans CJK HK, Adobe | [SIL Open Font License 1.1](tools/fonts/OFL.txt) |

## Hong Kong legislation

The [DATA.GOV.HK terms](https://data.gov.hk/en/terms-and-conditions), as read on 22 December 2026, allow free commercial and non-commercial use of the data, including copies on other websites. They ask users to:

- name the source, and credit the Government, the department and DATA.GOV.HK
- acknowledge that the Government owns the intellectual property
- cover the Government against claims that arise from their use of the data

The data comes "as is". The terms do not mention changing the data and may change without notice, so read them again before you publish a copy.

**Changes made here:** the official XML was turned into plain text and cut into sections. No words were removed. These copies are not official. Only [Hong Kong e-Legislation](https://www.elegislation.gov.hk) has legal status.

## CUAD contracts

Credit: Hendrycks, D., Burns, C., Chen, A., Ball, S. *CUAD: An Expert-Annotated NLP Dataset for Legal Contract Review*. NeurIPS 2021. [Project page](https://www.atticusprojectai.org/cuad), [repository](https://github.com/TheAtticusProject/cuad).

**Changes made here:** the text of each contract was taken from `CUADv1.json` and saved as a text file and as a CSV row. File names were simplified. The text itself was not changed.

The Atticus Project gives no warranty and says that CUAD is not legal advice. See its [disclaimer](https://www.atticusprojectai.org/disclaimer/).

This page is a summary, not legal advice.
