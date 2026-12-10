#include "zhiyin.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <fcitx-utils/utf8.h>
#include <fcitx/inputpanel.h>
#include <fcitx/text.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <sstream>
#include <thread>
#include <unordered_map>
#include <unordered_set>

namespace fcitx {

namespace {

constexpr int kDefaultPort = 18493;
constexpr int kCandsPerPage = 9;
// Hard safety cap only: with confidence-based prefix auto-commit active, the
// composition area normally stays short and this is rarely reached.
constexpr int kMaxSyllables = 24;

// High-confidence prefix auto-commit (sliding window): when the decoder's
// top1-top2 margin is large enough, commit the confident prefix while keeping
// the tail syllable(s) in the composition area for continued typing.
constexpr int kAutoCommitMinSyls = 4;    // never auto-commit shorter compositions
constexpr double kAutoCommitMargin = 3.0; // top1-top2 log-score gap required to commit

const std::unordered_set<char> kBodyKeys = {
    '1','2','5','8','9','0','-',
    'q','w','e','r','t','y','u','i','o','p',
    'a','s','d','f','g','h','j','k','l',';',
    'z','x','c','v','b','n','m',',','.','/'
};

const std::unordered_set<char> kInitialKeys = {
    '1','q','a','z','2','w','s','x','e','d','c','r','f','v','5','t','g','b','y','h','n'
};

const std::unordered_set<char> kMedialKeys = {'u', 'j', 'm'};

const std::unordered_set<char> kFinalKeys = {
    '8','i','k',',','9','o','l','.','0','p',';','/','-'
};

const std::unordered_set<char> kToneKeys = {' ', '3', '4', '6', '7'};

const std::unordered_map<char, std::string> kKeyToZhuyin = {
    {'1', "ㄅ"}, {'2', "ㄉ"}, {'5', "ㄓ"}, {'8', "ㄚ"}, {'9', "ㄞ"}, {'0', "ㄢ"}, {'-', "ㄦ"},
    {'q', "ㄆ"}, {'w', "ㄊ"}, {'e', "ㄍ"}, {'r', "ㄐ"}, {'t', "ㄔ"}, {'y', "ㄗ"}, {'u', "ㄧ"}, {'i', "ㄛ"}, {'o', "ㄟ"}, {'p', "ㄣ"},
    {'a', "ㄇ"}, {'s', "ㄋ"}, {'d', "ㄎ"}, {'f', "ㄑ"}, {'g', "ㄕ"}, {'h', "ㄘ"}, {'j', "ㄨ"}, {'k', "ㄜ"}, {'l', "ㄠ"}, {';', "ㄤ"},
    {'z', "ㄈ"}, {'x', "ㄌ"}, {'c', "ㄏ"}, {'v', "ㄒ"}, {'b', "ㄖ"}, {'n', "ㄙ"}, {'m', "ㄩ"}, {',', "ㄝ"}, {'.', "ㄡ"}, {'/', "ㄥ"},
    {' ', ""},   {'6', "ˊ"}, {'3', "ˇ"}, {'4', "ˋ"}, {'7', "˙"}
};

std::string keysToZhuyin(const std::string &keys) {
    std::string out;
    for (char ch : keys) {
        auto it = kKeyToZhuyin.find(ch);
        if (it != kKeyToZhuyin.end()) {
            out += it->second;
        }
    }
    return out;
}

std::string applyBodyKey(const std::string &pendingKeys, char ch) {
    char init = 0, med = 0, fin = 0;
    for (char c : pendingKeys) {
        if (kInitialKeys.count(c)) init = c;
        else if (kMedialKeys.count(c)) med = c;
        else if (kFinalKeys.count(c)) fin = c;
    }
    if (kInitialKeys.count(ch)) init = ch;
    else if (kMedialKeys.count(ch)) med = ch;
    else if (kFinalKeys.count(ch)) fin = ch;

    std::string out;
    if (init) out.push_back(init);
    if (med) out.push_back(med);
    if (fin) out.push_back(fin);
    return out;
}

std::vector<std::string> splitUtf8Chars(const std::string &s) {
    std::vector<std::string> chars;
    size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        size_t len = 1;
        if ((c & 0x80) == 0) len = 1;
        else if ((c & 0xE0) == 0xC0) len = 2;
        else if ((c & 0xF0) == 0xE0) len = 3;
        else if ((c & 0xF8) == 0xF0) len = 4;
        if (i + len > s.size()) len = s.size() - i;
        chars.push_back(s.substr(i, len));
        i += len;
    }
    return chars;
}

std::string jsonEscape(const std::string &s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
        case '"':  out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\b': out += "\\b"; break;
        case '\f': out += "\\f"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default:
            if (c < 0x20) {
                char buf[8];
                snprintf(buf, sizeof(buf), "\\u%04x", c);
                out += buf;
            } else {
                out.push_back(static_cast<char>(c));
            }
        }
    }
    return out;
}

