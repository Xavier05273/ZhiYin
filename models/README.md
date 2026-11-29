# Models Directory

This directory stores the precompiled lexicons and neural/statistical language models:

- `tokenizer.json` (included in git)
- `lexicon.pkl` (included in git, precompiled character-zhuyin lexicon)
- `word_trie.pkl` (included in git, precompiled TOCFL 14k word trie)
- `lm4_133m_0013_quant.bin` (KenLM 4-gram quantized model — **not in git**, download from Releases / Hugging Face)
- `reranker_full_kv_int8.onnx` (~50 MB Prefix KV-cache INT8 Transformer reranker — **not in git**, download from Releases / Hugging Face)
- `user_memory.db` (auto-created at runtime for personalization, ignored by git)
