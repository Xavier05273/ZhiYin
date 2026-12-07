#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "lm/model.hh"
#include "lm/virtual_interface.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace py = pybind11;

namespace {

constexpr double kLn10 = 2.30258509299404568402;
constexpr size_t kMaxStateBytes = 128;
constexpr size_t kMaxHistOrder = 8;

inline bool is_tone_key(char c) {
    return c == ' ' || c == '3' || c == '4' || c == '6' || c == '7';
}

inline bool is_valid_body_key(char c) {
    // Daqian body keys only: digits 0,1,2,5,8,9. The tone keys
    // '3','4','6','7' must NOT count as body chars -- treating every
    // digit as body made the user-arc syllable scan swallow tone
    // digits, so its lookup key never matched phrases with non-first
    // tones (only all-first-tone phrases ever fired).
    return (c == '0' || c == '1' || c == '2' || c == '5' || c == '8' || c == '9') ||
           (c >= 'a' && c <= 'z') ||
           c == '-' || c == ';' || c == ',' || c == '.' || c == '/';
}

inline uint32_t pack_syl_key(const char *body, int len, char tone) {
    uint32_t k = static_cast<uint8_t>(tone);
    if (len >= 1) k |= static_cast<uint32_t>(static_cast<uint8_t>(body[0])) << 8;
    if (len >= 2) k |= static_cast<uint32_t>(static_cast<uint8_t>(body[1])) << 16;
    if (len >= 3) k |= static_cast<uint32_t>(static_cast<uint8_t>(body[2])) << 24;
    return k;
}

inline uint64_t pack_cands_key(uint32_t syl_key, double fuzzy_penalty) {
    uint32_t f_bits = static_cast<uint32_t>(std::lround(fuzzy_penalty * 100.0));
    return (static_cast<uint64_t>(f_bits) << 32) | static_cast<uint64_t>(syl_key);
}

struct HistKey {
    lm::WordIndex ids[kMaxHistOrder];
    uint8_t len = 0;

    bool operator==(const HistKey &o) const {
        if (len != o.len) return false;
        return std::memcmp(ids, o.ids, len * sizeof(lm::WordIndex)) == 0;
    }
};

struct HistKeyHash {
    size_t operator()(const HistKey &k) const noexcept {
        uint64_t h = 1469598103934665603ULL;
        for (uint8_t i = 0; i < k.len; ++i) {
            h ^= static_cast<uint64_t>(k.ids[i]) + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
        }
        return static_cast<size_t>(h);
    }
};

struct Cand {
    lm::WordIndex wid;
    std::string ch;
    double cost;
};

struct CachedTaggedCands {
    bool exact_valid = false;
    std::vector<Cand> all;
    std::vector<Cand> core;
    std::vector<Cand> near;
    std::vector<Cand> far;
};

struct SylCand {
    uint32_t trie_key;
    double cost;
};

struct WordEntry {
    std::string word;
    std::vector<lm::WordIndex> wids;
    double log_prior;
};

struct TrieNode {
    std::unordered_map<uint32_t, int> children;
    std::vector<WordEntry> words;
};

struct WordArc {
    int end;
    const WordEntry *entry;
    double channel_cost;
};

struct BackNode {
    int parent;
    const std::string *piece;
};

struct UserWordEntry {
    std::string word;
    std::vector<lm::WordIndex> wids;
    double bonus;
};

inline uint64_t hash_ngram_ctx(uint8_t n, lm::WordIndex w1, lm::WordIndex w2) {
    uint64_t h = 14695981039346656037ULL;
    auto mix = [&](uint64_t v) {
        h ^= v;
        h *= 1099511628211ULL;
    };
    mix(n);
    if (n >= 1) mix(w1);
    if (n >= 2) mix(w2);
    return h;
}

inline uint64_t hash_ngram_full(uint8_t n, lm::WordIndex w1, lm::WordIndex w2, lm::WordIndex target) {
    uint64_t h = hash_ngram_ctx(n, w1, w2);
    h ^= static_cast<uint64_t>(target);
    h *= 1099511628211ULL;
    return h;
}

struct Hyp {
    double score;
    int node_id;
    HistKey hist;
    alignas(8) uint8_t st[kMaxStateBytes];
};

}  // namespace