void skipWs(const std::string &s, size_t &pos) {
    while (pos < s.size() && std::isspace(static_cast<unsigned char>(s[pos]))) {
        ++pos;
    }
}

bool parseJsonString(const std::string &s, size_t &pos, std::string &out) {
    skipWs(s, pos);
    if (pos >= s.size() || s[pos] != '"') return false;
    ++pos;
    out.clear();
    while (pos < s.size()) {
        char c = s[pos++];
        if (c == '"') return true;
        if (c == '\\' && pos < s.size()) {
            char esc = s[pos++];
            switch (esc) {
            case '"': out.push_back('"'); break;
            case '\\': out.push_back('\\'); break;
            case '/': out.push_back('/'); break;
            case 'b': out.push_back('\b'); break;
            case 'f': out.push_back('\f'); break;
            case 'n': out.push_back('\n'); break;
            case 'r': out.push_back('\r'); break;
            case 't': out.push_back('\t'); break;
            case 'u': {
                if (pos + 4 <= s.size()) {
                    unsigned int cp = std::strtoul(s.substr(pos, 4).c_str(), nullptr, 16);
                    pos += 4;
                    if (cp < 0x80) {
                        out.push_back(static_cast<char>(cp));
                    } else if (cp < 0x800) {
                        out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
                        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                    } else {
                        out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
                        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
                        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
                    }
                }
                break;
            }
            default: out.push_back(esc); break;
            }
        } else {
            out.push_back(c);
        }
    }
    return false;
}

bool jsonGetBool(const std::string &json, const std::string &key, bool defaultVal = false) {
    std::string needle = "\"" + key + "\"";
    size_t pos = json.find(needle);
    if (pos == std::string::npos) return defaultVal;
    pos = json.find(':', pos + needle.size());
    if (pos == std::string::npos) return defaultVal;
    ++pos;
    skipWs(json, pos);
    if (json.compare(pos, 4, "true") == 0) return true;
    if (json.compare(pos, 5, "false") == 0) return false;
    return defaultVal;
}

double jsonGetNumber(const std::string &json, const std::string &key, double defaultVal = 0.0) {
    std::string needle = "\"" + key + "\"";
    size_t pos = json.find(needle);
    if (pos == std::string::npos) return defaultVal;
    pos = json.find(':', pos + needle.size());
    if (pos == std::string::npos) return defaultVal;
    ++pos;
    skipWs(json, pos);
    char *end = nullptr;
    double v = std::strtod(json.c_str() + pos, &end);
    if (end == json.c_str() + pos) return defaultVal;
    return v;
}

std::vector<std::string> jsonGetStringArray(const std::string &json, const std::string &key) {
    std::vector<std::string> res;
    std::string needle = "\"" + key + "\"";
    size_t pos = json.find(needle);
    if (pos == std::string::npos) return res;
    pos = json.find(':', pos + needle.size());
    if (pos == std::string::npos) return res;
    ++pos;
    skipWs(json, pos);
    if (pos >= json.size() || json[pos] != '[') return res;
    ++pos;
    while (pos < json.size()) {
        skipWs(json, pos);
        if (pos < json.size() && json[pos] == ']') break;
        std::string item;
        if (parseJsonString(json, pos, item)) {
            res.push_back(std::move(item));
        } else {
            break;
        }
        skipWs(json, pos);
        if (pos < json.size() && json[pos] == ',') ++pos;
    }
    return res;
}

double nowSeconds() {
    return std::chrono::duration<double>(
        std::chrono::steady_clock::now().time_since_epoch()
    ).count();
}

} // namespace

// ---------------- DaemonClient ----------------

DaemonClient::DaemonClient() {
    const char *envHost = std::getenv("NEURAL_IME_HOST");
    host_ = (envHost && *envHost) ? envHost : "127.0.0.1";
    const char *envPort = std::getenv("NEURAL_IME_PORT");
    port_ = (envPort && *envPort) ? std::atoi(envPort) : kDefaultPort;
    if (port_ <= 0) port_ = kDefaultPort;
}

DaemonClient::~DaemonClient() {
    std::lock_guard<std::mutex> lock(mu_);
    closeSocket();
}

void DaemonClient::closeSocket() {
    if (sockFd_ >= 0) {
        ::close(sockFd_);
        sockFd_ = -1;
    }
}

