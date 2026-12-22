# Adding more Hong Kong law

## Legislation

The government publishes all chapters as bulk XML files:

- [Current versions](https://data.gov.hk/en-data/dataset/hk-doj-hkel-legislation-current)
- [Past versions](https://data.gov.hk/en-data/dataset/hk-doj-hkel-legislation-past)

```bash
cd dataset
python3 tools/download_hkel.py --all        # English and Traditional Chinese, about 1.9 GB
python3 tools/parse_hkel.py --zip hkel_download/*.zip --caps 26 32 57 71 609 622 623 559 --out real/authority
```

`559` is an example of a new chapter (Trade Marks Ordinance). For a new chapter, add its English and Chinese titles to `LAWS` in `tools/export_csv.py`, then run that script. The parser stops if any text would be lost.

## Judgments

This dataset has none yet. Two places to look:

- [HKLII](https://www.hklii.hk) gives free access to Hong Kong judgments. Read its terms first, and ask before any bulk download.
- The bilingual [CFA Judgement Corpus 97-22](https://scholars.cityu.edu.hk/en/datasets/cfajudgementcorpus97-22/) from City University of Hong Kong. Check its licence first.