class FastDecoder {
  public:
    FastDecoder(const std::string &lm_path,
                py::object lex,
                py::object word_trie,
                int beam = 16,
                int topm = 40,
                double lm_weight = 1.0,
                double word_weight = 0.12,
                double word_len_bonus = 0.4,
                int top_words = 15,
                double t3_lp = -1.0,
                double t2_pen = 0.0,
                double t3_pen = 1.5,
                bool skip_t3_far = true)
        : lex_(std::move(lex)),
          beam_(beam),
          topm_(topm),
          lm_weight_(lm_weight),
          word_weight_(word_weight),
          word_len_bonus_(word_len_bonus),
          top_words_(top_words),
          t3_lp_(t3_lp),
          t2_pen_(t2_pen),
          t3_pen_(t3_pen),
          skip_t3_far_(skip_t3_far) {
        lm::ngram::Config cfg;
        model_.reset(lm::ngram::LoadVirtual(lm_path.c_str(), cfg));
        if (!model_) {
            throw std::runtime_error("Failed to load KenLM model: " + lm_path);
        }
        qmodel_ = dynamic_cast<const lm::ngram::QuantArrayTrieModel *>(model_.get());
        state_size_ = model_->StateSize();
        if (state_size_ > kMaxStateBytes) {
            throw std::runtime_error("KenLM StateSize exceeds kMaxStateBytes");
        }
        nctx_ = static_cast<int>(model_->Order()) - 1;
        if (nctx_ > static_cast<int>(kMaxHistOrder)) {
            throw std::runtime_error("KenLM Order exceeds kMaxHistOrder");
        }
        max_len_ = lex_.attr("max_len").cast<int>();
        use_vgd_ = py::hasattr(lex_, "tagged_cands") && py::hasattr(lex_, "is_exact_valid");

        if (!word_trie.is_none()) {
            has_trie_ = true;
            trie_nodes_.emplace_back();
            build_trie_node(word_trie.attr("root"), 0);
        }
        back_nodes_.reserve(8192);
    }

    int64_t cached_version() const { return cached_version_; }

    void update_personalization(
        int64_t version,
        const std::vector<std::tuple<std::string, std::string, double>> &user_words,
        const std::vector<std::pair<std::string, double>> &ngram_totals,
        const std::vector<std::tuple<std::string, std::string, double>> &ngram_counts) {
        const auto &vocab = model_->BaseVocabulary();
        user_words_.clear();
        for (const auto &item : user_words) {
            const std::string &syl_key = std::get<0>(item);
            UserWordEntry uwe;
            uwe.word = std::get<1>(item);
            uwe.bonus = std::get<2>(item);
            split_utf8_wids(uwe.word, vocab, uwe.wids);
            if (!uwe.wids.empty()) {
                user_words_[syl_key].push_back(std::move(uwe));
            }
        }

        ngram_totals_.clear();
        ngram_counts_.clear();
        std::vector<lm::WordIndex> tmp_wids;
        for (const auto &kv : ngram_totals) {
            tmp_wids.clear();
            split_utf8_wids(kv.first, vocab, tmp_wids);
            if (tmp_wids.size() <= 2) {
                uint8_t n = static_cast<uint8_t>(tmp_wids.size());
                lm::WordIndex w1 = (n >= 1) ? tmp_wids[0] : 0;
                lm::WordIndex w2 = (n >= 2) ? tmp_wids[1] : 0;
                ngram_totals_[hash_ngram_ctx(n, w1, w2)] = static_cast<float>(kv.second);
            }
        }
        for (const auto &item : ngram_counts) {
            tmp_wids.clear();
            split_utf8_wids(std::get<0>(item), vocab, tmp_wids);
            if (tmp_wids.size() <= 2) {
                uint8_t n = static_cast<uint8_t>(tmp_wids.size());
                lm::WordIndex w1 = (n >= 1) ? tmp_wids[0] : 0;
                lm::WordIndex w2 = (n >= 2) ? tmp_wids[1] : 0;
                lm::WordIndex target = vocab.Index(std::get<1>(item));
                ngram_counts_[hash_ngram_full(n, w1, w2, target)] = static_cast<float>(std::get<2>(item));
            }
        }
        has_user_ngrams_ = !ngram_totals_.empty() && !ngram_counts_.empty();
        cached_version_ = version;
    }