bool DaemonClient::ensureConnected() {
    if (sockFd_ >= 0) return true;

    int fd = ::socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return false;

    int nodelay = 1;
    ::setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &nodelay, sizeof(nodelay));
#ifdef SO_NOSIGPIPE
    // macOS/BSD has no MSG_NOSIGNAL; suppress SIGPIPE at the socket level so a
    // dropped daemon connection cannot kill the host IME process (Fcitx5.app).
    int nosigpipe = 1;
    ::setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &nosigpipe, sizeof(nosigpipe));
#endif

    struct timeval tv;
    tv.tv_sec = 0;
    tv.tv_usec = 500000; // 500ms timeout
    ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<uint16_t>(port_));
    if (::inet_pton(AF_INET, host_.c_str(), &addr.sin_addr) <= 0) {
        ::close(fd);
        return false;
    }

    if (::connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0) {
        ::close(fd);
        return false;
    }

    sockFd_ = fd;
    return true;
}

void DaemonClient::tryStartDaemon() {
    double now = nowSeconds();
    if (now - lastStartAttempt_ < 8.0) return;
    lastStartAttempt_ = now;

    namespace fs = std::filesystem;
    std::vector<std::string> roots;
    if (const char *zh = std::getenv("ZHIYIN_HOME")) {
        if (*zh) roots.emplace_back(zh);
    }
    if (const char *home = std::getenv("HOME")) {
        roots.emplace_back(std::string(home) + "/.local/share/ZhiYin");
        // macOS install locations used by install_macos.command / the .pkg
        roots.emplace_back(std::string(home) + "/Library/Application Support/ZhiYin");
    }
    roots.emplace_back("/Library/Application Support/ZhiYin");
    roots.emplace_back("/usr/local/share/ZhiYin");
    roots.emplace_back("/usr/share/ZhiYin");

    for (const auto &root : roots) {
        std::string startScript = root + "/scripts/start_daemon.sh";
        if (fs::exists(startScript)) {
            std::string cmd = "bash \"" + startScript + "\" >/dev/null 2>&1 &";
            std::system(cmd.c_str());
            return;
        }
    }
}

std::string DaemonClient::sendRequest(const std::string &jsonLine) {
    std::lock_guard<std::mutex> lock(mu_);
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (!ensureConnected()) {
            if (attempt == 0) {
                tryStartDaemon();
            }
            return {};
        }

        std::string payload = jsonLine + "\n";
#ifdef MSG_NOSIGNAL
        ssize_t sent = ::send(sockFd_, payload.data(), payload.size(), MSG_NOSIGNAL);
#else
        // macOS/BSD: SIGPIPE is suppressed via SO_NOSIGPIPE in ensureConnected().
        ssize_t sent = ::send(sockFd_, payload.data(), payload.size(), 0);
#endif
        if (sent != static_cast<ssize_t>(payload.size())) {
            closeSocket();
            continue;
        }

        std::string line;
        char buf[4096];
        while (true) {
            ssize_t n = ::recv(sockFd_, buf, sizeof(buf), 0);
            if (n <= 0) {
                closeSocket();
                line.clear();
                break;
            }
            line.append(buf, static_cast<size_t>(n));
            auto nl = line.find('\n');
            if (nl != std::string::npos) {
                line.resize(nl);
                return line;
            }
        }
    }
    return {};
}

bool DaemonClient::ping() {
    std::string resp = sendRequest("{\"cmd\":\"ping\"}");
    return jsonGetBool(resp, "ok", false);
}

void DaemonClient::ensureAliveAsync() {
    std::thread([this]() {
        if (!ping()) {
            std::lock_guard<std::mutex> lock(mu_);
            tryStartDaemon();
        }
    }).detach();
}

DaemonClient::DecodeResult DaemonClient::decode(const std::string &keys, const std::string &ctx, int topN) {
    std::ostringstream oss;
    oss << "{\"cmd\":\"decode\",\"keys\":\"" << jsonEscape(keys)
        << "\",\"ctx\":\"" << jsonEscape(ctx)
        << "\",\"top_n\":" << topN << "}";
    std::string resp = sendRequest(oss.str());
    DecodeResult r;
    r.ok = jsonGetBool(resp, "ok", false);
    if (r.ok) {
        r.candidates = jsonGetStringArray(resp, "candidates");
        r.rerankPending = jsonGetBool(resp, "rerank_pending", false);
        r.margin = jsonGetNumber(resp, "margin", 0.0);
    }
    return r;
}

