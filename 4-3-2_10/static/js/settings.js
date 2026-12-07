(() => {
  const current = SettingsStore.load();

  // フォームの入力欄の name と、保存する設定の名前を同じにしている
  function bind(formId, numberFields) {
    const form = document.getElementById(formId);
    const saved = form.querySelector("[data-saved]");
    for (const input of form.elements) {
      if (input.name) input.value = current[input.name] ?? "";
    }
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const values = {};
      for (const input of form.elements) {
        if (!input.name) continue;
        values[input.name] = numberFields.includes(input.name) ? Number(input.value) : input.value.trim();
      }
      SettingsStore.save(values);
      saved.hidden = false;
      setTimeout(() => (saved.hidden = true), 2000);
    });
  }

  bind("fetch-settings", ["days", "maxThreads", "replyDays", "waitDays"]);
  bind("rule-settings", []);
  bind("reply-settings", []);
})();