    // Returns (results, matched_end_idx). If matched_end_idx < N, caller appends keys_to_zhuyin(obs[k:]).
    std::pair<std::vector<std::pair<std::string, double>>, int> decode_all_with_fallback(
        const std::vector<std::string> &ctx,
        const std::string &obs,
        double fuzzy_penalty = 0.0) {
        const int N = static_cast<int>(obs.size());
        if (N == 0) return {{}, 0};

        const char *obs_ptr = obs.data();
        const auto &vocab = model_->BaseVocabulary();

        HistKey hist0;
        full_hist_.clear();
        full_hist_.push_back(vocab.BeginSentence());
        for (const auto &w : ctx) {
            full_hist_.push_back(vocab.Index(w));
        }
        int start_h = std::max(0, static_cast<int>(full_hist_.size()) - nctx_);
        hist0.len = static_cast<uint8_t>(full_hist_.size() - start_h);
        for (uint8_t k = 0; k < hist0.len; ++k) {
            hist0.ids[k] = full_hist_[start_h + k];
        }

        alignas(8) uint8_t st_a[kMaxStateBytes], st_b[kMaxStateBytes];
        model_->BeginSentenceWrite(st_a);
        uint8_t *cur_st = st_a, *nxt_st = st_b;
        for (const auto &w : ctx) {
            score_lm(cur_st, vocab.Index(w), nxt_st);
            std::swap(cur_st, nxt_st);
        }

        if (static_cast<int>(beams_.size()) < N + 1) {
            beams_.resize(N + 1);
            beam_maps_.resize(N + 1);
            best_end_score_.resize(N + 1);
        }
        for (int k = 0; k <= N; ++k) {
            beams_[k].clear();
            beam_maps_[k].clear();
            best_end_score_[k] = -1e18;
        }
        back_nodes_.clear();

        {
            Hyp h0;
            h0.score = 0.0;
            h0.node_id = -1;
            h0.hist = hist0;
            std::memcpy(h0.st, cur_st, state_size_);
            beam_maps_[0][hist0] = 0;
            beams_[0].push_back(h0);
        }

        for (int i = 0; i < N; ++i) {
            if (beams_[i].empty()) continue;

            hyp_idx_.resize(beams_[i].size());
            for (size_t k = 0; k < beams_[i].size(); ++k) hyp_idx_[k] = static_cast<int>(k);
            int keep = std::min(beam_, static_cast<int>(hyp_idx_.size()));
            std::partial_sort(hyp_idx_.begin(), hyp_idx_.begin() + keep, hyp_idx_.end(),
                              [&](int a, int b) { return beams_[i][a].score > beams_[i][b].score; });
            hyp_idx_.resize(keep);

            // 0. Skip stray tone keys
            if (is_tone_key(obs_ptr[i])) {
                for (int hi : hyp_idx_) {
                    const Hyp &h = beams_[i][hi];
                    double s = h.score - 5.0;
                    if (s > best_end_score_[i + 1]) best_end_score_[i + 1] = s;
                    auto it = beam_maps_[i + 1].find(h.hist);
                    if (it == beam_maps_[i + 1].end()) {
                        beam_maps_[i + 1][h.hist] = static_cast<int>(beams_[i + 1].size());
                        Hyp nh = h;
                        nh.score = s;
                        beams_[i + 1].push_back(nh);
                    } else if (s > beams_[i + 1][it->second].score) {
                        Hyp &eh = beams_[i + 1][it->second];
                        eh.score = s;
                        eh.node_id = h.node_id;
                        std::memcpy(eh.st, h.st, state_size_);
                    }
                }
                continue;
            }

            word_arcs_.clear();
            exact_word_ends_.clear();
            if (has_trie_) {
                find_word_arcs(obs_ptr, N, i, word_arcs_);
                if (use_vgd_) {
                    for (const auto &wa : word_arcs_) {
                        if (wa.channel_cost < 1.5) {
                            exact_word_ends_.push_back(wa.end);
                        }
                    }
                }
            }

            // 1. Single-character Lattice
            for (int L = 1; L <= max_len_; ++L) {
                if (i + L > N || !is_valid_body_key(obs_ptr[i + L - 1])) break;
                char tone_ch = 0;
                int end;
                if (i + L < N && is_tone_key(obs_ptr[i + L])) {
                    tone_ch = obs_ptr[i + L];
                    end = i + L + 1;
                } else {
                    end = i + L;
                }
                uint32_t syl_key = pack_syl_key(obs_ptr + i, L, tone_ch);
                const CachedTaggedCands &tc = get_cands(syl_key, obs_ptr + i, L, tone_ch, fuzzy_penalty);

                if (!use_vgd_ || !tc.exact_valid) {
                    if (tc.all.empty()) continue;
                    const double cutoff = best_end_score_[end] - 22.0;
                    for (int hi : hyp_idx_) {
                        const Hyp h = beams_[i][hi];
                        for (const auto &c : tc.all) {
                            if (h.score - c.cost < cutoff) continue;
                            alignas(8) uint8_t out_st[kMaxStateBytes];
                            double lp_nat = score_blended_lm(h.hist, h.st, c.wid, out_st);
                            double s = h.score - c.cost + lm_weight_ * lp_nat;
                            if (s > best_end_score_[end]) best_end_score_[end] = s;
                            push_beam(beams_[end], beam_maps_[end], h, c.wid, &c.ch, s, out_st);
                        }
                    }
                } else {
                    double best_lp = -999.0;
                    const double cutoff = best_end_score_[end] - 22.0;
                    for (int hi : hyp_idx_) {
                        const Hyp h = beams_[i][hi];
                        for (const auto &c : tc.core) {
                            if (h.score - c.cost < cutoff) continue;
                            alignas(8) uint8_t out_st[kMaxStateBytes];
                            float raw_lp = 0.0f;
                            double lp_nat = score_blended_lm(h.hist, h.st, c.wid, out_st, &raw_lp);
                            if (static_cast<double>(raw_lp) > best_lp) best_lp = static_cast<double>(raw_lp);
                            double s = h.score - c.cost + lm_weight_ * lp_nat;
                            if (s > best_end_score_[end]) best_end_score_[end] = s;
                            push_beam(beams_[end], beam_maps_[end], h, c.wid, &c.ch, s, out_st);
                        }
                    }
                    bool in_word = std::find(exact_word_ends_.begin(), exact_word_ends_.end(), end) != exact_word_ends_.end();
                    bool is_t3 = in_word || (best_lp >= t3_lp_);
                    double pen = is_t3 ? t3_pen_ : t2_pen_;
                    const double cutoff_adj = best_end_score_[end] - 22.0;

                    for (int hi : hyp_idx_) {
                        const Hyp h = beams_[i][hi];
                        for (const auto &c : tc.near) {
                            if (h.score - (c.cost + pen) < cutoff_adj) continue;
                            alignas(8) uint8_t out_st[kMaxStateBytes];
                            double lp_nat = score_blended_lm(h.hist, h.st, c.wid, out_st);
                            double s = h.score - (c.cost + pen) + lm_weight_ * lp_nat;
                            if (s > best_end_score_[end]) best_end_score_[end] = s;
                            push_beam(beams_[end], beam_maps_[end], h, c.wid, &c.ch, s, out_st);
                        }
                        if (!(is_t3 && skip_t3_far_)) {
                            for (const auto &c : tc.far) {
                                if (h.score - (c.cost + pen) < cutoff_adj) continue;
                                alignas(8) uint8_t out_st[kMaxStateBytes];
                                double lp_nat = score_blended_lm(h.hist, h.st, c.wid, out_st);
                                double s = h.score - (c.cost + pen) + lm_weight_ * lp_nat;
                                if (s > best_end_score_[end]) best_end_score_[end] = s;
                                push_beam(beams_[end], beam_maps_[end], h, c.wid, &c.ch, s, out_st);
                            }
                        }
                    }
                }
            }

            // 2. Word arcs
            for (const auto &wa : word_arcs_) {
                const WordEntry *we = wa.entry;
                int wlen = static_cast<int>(we->wids.size());
                double word_bonus = word_weight_ * (we->log_prior + 12.0) +
                                    word_len_bonus_ * static_cast<double>(wlen - 1);
                for (int hi : hyp_idx_) {
                    const Hyp h = beams_[i][hi];
                    alignas(8) uint8_t buf1[kMaxStateBytes], buf2[kMaxStateBytes];
                    std::memcpy(buf1, h.st, state_size_);
                    uint8_t *cur = buf1, *nxt = buf2;
                    double total_lm_lp = 0.0;
                    for (lm::WordIndex wid : we->wids) {
                        total_lm_lp += static_cast<double>(score_lm(cur, wid, nxt));
                        std::swap(cur, nxt);
                    }
                    double s = h.score - wa.channel_cost + word_bonus + lm_weight_ * total_lm_lp * kLn10;
                    if (s > best_end_score_[wa.end]) best_end_score_[wa.end] = s;
                    push_beam_word(beams_[wa.end], beam_maps_[wa.end], h, we->wids, &we->word, s, cur);
                }
            }

            // 3. User-learned lexicon & corrections arcs (Sidecar)
            if (!user_words_.empty()) {
                int cur_pos = i;
                int syl_cnt = 0;
                user_key_buf_.clear();
                while (cur_pos < N && syl_cnt < 6) {
                    int b_start = cur_pos;
                    while (cur_pos < N && is_valid_body_key(obs_ptr[cur_pos])) ++cur_pos;
                    if (cur_pos == b_start) break;
                    user_key_buf_.append(obs_ptr + b_start, cur_pos - b_start);
                    if (cur_pos < N && is_tone_key(obs_ptr[cur_pos])) {
                        user_key_buf_.push_back(obs_ptr[cur_pos]);
                        ++cur_pos;
                    } else {
                        user_key_buf_.push_back(' ');
                    }
                    ++syl_cnt;
                    if (syl_cnt >= 2) {
                        auto uit = user_words_.find(user_key_buf_);
                        if (uit != user_words_.end()) {
                            for (const auto &uw : uit->second) {
                                for (int hi : hyp_idx_) {
                                    const Hyp h = beams_[i][hi];
                                    alignas(8) uint8_t buf1[kMaxStateBytes], buf2[kMaxStateBytes];
                                    std::memcpy(buf1, h.st, state_size_);
                                    uint8_t *cur = buf1, *nxt = buf2;
                                    double total_lm_lp = 0.0;
                                    for (lm::WordIndex wid : uw.wids) {
                                        total_lm_lp += static_cast<double>(score_lm(cur, wid, nxt));
                                        std::swap(cur, nxt);
                                    }
                                    double s = h.score + uw.bonus + lm_weight_ * total_lm_lp * kLn10;
                                    if (s > best_end_score_[cur_pos]) best_end_score_[cur_pos] = s;
                                    push_beam_word(beams_[cur_pos], beam_maps_[cur_pos], h, uw.wids, &uw.word, s, cur);
                                }
                            }
                        }
                    }
                }
            }
        }

        int target_k = N;
        if (beams_[N].empty()) {
            target_k = 0;
            for (int k = N - 1; k >= 1; --k) {
                if (!beams_[k].empty()) {
                    target_k = k;
                    break;
                }
            }
            if (target_k == 0) return {{}, 0};
        }

        std::vector<int> fidx(beams_[target_k].size());
        for (size_t k = 0; k < fidx.size(); ++k) fidx[k] = static_cast<int>(k);
        std::sort(fidx.begin(), fidx.end(),
                  [&](int a, int b) { return beams_[target_k][a].score > beams_[target_k][b].score; });

        std::vector<std::pair<std::string, double>> finals;
        finals.reserve(fidx.size());
        std::vector<const std::string *> parts;
        for (int idx : fidx) {
            parts.clear();
            int nid = beams_[target_k][idx].node_id;
            size_t total_len = 0;
            while (nid >= 0) {
                parts.push_back(back_nodes_[nid].piece);
                total_len += back_nodes_[nid].piece->size();
                nid = back_nodes_[nid].parent;
            }
            std::string text;
            text.reserve(total_len);
            for (auto it = parts.rbegin(); it != parts.rend(); ++it) {
                text.append(**it);
            }
            finals.emplace_back(std::move(text), beams_[target_k][idx].score);
        }
        return {std::move(finals), target_k};
    }

