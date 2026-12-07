"""
build_lexicon.py -- Precompile Lexicon and WordTrie into fast binary pickle files.
"""

import argparse
import os
import sys
import time

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG_ROOT)

from ime_engine.lexicon import Lexicon, WordTrie

MODELS_DIR = os.path.join(PKG_ROOT, "models")


def main():
    parser = argparse.ArgumentParser(description="Precompile Lexicon and WordTrie from input files.")
    parser.add_argument(
        "--corpus-dir",
        default=os.environ.get("CORPUS_DIR", ""),
        help="Directory containing the input files for lexicon building.",
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=500000,
        help="Max lines from the input text file for jieba+pypinyin reading prior estimation",
    )
    args = parser.parse_args()
    if not args.corpus_dir:
        parser.error("Please provide --corpus-dir or set the CORPUS_DIR environment variable.")

    os.makedirs(MODELS_DIR, exist_ok=True)
    t0 = time.time()

    char_file = os.path.join(args.corpus_dir, "train_char_1m.txt")
    text_file = os.path.join(args.corpus_dir, "train.txt")
    reading_dir = os.path.join(args.corpus_dir, "readings")
    words_file = os.path.join(args.corpus_dir, "words.json")

    print("Building Lexicon with reading whitelist + jieba word-segmented priors...")
    lex = Lexicon.build_from_corpus(
        char_file,
        reading_dir=reading_dir,
        text_file=text_file,
        max_text_lines=args.max_lines,
    )
    lex_out = os.path.join(MODELS_DIR, "lexicon.pkl")
    lex.save(lex_out)
    print(f"Saved {lex_out} ({len(lex.uni)} chars, {len(lex.entries)} bodies) in {time.time() - t0:.2f}s")

    t1 = time.time()
    print("Building WordTrie...")
    trie = WordTrie(words_file)
    trie_out = os.path.join(MODELS_DIR, "word_trie.pkl")
    trie.save(trie_out)
    print(f"Saved {trie_out} in {time.time() - t1:.2f}s")


if __name__ == "__main__":
    main()