DaemonClient::DecodeResult DaemonClient::pollRerank(const std::string &keys, const std::string &ctx) {
    std::ostringstream oss;
    oss << "{\"cmd\":\"poll_rerank\",\"keys\":\"" << jsonEscape(keys)
        << "\",\"ctx\":\"" << jsonEscape(ctx) << "\"}";
    std::string resp = sendRequest(oss.str());
    DecodeResult r;
    r.ok = jsonGetBool(resp, "ready", false);
    if (r.ok) {
        r.candidates = jsonGetStringArray(resp, "candidates");
    }
    return r;
}

std::vector<std::string> DaemonClient::charCands(const std::string &syl,
                                                 const std::string &ctx,
                                                 const std::string &suffix,
                                                 int topN) {
    std::ostringstream oss;
    oss << "{\"cmd\":\"char_cands\",\"syl\":\"" << jsonEscape(syl)
        << "\",\"ctx\":\"" << jsonEscape(ctx)
        << "\",\"suffix\":\"" << jsonEscape(suffix)
        << "\",\"top_n\":" << topN << "}";
    std::string resp = sendRequest(oss.str());
    if (!jsonGetBool(resp, "ok", false)) return {};
    return jsonGetStringArray(resp, "candidates");
}

bool DaemonClient::isValidSyl(const std::string &syl) {
    std::ostringstream oss;
    oss << "{\"cmd\":\"is_valid_syl\",\"syl\":\"" << jsonEscape(syl) << "\"}";
    std::string resp = sendRequest(oss.str());
    return jsonGetBool(resp, "valid", false);
}

void DaemonClient::learnCommit(const std::string &keys,
                               const std::string &text,
                               const std::string &ctx,
                               bool wasOverride) {
    std::thread([this, keys, text, ctx, wasOverride]() {
        std::ostringstream oss;
        oss << "{\"cmd\":\"learn_commit\",\"keys\":\"" << jsonEscape(keys)
            << "\",\"text\":\"" << jsonEscape(text)
            << "\",\"ctx\":\"" << jsonEscape(ctx)
            << "\",\"was_override\":" << (wasOverride ? "true" : "false") << "}";
        sendRequest(oss.str());
    }).detach();
}

// ---------------- CandidateWord ----------------

class ZhiYinCandidateWord final : public CandidateWord {
public:
    ZhiYinCandidateWord(ZhiYinState *state, std::string text, int index)
        : CandidateWord(Text(text)), state_(state), index_(index) {}

    void select(InputContext * /*inputContext*/) const override {
        state_->selectCandidateAt(index_);
    }

private:
    ZhiYinState *state_;
    int index_;
};

// ---------------- ZhiYinState ----------------

ZhiYinState::ZhiYinState(ZhiYinEngine *engine, InputContext *ic)
    : engine_(engine), ic_(ic) {}

std::string ZhiYinState::completedKeys() const {
    std::string out;
    for (const auto &s : sylList_) out += s;
    return out;
}

std::string ZhiYinState::applyPinnedToText(const std::string &text) const {
    if (pinnedChars_.empty() || text.empty()) return text;
    auto chars = splitUtf8Chars(text);
    for (const auto &kv : pinnedChars_) {
        if (kv.first >= 0 && kv.first < static_cast<int>(chars.size())) {
            chars[kv.first] = kv.second;
        }
    }
    std::string out;
    for (const auto &c : chars) out += c;
    return out;
}

void ZhiYinState::shiftPinnedInsert(int pos) {
    if (pinnedChars_.empty()) return;
    std::map<int, std::string> next;
    for (const auto &kv : pinnedChars_) {
        next[kv.first >= pos ? kv.first + 1 : kv.first] = kv.second;
    }
    pinnedChars_ = std::move(next);
}

void ZhiYinState::shiftPinnedDelete(int pos) {
    if (pinnedChars_.empty()) return;
    std::map<int, std::string> next;
    for (const auto &kv : pinnedChars_) {
        if (kv.first < pos) next[kv.first] = kv.second;
        else if (kv.first > pos) next[kv.first - 1] = kv.second;
    }
    pinnedChars_ = std::move(next);
}

void ZhiYinState::flushPendingLearn() {
    if (!hasPendingLearn_) return;
    // 2-second anti-pollution gate (mirrors PIME _flush_pending_learn):
    // a commit followed quickly by more input is likely a correction, so the
    // learn signal stays pending and is only sent once >= 2s have elapsed.
    if (nowSeconds() - pendingLearnTs_ < 2.0) return;
    engine_->client().learnCommit(learnKeys_, learnText_, learnCtx_, learnOverride_);
    hasPendingLearn_ = false;
}