  private:
    void build_trie_node(py::object py_node, int node_idx) {
        const auto &vocab = model_->BaseVocabulary();
        py::list py_words = py_node.attr("words");
        for (auto item : py_words) {
            auto tup = item.cast<py::tuple>();
            WordEntry we;
            we.word = tup[0].cast<std::string>();
            we.log_prior = tup[1].cast<double>();
            const std::string &w = we.word;
            for (size_t pos = 0; pos < w.size();) {
                unsigned char c = static_cast<unsigned char>(w[pos]);
                size_t clen = 1;
                if ((c & 0x80) == 0) clen = 1;
                else if ((c & 0xE0) == 0xC0) clen = 2;
                else if ((c & 0xF0) == 0xE0) clen = 3;
                else if ((c & 0xF8) == 0xF0) clen = 4;
                we.wids.push_back(vocab.Index(w.substr(pos, clen)));
                pos += clen;
            }
            trie_nodes_[node_idx].words.push_back(std::move(we));
        }

        py::dict children = py_node.attr("children");
        std::vector<std::pair<uint32_t, py::object>> child_items;
        for (auto kv : children) {
            auto key_tup = kv.first.cast<py::tuple>();
            std::string b = key_tup[0].cast<std::string>();
            std::string t = key_tup[1].cast<std::string>();
            char tc = t.empty() ? 0 : t[0];
            uint32_t tk = pack_syl_key(b.data(), static_cast<int>(b.size()), tc);
            child_items.emplace_back(tk, py::reinterpret_borrow<py::object>(kv.second));
        }
        for (auto &ci : child_items) {
            int child_idx = static_cast<int>(trie_nodes_.size());
            trie_nodes_.emplace_back();
            trie_nodes_[node_idx].children[ci.first] = child_idx;
            build_trie_node(ci.second, child_idx);
        }
    }

