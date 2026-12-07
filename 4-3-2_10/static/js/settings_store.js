// 画面の設定(localStorage)。メール本文や認証情報はここに保存しない。
const SettingsStore = (() => {
  const KEY = "unifiedInbox.settings";
  const DEFAULTS = {
    days: 7, maxThreads: 50, replyDays: 2, waitDays: 3,
    myNames: "", ignoreTo: "", importantSenders: "",
    replyStyle: "polite", customStyle: "", signature: "",
  };

  function load() {
    try {
      return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") };
    } catch {
      return { ...DEFAULTS };
    }
  }

  function save(values) {
    localStorage.setItem(KEY, JSON.stringify({ ...load(), ...values }));
  }

  return { load, save };
})();