void ZhiYinState::maybeAutoCommitPrefix() {
    if (selecting_ || !pendingKeys_.empty()) return;
    int n = static_cast<int>(sylList_.size());
    if (n < kAutoCommitMinSyls) return;
    if (sylCursor_ != n) return;                  // only when the cursor is at the end
    if (rerankPending_) return;                   // let reranking settle before committing
    if (lastMargin_ < kAutoCommitMargin) return;  // decoder not confident enough
    autoCommitPrefix(1);                          // keep the last syllable in the composition area
}

void ZhiYinState::autoCommitPrefix(int keepSyls) {
    int n = static_cast<int>(sylList_.size());
    int commitCount = n - keepSyls;
    if (commitCount <= 0 || !pendingKeys_.empty() || selecting_) return;

    std::string prefixKeys;
    for (int i = 0; i < commitCount; ++i) prefixKeys += sylList_[i];

    // Re-decode the prefix alone: candidate texts are whole-string results and
    // cannot be safely truncated at a character boundary when multi-char words
    // straddle the split point.
    auto res = engine_->client().decode(prefixKeys, ctxText_, 9);
    if (!res.ok || res.candidates.empty()) return;
    std::string text = applyPinnedToText(res.candidates[0]);
    if (text.empty()) return;

    bool wasOverride = false;
    for (const auto &kv : pinnedChars_) {
        if (kv.first < commitCount) { wasOverride = true; break; }
    }

    ic_->commitString(text);

    // Same lazy-learn path as a manual commit: 2s delayed write, Backspace-cancelable.
    flushPendingLearn();
    hasPendingLearn_ = true;
    pendingLearnTs_ = nowSeconds();
    learnKeys_ = prefixKeys;
    learnText_ = text;
    learnCtx_ = ctxText_;
    learnOverride_ = wasOverride;

    ctxText_ += text;
    auto ctxChars = splitUtf8Chars(ctxText_);
    if (ctxChars.size() > 24) {
        std::string trimmed;
        for (size_t i = ctxChars.size() - 24; i < ctxChars.size(); ++i) {
            trimmed += ctxChars[i];
        }
        ctxText_ = std::move(trimmed);
    }

    sylList_.erase(sylList_.begin(), sylList_.begin() + commitCount);
    std::map<int, std::string> nextPins;
    for (const auto &kv : pinnedChars_) {
        if (kv.first >= commitCount) nextPins[kv.first - commitCount] = kv.second;
    }
    pinnedChars_ = std::move(nextPins);
    sylCursor_ -= commitCount;

    runDecode();
    updatePreeditAndCandidates();
}

void ZhiYinState::clearState(bool clearUI) {
    sylList_.clear();
    sylCursor_ = 0;
    pendingKeys_.clear();
    candidates_.clear();
    pinnedChars_.clear();
    rerankPending_ = false;
    selecting_ = false;
    candTargetIdx_ = 0;
    lastMargin_ = 0.0;

    if (clearUI) {
        ic_->inputPanel().reset();
        ic_->updatePreedit();
        ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
    }
}

void ZhiYinState::reset() {
    clearState(true);
}

void ZhiYinState::runDecode() {
    std::string keys = completedKeys();
    if (keys.empty()) {
        candidates_.clear();
        rerankPending_ = false;
        lastMargin_ = 0.0;
        return;
    }
    auto res = engine_->client().decode(keys, ctxText_, 9);
    if (res.ok && !res.candidates.empty()) {
        candidates_ = std::move(res.candidates);
        rerankPending_ = res.rerankPending;
        lastMargin_ = res.margin;
    } else {
        candidates_.clear();
        rerankPending_ = false;
        lastMargin_ = 0.0;
    }
}

void ZhiYinState::updatePreeditAndCandidates() {
    if (rerankPending_ && !sylList_.empty()) {
        auto polled = engine_->client().pollRerank(completedKeys(), ctxText_);
        if (polled.ok && !polled.candidates.empty()) {
            candidates_ = std::move(polled.candidates);
            rerankPending_ = false;
        }
    }

    std::string decodedTop;
    if (!candidates_.empty()) {
        decodedTop = applyPinnedToText(candidates_[0]);
    } else {
        for (const auto &s : sylList_) {
            decodedTop += keysToZhuyin(s);
        }
    }

    auto decodedChars = splitUtf8Chars(decodedTop);
    std::string pendingZhuyin = keysToZhuyin(pendingKeys_);

    std::string preeditStr;
    int cursorByte = 0;
    int splitIdx = std::clamp(sylCursor_, 0, static_cast<int>(decodedChars.size()));
    for (int i = 0; i < splitIdx; ++i) {
        preeditStr += decodedChars[i];
    }
    preeditStr += pendingZhuyin;
    cursorByte = static_cast<int>(preeditStr.size());
    for (int i = splitIdx; i < static_cast<int>(decodedChars.size()); ++i) {
        preeditStr += decodedChars[i];
    }

    Text preedit;
    if (!preeditStr.empty()) {
        preedit.append(preeditStr, TextFormatFlag::Underline);
        preedit.setCursor(cursorByte);
    }

    if (ic_->capabilityFlags().test(CapabilityFlag::Preedit)) {
        ic_->inputPanel().setClientPreedit(preedit);
    } else {
        ic_->inputPanel().setPreedit(preedit);
    }

    if (!selecting_) {
        ic_->inputPanel().setCandidateList(nullptr);
    }
    ic_->updatePreedit();
    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
}