    const CachedTaggedCands &get_cands(uint32_t syl_key, const char *body_ptr, int body_len,
                                       char tone_ch, double fuzzy_penalty) {
        uint64_t cache_key = pack_cands_key(syl_key, fuzzy_penalty);
        auto it = cands_cache_.find(cache_key);
        if (it != cands_cache_.end()) return it->second;

        CachedTaggedCands res;
        const auto &vocab = model_->BaseVocabulary();
        std::string obs_body(body_ptr, body_len);
        py::object tone_obj = (tone_ch == 0) ? py::object(py::none()) : py::object(py::str(std::string(1, tone_ch)));

        if (use_vgd_) {
            res.exact_valid = lex_.attr("is_exact_valid")(obs_body, tone_obj).cast<bool>();
            if (!res.exact_valid) {
                py::list py_cands = lex_.attr("cands")(obs_body, tone_obj, topm_, fuzzy_penalty);
                for (auto item : py_cands) {
                    auto tup = item.cast<py::tuple>();
                    std::string ch = tup[0].cast<std::string>();
                    double cost = tup[1].cast<double>();
                    res.all.push_back({vocab.Index(ch), std::move(ch), cost});
                }
            } else {
                py::tuple split = lex_.attr("tagged_cands")(obs_body, tone_obj, topm_, fuzzy_penalty);
                auto fill_vec = [&](py::list lst, std::vector<Cand> &out) {
                    for (auto item : lst) {
                        auto tup = item.cast<py::tuple>();
                        std::string ch = tup[0].cast<std::string>();
                        double cost = tup[1].cast<double>();
                        out.push_back({vocab.Index(ch), std::move(ch), cost});
                    }
                };
                fill_vec(split[0].cast<py::list>(), res.core);
                fill_vec(split[1].cast<py::list>(), res.near);
                fill_vec(split[2].cast<py::list>(), res.far);
            }
        } else {
            py::list py_cands = lex_.attr("cands")(obs_body, tone_obj, topm_, fuzzy_penalty);
            for (auto item : py_cands) {
                auto tup = item.cast<py::tuple>();
                std::string ch = tup[0].cast<std::string>();
                double cost = tup[1].cast<double>();
                res.all.push_back({vocab.Index(ch), std::move(ch), cost});
            }
        }

        auto [ins_it, _] = cands_cache_.emplace(cache_key, std::move(res));
        return ins_it->second;
    }

