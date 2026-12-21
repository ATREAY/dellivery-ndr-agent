# Data

| File | What |
|---|---|
| `sample_conversations.jsonl` | The 300 pilot conversations from the challenge pack, used by `scripts/eval_harness.py` |
| `heldout_conversations.jsonl` | 120 new phrasings, written by an LLM (the rules were later tuned on them) |
| `blind_conversations.jsonl` | 150 conversations written by a separate LLM session that never saw the code |
| `blind2_conversations.jsonl` | 150 harder ones (terse, typos, Tanglish, self-corrections), also written blind |

The client brief and kick-off transcript are not included: they come with the official pilot pack.
