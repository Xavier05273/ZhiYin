# Models Directory

This directory stores the precompiled lexicons and neural/statistical language models:

- `tokenizer.json` (included in git)
- `lexicon.pkl` (included in git, precompiled character-zhuyin lexicon)
- `word_trie.pkl` (included in git, precompiled TOCFL 14k word trie)
- `lm5_133m_quant.bin` (~1.7 GB KenLM 5-gram quantized model — **not in git**, download from Releases / Hugging Face)
- `reranker_full_int8.onnx` (~63 MB INT8 Transformer reranker — **not in git**, download from Releases / Hugging Face)
- `user_memory.db` (auto-created at runtime for personalization, ignored by git)