    const std::vector<SylCand> &get_syl_cands(uint32_t key, const char *body_ptr, int body_len, char tone_ch) {
        auto it = syl_cache_.find(key);
        if (it != syl_cache_.end()) return it->second;

        std::vector<SylCand> res;
        std::string obs_body(body_ptr, body_len);
        py::object tone_obj = (tone_ch == 0) ? py::object(py::none()) : py::object(py::str(std::string(1, tone_ch)));
        py::list py_syls = lex_.attr("get_syl_candidates")(obs_body, tone_obj);
        for (auto item : py_syls) {
            auto tup = item.cast<py::tuple>();
            std::string tb = tup[0].cast<std::string>();
            std::string tt = tup[1].cast<std::string>();
            char tc = tt.empty() ? 0 : tt[0];
            uint32_t tk = pack_syl_key(tb.data(), static_cast<int>(tb.size()), tc);
            res.push_back({tk, tup[2].cast<double>()});
        }
        auto [ins_it, _] = syl_cache_.emplace(key, std::move(res));
        return ins_it->second;
    }

    void find_word_arcs(const char *obs_ptr, int N, int start_idx, std::vector<WordArc> &results) {
        dfs_trie(obs_ptr, N, start_idx, 0, 0.0, 0, results);
        if (static_cast<int>(results.size()) > top_words_) {
            std::partial_sort(results.begin(), results.begin() + top_words_, results.end(),
                              [&](const WordArc &a, const WordArc &b) {
                                  return (a.channel_cost - word_weight_ * a.entry->log_prior) <
                                         (b.channel_cost - word_weight_ * b.entry->log_prior);
                              });
            results.resize(top_words_);
        }
    }

    void dfs_trie(const char *obs_ptr, int N, int curr_idx, int node_idx,
                  double total_cost, int word_depth, std::vector<WordArc> &results) {
        if (word_depth >= 4 || curr_idx >= N) return;
        const auto &children = trie_nodes_[node_idx].children;
        for (int L = 1; L <= max_len_; ++L) {
            if (curr_idx + L > N || !is_valid_body_key(obs_ptr[curr_idx + L - 1])) break;
            char tone_ch = 0;
            int end;
            if (curr_idx + L < N && is_tone_key(obs_ptr[curr_idx + L])) {
                tone_ch = obs_ptr[curr_idx + L];
                end = curr_idx + L + 1;
            } else {
                end = curr_idx + L;
            }
            uint32_t key = pack_syl_key(obs_ptr + curr_idx, L, tone_ch);
            const auto &cands = get_syl_cands(key, obs_ptr + curr_idx, L, tone_ch);
            for (const auto &sc : cands) {
                auto cit = children.find(sc.trie_key);
                if (cit != children.end()) {
                    int child_idx = cit->second;
                    const auto &words = trie_nodes_[child_idx].words;
                    for (const auto &we : words) {
                        if (static_cast<int>(we.wids.size()) == word_depth + 1) {
                            results.push_back({end, &we, total_cost + sc.cost});
                        }
                    }
                    dfs_trie(obs_ptr, N, end, child_idx, total_cost + sc.cost, word_depth + 1, results);
                }
            }
        }
    }