void ZhiYinState::openCharCandidates() {
    if (sylList_.empty()) return;

    int targetIdx = sylCursor_;
    if (targetIdx >= static_cast<int>(sylList_.size())) {
        targetIdx = static_cast<int>(sylList_.size()) - 1;
    }
    if (targetIdx < 0) return;
    candTargetIdx_ = targetIdx;

    std::string decodedTop = !candidates_.empty() ? applyPinnedToText(candidates_[0]) : "";
    auto decodedChars = splitUtf8Chars(decodedTop);
    std::string prefix;
    std::string suffix;
    for (int i = 0; i < targetIdx && i < static_cast<int>(decodedChars.size()); ++i) {
        prefix += decodedChars[i];
    }
    for (int i = targetIdx + 1; i < static_cast<int>(decodedChars.size()); ++i) {
        suffix += decodedChars[i];
    }

    auto charList = engine_->client().charCands(sylList_[targetIdx], ctxText_ + prefix, suffix, 36);
    if (charList.empty()) return;
    charCands_ = charList;

    auto candList = std::make_unique<CommonCandidateList>();
    candList->setPageSize(kCandsPerPage);
    candList->setLayoutHint(CandidateLayoutHint::Horizontal);
    KeyList selKeys;
    for (int i = 0; i < kCandsPerPage; ++i) {
        selKeys.emplace_back(static_cast<KeySym>(FcitxKey_1 + i));
    }
    candList->setSelectionKey(selKeys);

    for (int i = 0; i < static_cast<int>(charList.size()); ++i) {
        candList->append<ZhiYinCandidateWord>(this, charList[i], i);
    }
    candList->setGlobalCursorIndex(0);

    selecting_ = true;
    ic_->inputPanel().setCandidateList(std::move(candList));
    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
}

void ZhiYinState::selectCandidateAt(int globalIndex) {
    if (globalIndex < 0 || globalIndex >= static_cast<int>(charCands_.size())) return;
    const std::string &chosen = charCands_[globalIndex];
    if (chosen.empty()) return;

    pinnedChars_[candTargetIdx_] = chosen;
    selecting_ = false;
    ic_->inputPanel().setCandidateList(nullptr);

    if (sylList_.size() == 1) {
        commitCurrent(false);
        return;
    }

    if (candTargetIdx_ + 1 < static_cast<int>(sylList_.size())) {
        sylCursor_ = candTargetIdx_ + 1;
    }
    updatePreeditAndCandidates();
}

void ZhiYinState::commitCurrent(bool /*fromEnter*/) {
    std::string text;
    if (!candidates_.empty()) {
        text = applyPinnedToText(candidates_[0]);
    }
    if (!pendingKeys_.empty()) {
        text += keysToZhuyin(pendingKeys_);
    }
    if (text.empty()) {
        clearState(true);
        return;
    }

    std::string keys = completedKeys();
    bool wasOverride = !pinnedChars_.empty();

    ic_->commitString(text);

    if (!keys.empty() && pendingKeys_.empty()) {
        flushPendingLearn();
        hasPendingLearn_ = true;
        pendingLearnTs_ = nowSeconds();
        learnKeys_ = keys;
        learnText_ = text;
        learnCtx_ = ctxText_;
        learnOverride_ = wasOverride;
    }

    ctxText_ += text;
    auto ctxChars = splitUtf8Chars(ctxText_);
    if (ctxChars.size() > 24) {
        std::string trimmed;
        for (size_t i = ctxChars.size() - 24; i < ctxChars.size(); ++i) {
            trimmed += ctxChars[i];
        }
        ctxText_ = std::move(trimmed);
    }

    clearState(true);
}

