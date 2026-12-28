"""Quick check of the gate and the search, with no models and no LLM (about a minute). Exit code 1 if anything leaks.
Run: python3 tools/smoke_with_prototype.py
"""

import sys

from run_full_benchmark import main

sys.exit(main(["--embedder", "hash", "--reranker", "none", "--retrieval-only", *sys.argv[1:]]))