    inline int add_back_node(int parent_node, const std::string *piece) {
        int id = static_cast<int>(back_nodes_.size());
        back_nodes_.push_back({parent_node, piece});
        return id;
    }

    inline void push_beam(std::vector<Hyp> &tgt,
                          std::unordered_map<HistKey, int, HistKeyHash> &tmap,
                          const Hyp &parent,
                          lm::WordIndex wid,
                          const std::string *piece,
                          double score,
                          const uint8_t *out_st) {
        HistKey h2;
        if (parent.hist.len < nctx_) {
            h2.len = parent.hist.len + 1;
            std::memcpy(h2.ids, parent.hist.ids, parent.hist.len * sizeof(lm::WordIndex));
            h2.ids[parent.hist.len] = wid;
        } else if (nctx_ > 0) {
            h2.len = static_cast<uint8_t>(nctx_);
            std::memcpy(h2.ids, parent.hist.ids + 1, (nctx_ - 1) * sizeof(lm::WordIndex));
            h2.ids[nctx_ - 1] = wid;
        }
        auto it = tmap.find(h2);
        if (it == tmap.end()) {
            tmap[h2] = static_cast<int>(tgt.size());
            Hyp nh;
            nh.score = score;
            nh.node_id = add_back_node(parent.node_id, piece);
            nh.hist = h2;
            std::memcpy(nh.st, out_st, state_size_);
            tgt.push_back(nh);
        } else if (score > tgt[it->second].score) {
            Hyp &eh = tgt[it->second];
            eh.score = score;
            eh.node_id = add_back_node(parent.node_id, piece);
            std::memcpy(eh.st, out_st, state_size_);
        }
    }

    inline void push_beam_word(std::vector<Hyp> &tgt,
                               std::unordered_map<HistKey, int, HistKeyHash> &tmap,
                               const Hyp &parent,
                               const std::vector<lm::WordIndex> &wids,
                               const std::string *piece,
                               double score,
                               const uint8_t *out_st) {
        HistKey h2;
        int wlen = static_cast<int>(wids.size());
        if (wlen >= nctx_) {
            h2.len = static_cast<uint8_t>(nctx_);
            int off = wlen - nctx_;
            for (int k = 0; k < nctx_; ++k) h2.ids[k] = wids[off + k];
        } else {
            int keep = std::min(static_cast<int>(parent.hist.len), nctx_ - wlen);
            int p_off = static_cast<int>(parent.hist.len) - keep;
            h2.len = static_cast<uint8_t>(keep + wlen);
            for (int k = 0; k < keep; ++k) h2.ids[k] = parent.hist.ids[p_off + k];
            for (int k = 0; k < wlen; ++k) h2.ids[keep + k] = wids[k];
        }
        auto it = tmap.find(h2);
        if (it == tmap.end()) {
            tmap[h2] = static_cast<int>(tgt.size());
            Hyp nh;
            nh.score = score;
            nh.node_id = add_back_node(parent.node_id, piece);
            nh.hist = h2;
            std::memcpy(nh.st, out_st, state_size_);
            tgt.push_back(nh);
        } else if (score > tgt[it->second].score) {
            Hyp &eh = tgt[it->second];
            eh.score = score;
            eh.node_id = add_back_node(parent.node_id, piece);
            std::memcpy(eh.st, out_st, state_size_);
        }
    }

    inline float score_lm(const uint8_t *in_st, lm::WordIndex wid, uint8_t *out_st) const {
        if (qmodel_) {
            return qmodel_->Score(*reinterpret_cast<const lm::ngram::State *>(in_st), wid,
                                  *reinterpret_cast<lm::ngram::State *>(out_st));
        }
        return model_->BaseScore(in_st, wid, out_st);
    }