void ZhiYinState::keyEvent(KeyEvent &keyEvent) {
    const Key &key = keyEvent.key();
    KeySym sym = key.sym();

    // Lazy-flush pending learn on every key event (2s anti-pollution gate inside).
    flushPendingLearn();

    // 2-second anti-pollution filter: Backspace right after commit cancels learning.
    if (sym == FcitxKey_BackSpace && !hasComp()) {
        hasPendingLearn_ = false;
    }

    // Track standalone Shift tap for Chinese/English toggle
    if (sym == FcitxKey_Shift_L || sym == FcitxKey_Shift_R) {
        if (!keyEvent.isRelease()) {
            shiftPressedAlone_ = true;
        } else if (shiftPressedAlone_) {
            shiftPressedAlone_ = false;
            if (hasComp()) {
                commitCurrent(true);
            }
            chineseMode_ = !chineseMode_;
            ic_->updateUserInterface(UserInterfaceComponent::StatusArea);
        }
        return;
    }

    if (keyEvent.isRelease()) return;
    shiftPressedAlone_ = false;

    // English mode pass-through
    if (!chineseMode_) {
        return;
    }

    // Ctrl + punctuation shortcuts
    if (key.states().test(KeyState::Ctrl) && !key.states().test(KeyState::Alt)) {
        std::string punct;
        if (sym == FcitxKey_comma) punct = "，";
        else if (sym == FcitxKey_period) punct = "。";
        else if (sym == FcitxKey_semicolon) punct = "；";
        else if (sym == FcitxKey_apostrophe) punct = "、";
        else if (sym == FcitxKey_slash) punct = "？";

        if (!punct.empty()) {
            if (hasComp()) commitCurrent(true);
            ic_->commitString(punct);
            ctxText_ += punct;
            keyEvent.filterAndAccept();
            return;
        }
        return;
    }

    if (key.states().test(KeyState::Alt) || key.states().test(KeyState::Super)) {
        return;
    }

    // Candidate selection mode
    if (selecting_) {
        auto candList = ic_->inputPanel().candidateList();
        if (sym == FcitxKey_Escape) {
            selecting_ = false;
            ic_->inputPanel().setCandidateList(nullptr);
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Return || sym == FcitxKey_KP_Enter) {
            if (candList) {
                int cur = candList->cursorIndex();
                if (cur >= 0) {
                    candList->candidate(cur).select(ic_);
                    keyEvent.filterAndAccept();
                    return;
                }
            }
        }
        if (sym == FcitxKey_Down || sym == FcitxKey_Right || sym == FcitxKey_space) {
            if (candList) {
                if (auto *pageable = candList->toPageable()) {
                    if (sym == FcitxKey_space || sym == FcitxKey_Down) {
                        if (pageable->hasNext()) pageable->next();
                        else pageable->setPage(0);
                        ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
                        keyEvent.filterAndAccept();
                        return;
                    }
                }
                if (auto *movable = candList->toCursorMovable()) {
                    movable->nextCandidate();
                    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
                    keyEvent.filterAndAccept();
                    return;
                }
            }
        }
        if (sym == FcitxKey_Up || sym == FcitxKey_Left) {
            if (candList) {
                if (auto *movable = candList->toCursorMovable()) {
                    movable->prevCandidate();
                    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
                    keyEvent.filterAndAccept();
                    return;
                }
            }
        }
        if (sym == FcitxKey_Page_Down || sym == FcitxKey_equal || sym == FcitxKey_bracketright) {
            if (candList) {
                if (auto *pageable = candList->toPageable()) {
                    if (pageable->hasNext()) pageable->next();
                    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
                }
            }
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Page_Up || sym == FcitxKey_minus || sym == FcitxKey_bracketleft) {
            if (candList) {
                if (auto *pageable = candList->toPageable()) {
                    if (pageable->hasPrev()) pageable->prev();
                    ic_->updateUserInterface(UserInterfaceComponent::InputPanel);
                }
            }
            keyEvent.filterAndAccept();
            return;
        }
        if (sym >= FcitxKey_1 && sym <= FcitxKey_9) {
            if (candList) {
                int idx = static_cast<int>(sym - FcitxKey_1);
                if (idx < candList->size()) {
                    candList->candidate(idx).select(ic_);
                    keyEvent.filterAndAccept();
                    return;
                }
            }
        }
        // Any other key exits selection mode and falls through
        selecting_ = false;
        ic_->inputPanel().setCandidateList(nullptr);
    }

    // Navigation & editing keys while composing
    if (hasComp()) {
        if (sym == FcitxKey_Return || sym == FcitxKey_KP_Enter) {
            commitCurrent(true);
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Escape) {
            clearState(true);
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_BackSpace) {
            if (!pendingKeys_.empty()) {
                pendingKeys_.pop_back();
            } else if (sylCursor_ > 0 && !sylList_.empty()) {
                int delIdx = sylCursor_ - 1;
                sylList_.erase(sylList_.begin() + delIdx);
                --sylCursor_;
                shiftPinnedDelete(delIdx);
                runDecode();
            }
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Delete) {
            if (!pendingKeys_.empty()) {
                pendingKeys_.clear();
            } else if (sylCursor_ < static_cast<int>(sylList_.size())) {
                sylList_.erase(sylList_.begin() + sylCursor_);
                shiftPinnedDelete(sylCursor_);
                runDecode();
            }
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Left && pendingKeys_.empty()) {
            if (sylCursor_ > 0) --sylCursor_;
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Right && pendingKeys_.empty()) {
            if (sylCursor_ < static_cast<int>(sylList_.size())) ++sylCursor_;
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Home && pendingKeys_.empty()) {
            sylCursor_ = 0;
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_End && pendingKeys_.empty()) {
            sylCursor_ = static_cast<int>(sylList_.size());
            updatePreeditAndCandidates();
            keyEvent.filterAndAccept();
            return;
        }
        if (sym == FcitxKey_Down && pendingKeys_.empty() && !sylList_.empty()) {
            openCharCandidates();
            keyEvent.filterAndAccept();
            return;
        }
    }

    // Shift + A-Z types uppercase English directly
    if (key.states().test(KeyState::Shift) && sym >= FcitxKey_A && sym <= FcitxKey_Z) {
        if (hasComp()) commitCurrent(true);
        std::string s(1, static_cast<char>(sym));
        ic_->commitString(s);
        ctxText_ += s;
        keyEvent.filterAndAccept();
        return;
    }

    // Map keySym to ASCII char for DaChen Bopomofo
    char ch = 0;
    if (sym == FcitxKey_space) {
        ch = ' ';
    } else if (sym >= 0x20 && sym <= 0x7E) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(sym)));
    }

    if (ch && kBodyKeys.count(ch)) {
        flushPendingLearn();
        pendingKeys_ = applyBodyKey(pendingKeys_, ch);
        updatePreeditAndCandidates();
        keyEvent.filterAndAccept();
        return;
    }

    if (ch && kToneKeys.count(ch)) {
        if (!pendingKeys_.empty()) {
            std::string newSyl = pendingKeys_ + ch;
            if (engine_->client().isValidSyl(newSyl)) {
                if (static_cast<int>(sylList_.size()) >= kMaxSyllables) {
                    commitCurrent(false);
                }
                sylList_.insert(sylList_.begin() + sylCursor_, newSyl);
                shiftPinnedInsert(sylCursor_);
                ++sylCursor_;
                pendingKeys_.clear();
                runDecode();
                maybeAutoCommitPrefix();
                updatePreeditAndCandidates();
            }
            keyEvent.filterAndAccept();
            return;
        }
        if (ch == ' ' && !sylList_.empty()) {
            openCharCandidates();
            keyEvent.filterAndAccept();
            return;
        }
    }

    // Other printable characters while composing: commit composition first
    if (hasComp() && sym >= 0x20 && sym <= 0x7E) {
        commitCurrent(true);
    }
}

