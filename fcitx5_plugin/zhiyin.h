#pragma once

#include <fcitx/addonfactory.h>
#include <fcitx/addoninstance.h>
#include <fcitx/addonmanager.h>
#include <fcitx/candidatelist.h>
#include <fcitx/inputcontext.h>
#include <fcitx/inputcontextproperty.h>
#include <fcitx/inputmethodengine.h>
#include <fcitx/instance.h>

#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace fcitx {

class DaemonClient {
public:
    DaemonClient();
    ~DaemonClient();

    bool ping();
    void ensureAliveAsync();

    struct DecodeResult {
        bool ok = false;
        std::vector<std::string> candidates;
        bool rerankPending = false;
        double margin = 0.0;  // top1-top2 decoder confidence gap (server-computed)
    };

    DecodeResult decode(const std::string &keys, const std::string &ctx, int topN = 9);
    DecodeResult pollRerank(const std::string &keys, const std::string &ctx);
    std::vector<std::string> charCands(const std::string &syl,
                                       const std::string &ctx,
                                       const std::string &suffix,
                                       int topN = 36);
    bool isValidSyl(const std::string &syl);
    void learnCommit(const std::string &keys,
                     const std::string &text,
                     const std::string &ctx,
                     bool wasOverride);

private:
    std::string sendRequest(const std::string &jsonLine);
    bool ensureConnected();
    void closeSocket();
    void tryStartDaemon();

    std::string host_;
    int port_;
    int sockFd_ = -1;
    std::mutex mu_;
    double lastStartAttempt_ = 0.0;
};

class ZhiYinEngine;

class ZhiYinState : public InputContextProperty {
public:
    ZhiYinState(ZhiYinEngine *engine, InputContext *ic);

    void keyEvent(KeyEvent &keyEvent);
    void reset();
    void selectCandidateAt(int globalIndex);

private:
    bool hasComp() const { return !sylList_.empty() || !pendingKeys_.empty(); }
    std::string completedKeys() const;
    void updatePreeditAndCandidates();
    void runDecode();
    void openCharCandidates();
    void commitCurrent(bool fromEnter = false);
    void clearState(bool clearUI = true);
    std::string applyPinnedToText(const std::string &text) const;
    void shiftPinnedInsert(int pos);
    void shiftPinnedDelete(int pos);
    void flushPendingLearn();
    void maybeAutoCommitPrefix();
    void autoCommitPrefix(int keepSyls);

    ZhiYinEngine *engine_;
    InputContext *ic_;

    bool chineseMode_ = true;
    bool shiftPressedAlone_ = false;

    std::vector<std::string> sylList_;
    int sylCursor_ = 0;
    std::string pendingKeys_;
    std::string ctxText_;
    std::vector<std::string> candidates_;
    std::vector<std::string> charCands_;
    std::map<int, std::string> pinnedChars_;
    bool rerankPending_ = false;
    bool selecting_ = false;
    int candTargetIdx_ = 0;

    bool hasPendingLearn_ = false;
    double pendingLearnTs_ = 0.0;   // steady-clock ts of last commit (2s anti-pollution gate)
    std::string learnKeys_;
    std::string learnText_;
    std::string learnCtx_;
    bool learnOverride_ = false;
    double lastMargin_ = 0.0;       // top1-top2 margin from latest decode (auto-commit trigger)
};

class ZhiYinEngine final : public InputMethodEngineV2 {
public:
    ZhiYinEngine(Instance *instance);

    std::vector<InputMethodEntry> listInputMethods() override;
    void activate(const InputMethodEntry &entry, InputContextEvent &event) override;
    void deactivate(const InputMethodEntry &entry, InputContextEvent &event) override;
    void keyEvent(const InputMethodEntry &entry, KeyEvent &keyEvent) override;
    void reset(const InputMethodEntry &entry, InputContextEvent &event) override;

    DaemonClient &client() { return client_; }
    Instance *instance() { return instance_; }

private:
    Instance *instance_;
    DaemonClient client_;
    FactoryFor<ZhiYinState> factory_;
};

class ZhiYinEngineFactory final : public AddonFactory {
public:
    AddonInstance *create(AddonManager *manager) override {
        return new ZhiYinEngine(manager->instance());
    }
};

} // namespace fcitx