    inline double score_blended_lm(const HistKey &hist, const uint8_t *in_st,
                                   lm::WordIndex wid, uint8_t *out_st,
                                   float *out_raw_lp = nullptr) const {
        float raw_lp = score_lm(in_st, wid, out_st);
        if (out_raw_lp) *out_raw_lp = raw_lp;
        double lp_nat = static_cast<double>(raw_lp) * kLn10;
        if (!has_user_ngrams_) return lp_nat;
        for (int n = 2; n >= 0; --n) {
            if (n > static_cast<int>(hist.len)) continue;
            lm::WordIndex w1 = 0, w2 = 0;
            if (n == 1) {
                w1 = hist.ids[hist.len - 1];
            } else if (n == 2) {
                w1 = hist.ids[hist.len - 2];
                w2 = hist.ids[hist.len - 1];
            }
            auto tit = ngram_totals_.find(hash_ngram_ctx(static_cast<uint8_t>(n), w1, w2));
            if (tit != ngram_totals_.end() && tit->second > 0.0f) {
                auto cit = ngram_counts_.find(hash_ngram_full(static_cast<uint8_t>(n), w1, w2, wid));
                if (cit != ngram_counts_.end() && cit->second > 0.0f) {
                    double tot = static_cast<double>(tit->second);
                    double cnt = static_cast<double>(cit->second);
                    double p_user = (cnt + 0.1) / (tot + 5.0);
                    double lam = std::min(0.30, 0.15 + 0.03 * std::min(5.0, tot));
                    return std::log((1.0 - lam) * std::exp(lp_nat) + lam * p_user);
                }
            }
        }
        return lp_nat;
    }

    static void split_utf8_wids(const std::string &w, const lm::base::Vocabulary &vocab,
                                std::vector<lm::WordIndex> &out) {
        for (size_t pos = 0; pos < w.size();) {
            unsigned char c = static_cast<unsigned char>(w[pos]);
            size_t clen = 1;
            if ((c & 0x80) == 0) clen = 1;
            else if ((c & 0xE0) == 0xC0) clen = 2;
            else if ((c & 0xF0) == 0xE0) clen = 3;
            else if ((c & 0xF8) == 0xF0) clen = 4;
            out.push_back(vocab.Index(w.substr(pos, clen)));
            pos += clen;
        }
    }

    std::unique_ptr<lm::base::Model> model_;
    const lm::ngram::QuantArrayTrieModel *qmodel_ = nullptr;
    py::object lex_;
    int beam_;
    int topm_;
    double lm_weight_;
    double word_weight_;
    double word_len_bonus_;
    int top_words_;
    double t3_lp_;
    double t2_pen_;
    double t3_pen_;
    bool skip_t3_far_;
    int max_len_ = 3;
    int nctx_ = 3;
    size_t state_size_ = 0;
    bool use_vgd_ = false;
    bool has_trie_ = false;

    std::vector<TrieNode> trie_nodes_;
    std::unordered_map<uint64_t, CachedTaggedCands> cands_cache_;
    std::unordered_map<uint32_t, std::vector<SylCand>> syl_cache_;

    std::vector<lm::WordIndex> full_hist_;
    std::vector<std::vector<Hyp>> beams_;
    std::vector<std::unordered_map<HistKey, int, HistKeyHash>> beam_maps_;
    std::vector<BackNode> back_nodes_;
    std::vector<int> hyp_idx_;
    std::vector<WordArc> word_arcs_;
    std::vector<int> exact_word_ends_;
    std::vector<double> best_end_score_;

    int64_t cached_version_ = -1;
    bool has_user_ngrams_ = false;
    std::unordered_map<std::string, std::vector<UserWordEntry>> user_words_;
    std::unordered_map<uint64_t, float> ngram_totals_;
    std::unordered_map<uint64_t, float> ngram_counts_;
    std::string user_key_buf_;
};

PYBIND11_MODULE(fast_decoder, m) {
    m.doc() = "C++ pybind11 accelerated KenLM Lattice Beam Search + WordTrie decoder";
    py::class_<FastDecoder>(m, "FastDecoder")
        .def(py::init<const std::string &, py::object, py::object,
                      int, int, double, double, double, int,
                      double, double, double, bool>(),
             py::arg("lm_path"),
             py::arg("lex"),
             py::arg("word_trie"),
             py::arg("beam") = 16,
             py::arg("topm") = 40,
             py::arg("lm_weight") = 1.0,
             py::arg("word_weight") = 0.12,
             py::arg("word_len_bonus") = 0.4,
             py::arg("top_words") = 15,
             py::arg("t3_lp") = -1.0,
             py::arg("t2_pen") = 0.0,
             py::arg("t3_pen") = 1.5,
             py::arg("skip_t3_far") = true)
        .def("cached_version", &FastDecoder::cached_version)
        .def("update_personalization", &FastDecoder::update_personalization,
             py::arg("version"), py::arg("user_words"), py::arg("ngram_totals"), py::arg("ngram_counts"))
        .def("decode_all_with_fallback", &FastDecoder::decode_all_with_fallback,
             py::arg("ctx"), py::arg("obs"), py::arg("fuzzy_penalty") = 0.0);
}