// ---------------- ZhiYinEngine ----------------

ZhiYinEngine::ZhiYinEngine(Instance *instance)
    : instance_(instance),
      factory_([this](InputContext &ic) { return new ZhiYinState(this, &ic); }) {
    instance_->inputContextManager().registerProperty("zhiyinState", &factory_);
}

std::vector<InputMethodEntry> ZhiYinEngine::listInputMethods() {
    std::vector<InputMethodEntry> entries;
    InputMethodEntry entry("zhiyin", "ZhiYin", "zh_TW", "zhiyin");
    entry.setLabel("注");
    entry.setIcon("fcitx-bopomofo");
    entries.push_back(std::move(entry));
    return entries;
}

void ZhiYinEngine::activate(const InputMethodEntry & /*entry*/, InputContextEvent & /*event*/) {
    client_.ensureAliveAsync();
}

void ZhiYinEngine::deactivate(const InputMethodEntry & /*entry*/, InputContextEvent &event) {
    auto *state = event.inputContext()->propertyFor(&factory_);
    state->reset();
}

void ZhiYinEngine::keyEvent(const InputMethodEntry & /*entry*/, KeyEvent &keyEvent) {
    auto *state = keyEvent.inputContext()->propertyFor(&factory_);
    state->keyEvent(keyEvent);
}

void ZhiYinEngine::reset(const InputMethodEntry & /*entry*/, InputContextEvent &event) {
    auto *state = event.inputContext()->propertyFor(&factory_);
    state->reset();
}

} // namespace fcitx

FCITX_ADDON_FACTORY(fcitx::ZhiYinEngineFactory);
