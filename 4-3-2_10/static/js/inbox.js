// メール一覧・詳細の表示。値は必ず textContent で入れる(メールの HTML を埋め込まない)。
(() => {
  const $ = (id) => document.getElementById(id);
  const listEl = $("mail-list");
  const titleEl = $("list-title");
  const metaEl = $("list-meta");
  const listErrorEl = $("list-error");
  const listWarningEl = $("list-warning");
  const fetchButton = $("fetch-button");
  const rowTpl = $("tpl-mail-row");
  const sectionTpl = $("tpl-section");
  const messageTpl = $("tpl-message");
  const bulkBar = $("bulk-bar");
  const bulkTrashButton = $("bulk-trash-button");
  const csrfToken = document.querySelector('meta[name="csrf-token"]').content;

  const detail = {
    empty: $("detail-empty"),
    body: $("detail-body"),
    subject: $("detail-subject"),
    link: $("detail-link"),
    labels: $("detail-labels"),
    account: $("detail-account"),
    messages: $("detail-messages"),
    error: $("detail-error"),
    status: $("triage-status"),
    elapsed: $("triage-elapsed"),
    reason: $("triage-reason"),
    deadlines: $("triage-deadlines"),
    client: $("triage-client"),
    statusButtons: $("status-buttons"),
    actionError: $("action-error"),
    trash: $("trash-button"),
  };

  const reply = {
    style: $("reply-style"),
    instruction: $("reply-instruction"),
    generate: $("reply-generate"),
    error: $("reply-error"),
    result: $("reply-result"),
    body: $("reply-body"),
    questionsBox: $("reply-questions-box"),
    questions: $("reply-questions"),
    copy: $("reply-copy"),
    draft: $("reply-draft"),
    meta: $("reply-meta"),
  };

  const STATUS_CLASS = {
    要返信: "status--reply",
    "要確認・対応": "status--action",
    相手の返信待ち: "status--waiting",
    対応済み: "status--done",
    確認のみ: "status--fyi",
    削除候補: "status--delete",
  };

  // 画面を開いている間だけ保持する(リロードで消える)
  const state = {
    threads: [],
    today: null,
    view: new URLSearchParams(location.search).get("view") || "today",
    selectedKey: null,
    threadCache: new Map(),
    statuses: [],
    writable: new Set(),
    replies: new Map(), // スレッドごとの返信文(画面を開いている間だけ保持)
  };

  // スレッド ID はアカウントごとに別なので、アカウントと組み合わせて区別する
  const keyOf = (t) => `${t.account_id}/${t.thread_id}`;

  const dateTimeFormat = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", month: "numeric", day: "numeric",
    weekday: "short", hour: "2-digit", minute: "2-digit",
  });
  const formatDateTime = (iso) => dateTimeFormat.format(new Date(iso));
  const formatDay = (ymd) => {
    const [, m, d] = ymd.split("-").map(Number);
    const w = "日月火水木金土"[new Date(`${ymd}T00:00:00+09:00`).getDay()];
    return `${m}/${d}(${w})`;
  };

  const field = (root, name) => root.querySelector(`[data-field="${name}"]`);

  function showError(el, message) {
    el.textContent = message;
    el.hidden = !message;
  }

  async function getJSON(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `エラーが発生しました(${res.status})`);
    return data;
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `エラーが発生しました(${res.status})`);
    return data;
  }

  const findThread = (key) => state.threads.find((t) => keyOf(t) === key);

  // ---- 判定(設定の日数を使って、画面側で絞り込む) ----

  function flags(t) {
    const { replyDays, waitDays } = SettingsStore.load();
    const tr = t.triage;
    const active = !["対応済み", "削除候補"].includes(tr.status);
    const dates = tr.deadlines.map((d) => d.date);
    return {
      overdue: active && tr.status !== "確認のみ" && dates.some((d) => d < state.today),
      dueToday: active && dates.includes(state.today),
      forgotten: tr.status === "要返信" && tr.elapsed_days >= replyDays,
      waitingLong: tr.status === "相手の返信待ち" && tr.elapsed_days >= waitDays,
    };
  }

  // 一覧に出す期限: これからの期限で一番近いもの。なければ過ぎた期限の最新
  function nearestDeadline(t) {
    const dates = t.triage.deadlines.map((d) => d.date).sort();
    return dates.find((d) => d >= state.today) || dates[dates.length - 1] || null;
  }

  const VIEWS = {
    today: { title: "今日のチェック" },
    all: { title: "すべて", filter: () => true },
    reply: { title: "要返信", filter: (t) => t.triage.status === "要返信" },
    action: { title: "要確認・対応", filter: (t) => t.triage.status === "要確認・対応" },
    waiting: { title: "相手の返信待ち", filter: (t) => t.triage.status === "相手の返信待ち" },
    deadline: { title: "期限あり", filter: (t) => t.triage.deadlines.length > 0 },
    done: { title: "対応済み", filter: (t) => t.triage.status === "対応済み" },
    delete: { title: "削除候補", filter: (t) => t.triage.status === "削除候補" },
    client: { title: "クライアント別" },
  };

  // 今日のチェック: 1 件は 1 つの見出しにだけ出す(上から優先)
  const TODAY_SECTIONS = [
    ["期限超過", (t, f) => f.overdue],
    ["本日期限", (t, f) => f.dueToday],
    ["要返信", (t) => t.triage.status === "要返信"],
    ["要確認・対応", (t) => t.triage.status === "要確認・対応"],
    ["相手の返信待ち", (t) => t.triage.status === "相手の返信待ち"],
    ["削除候補", (t) => t.triage.status === "削除候補"],
  ];

  function groups() {
    if (state.view === "today") {
      const used = new Set();
      return TODAY_SECTIONS.map(([title, test]) => {
        const items = state.threads.filter((t) => !used.has(keyOf(t)) && test(t, flags(t)));
        items.forEach((t) => used.add(keyOf(t)));
        return { title, items };
      });
    }
    if (state.view === "client") {
      const byClient = new Map();
      for (const t of state.threads) {
        if (t.triage.status === "削除候補") continue;
        const name = t.triage.client || "個人・不明";
        if (!byClient.has(name)) byClient.set(name, []);
        byClient.get(name).push(t);
      }
      return [...byClient.entries()]
        .sort(([a], [b]) => (a === "個人・不明") - (b === "個人・不明") || a.localeCompare(b))
        .map(([title, items]) => ({ title, items }));
    }
    const view = VIEWS[state.view] || VIEWS.all;
    return [{ title: null, items: state.threads.filter(view.filter) }];
  }

  // ---- 一覧 ----

  async function fetchThreads() {
    const s = SettingsStore.load();
    const params = new URLSearchParams({
      days: s.days, max: s.maxThreads,
      names: s.myNames, ignore_to: s.ignoreTo, important: s.importantSenders,
    });
    fetchButton.disabled = true;
    fetchButton.textContent = "取得中…";
    showError(listErrorEl, "");
    showError(listWarningEl, "");
    try {
      const data = await getJSON(`/api/threads?${params}`);
      state.threads = data.threads;
      state.today = data.today;
      state.statuses = data.statuses;
      state.writable = new Set(data.writable);
      state.threadCache.clear();
      metaEl.textContent = `${data.accounts.length}アカウント ・ 過去${data.days}日 ・ ${data.threads.length}件 ・ ${formatDateTime(new Date().toISOString())} 取得`;
      showError(listWarningEl, data.errors.map((e) => `${e.account}: ${e.error}`).join("\n"));
      render();
      // 選択中のスレッドがまだあれば詳細を開き直す(なければ閉じる)
      if (state.selectedKey && findThread(state.selectedKey)) selectThread(state.selectedKey);
      else closeDetail();
    } catch (e) {
      metaEl.textContent = "";
      showError(listErrorEl, e.message);
    } finally {
      fetchButton.disabled = false;
      fetchButton.textContent = "再取得";
    }
  }

  function render() {
    renderNav();
    renderList();
  }

  function renderNav() {
    for (const a of document.querySelectorAll(".nav__item[data-view]")) {
      a.classList.toggle("is-active", a.dataset.view === state.view);
    }
    const count = (view) => state.threads.filter(VIEWS[view].filter).length || "";
    for (const view of ["all", "reply", "action", "waiting", "deadline", "done", "delete"]) {
      document.querySelector(`[data-count="${view}"]`).textContent = count(view);
    }
    document.querySelector('[data-count="today"]').textContent = todayTotal() || "";
  }

  function todayTotal() {
    const saved = state.view;
    state.view = "today";
    const total = groups().reduce((n, g) => n + g.items.length, 0);
    state.view = saved;
    return total;
  }

  function renderBulkBar(items) {
    const deletable = state.view === "delete" ? items.filter((t) => state.writable.has(t.account_id)) : [];
    bulkBar.hidden = deletable.length === 0;
    bulkTrashButton.textContent = `表示中の削除候補 ${deletable.length} 件をゴミ箱に移動`;
    bulkTrashButton.onclick = () => trashThreads(deletable);
  }

  function renderList() {
    titleEl.textContent = (VIEWS[state.view] || VIEWS.all).title;
    listEl.replaceChildren();
    const gs = groups();
    let shown = 0;
    for (const g of gs) {
      if (g.title) {
        const node = sectionTpl.content.cloneNode(true);
        field(node, "title").textContent = g.title;
        field(node, "count").textContent = g.items.length;
        listEl.append(node);
      }
      for (const t of g.items) listEl.append(renderRow(t));
      shown += g.items.length;
    }
    renderBulkBar(gs.flatMap((g) => g.items));
    if (shown === 0) {
      const li = document.createElement("li");
      li.className = "list__empty";
      li.textContent = state.view === "today" ? "今日確認が必要なメールはありません" : "該当するメールはありません";
      listEl.append(li);
    }
  }

  function renderRow(t) {
    const node = rowTpl.content.cloneNode(true);
    const button = node.querySelector(".row");
    const last = t.messages[t.messages.length - 1];
    const f = flags(t);

    button.dataset.key = keyOf(t);
    button.classList.toggle("is-unread", t.is_unread);
    button.classList.toggle("is-selected", keyOf(t) === state.selectedKey);

    field(node, "sender").textContent = last.is_from_me
      ? `自分 → ${(last.to[0] || {}).name || ""}`
      : last.sender.name;
    field(node, "count").textContent = t.message_count > 1 ? t.message_count : "";
    field(node, "date").textContent = formatDateTime(t.last_date);
    field(node, "subject").textContent = t.subject;
    field(node, "summary").textContent = last.snippet;

    const status = field(node, "status");
    status.textContent = t.triage.status;
    status.classList.add(STATUS_CLASS[t.triage.status] || "");

    const elapsed = field(node, "elapsed");
    if (["要返信", "相手の返信待ち"].includes(t.triage.status)) {
      elapsed.textContent = t.triage.elapsed_days === 0 ? "今日" : `${t.triage.elapsed_days}日経過`;
      elapsed.classList.toggle("is-alert", f.forgotten || f.waitingLong);
    }

    const deadline = field(node, "deadline");
    const d = nearestDeadline(t);
    if (d) {
      deadline.textContent = `期限 ${formatDay(d)}`;
      deadline.classList.toggle("is-overdue", f.overdue && d < state.today);
      deadline.classList.toggle("is-today", d === state.today);
    }

    field(node, "unread").hidden = !t.is_unread;
    field(node, "labels").textContent = t.labels.join(" ・ ");
    field(node, "account").textContent = t.account_id;

    button.addEventListener("click", () => selectThread(keyOf(t)));
    return node;
  }

  // ---- 詳細 ----

  async function selectThread(key) {
    state.selectedKey = key;
    for (const row of listEl.querySelectorAll(".row")) {
      row.classList.toggle("is-selected", row.dataset.key === key);
    }
    const summary = findThread(key);
    detail.empty.hidden = true;
    detail.body.hidden = false;
    detail.subject.textContent = summary.subject;
    detail.link.href = summary.link;
    detail.labels.textContent = summary.labels.join(" ・ ");
    detail.account.textContent = summary.account_id;
    renderTriage(summary.triage);
    renderActions(summary);
    renderReply(summary);
    detail.messages.replaceChildren();
    showError(detail.error, "");

    try {
      let thread = state.threadCache.get(key);
      if (!thread) {
        detail.messages.textContent = "読み込み中…";
        const url = `/api/threads/${encodeURIComponent(summary.account_id)}/${encodeURIComponent(summary.thread_id)}`;
        thread = (await getJSON(url)).thread;
        state.threadCache.set(key, thread);
      }
      if (state.selectedKey === key) renderMessages(thread);
    } catch (e) {
      detail.messages.replaceChildren();
      showError(detail.error, e.message);
    }
  }

  function renderTriage(tr) {
    detail.status.textContent = tr.status;
    detail.status.className = `status ${STATUS_CLASS[tr.status] || ""}`;
    detail.elapsed.textContent = ["要返信", "相手の返信待ち"].includes(tr.status)
      ? `最後のメールから ${tr.elapsed_days} 日`
      : "";
    detail.reason.textContent = tr.reason;
    detail.deadlines.replaceChildren();
    if (tr.deadlines.length === 0) {
      detail.deadlines.textContent = "見つかりませんでした";
    }
    for (const d of tr.deadlines) {
      const li = document.createElement("li");
      const strong = document.createElement("strong");
      strong.textContent = formatDay(d.date);
      const quote = document.createElement("span");
      quote.className = "deadlines__text";
      quote.textContent = `「${d.text}」`;
      li.append(strong, quote);
      detail.deadlines.append(li);
    }
    detail.client.textContent = tr.client || "判定できません(個人のメールアドレスなど)";
  }

  function closeDetail() {
    state.selectedKey = null;
    detail.empty.hidden = false;
    detail.body.hidden = true;
  }

  // ---- 対応状況の変更・ゴミ箱 ----

  function renderActions(t) {
    const writable = state.writable.has(t.account_id);
    showError(detail.actionError, writable ? "" : "このアカウントは権限の追加が必要です(設定画面の「権限を追加」から)。");
    detail.trash.disabled = !writable;
    detail.trash.onclick = () => trashThreads([t]);
    detail.statusButtons.replaceChildren();
    const options = [...state.statuses.map((s) => [s, s])];
    if (t.triage.manual) options.push([null, "自動判定に戻す"]);
    for (const [status, label] of options) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "button";
      b.textContent = label;
      b.disabled = !writable;
      b.classList.toggle("is-current", t.triage.manual && status === t.triage.status);
      b.addEventListener("click", () => changeStatus(t, status, b));
      detail.statusButtons.append(b);
    }
  }

  async function changeStatus(t, status, button) {
    for (const b of detail.statusButtons.querySelectorAll("button")) b.disabled = true;
    button.textContent = "変更中…";
    showError(detail.actionError, "");
    try {
      const url = `/api/threads/${encodeURIComponent(t.account_id)}/${encodeURIComponent(t.thread_id)}/status`;
      await postJSON(url, { status });
      await fetchThreads(); // 変更したスレッドだけ読み込み直される
    } catch (e) {
      showError(detail.actionError, e.message);
      renderActions(t);
    }
  }

  async function trashThreads(targets) {
    if (targets.length === 0) return;
    const mine = targets.filter((t) => t.messages.some((m) => m.is_from_me)).length;
    const what = targets.length === 1 ? `「${targets[0].subject}」(${targets[0].message_count}通)` : `${targets.length} 件のスレッド`;
    let message = `${what}をゴミ箱に移動します。\nGmail のゴミ箱から 30 日以内なら元に戻せます。`;
    if (mine) message += `\n\n注意: 自分が送ったメールを含むスレッドが ${mine} 件あります。`;
    if (!confirm(message)) return;

    showError(listErrorEl, "");
    try {
      const { results } = await postJSON("/api/trash", {
        threads: targets.map((t) => ({ account: t.account_id, thread_id: t.thread_id })),
      });
      const done = new Set(results.filter((r) => r.ok).map((r) => `${r.account}/${r.thread_id}`));
      state.threads = state.threads.filter((t) => !done.has(keyOf(t)));
      if (state.selectedKey && done.has(state.selectedKey)) closeDetail();
      render();
      const failed = results.filter((r) => !r.ok);
      if (failed.length) showError(listErrorEl, `${failed.length} 件は移動できませんでした: ${failed[0].error}`);
    } catch (e) {
      showError(listErrorEl, e.message);
    }
  }

  // ---- 返信文(AI) ----

  function renderReply(t) {
    const saved = state.replies.get(keyOf(t));
    reply.style.value = saved?.style || SettingsStore.load().replyStyle || "polite";
    reply.instruction.value = saved?.instruction || "";
    showError(reply.error, "");
    reply.result.hidden = !saved;
    reply.generate.textContent = saved ? "作り直す" : "返信文を作成";
    reply.generate.disabled = false;
    reply.generate.onclick = () => generateReply(t);
    reply.copy.onclick = copyReply;
    reply.draft.onclick = () => saveDraft(t);
    reply.draft.disabled = !state.writable.has(t.account_id);
    reply.draft.textContent = "Gmail の下書きに保存";
    if (!saved) return;
    reply.body.value = saved.body;
    reply.questions.replaceChildren(
      ...saved.questions.map((q) => Object.assign(document.createElement("li"), { textContent: q }))
    );
    reply.questionsBox.hidden = saved.questions.length === 0;
    reply.meta.textContent = saved.meta || "";
  }

  async function generateReply(t) {
    const key = keyOf(t);
    const s = SettingsStore.load();
    reply.generate.disabled = true;
    reply.generate.textContent = "作成中…";
    showError(reply.error, "");
    try {
      const url = `/api/threads/${encodeURIComponent(t.account_id)}/${encodeURIComponent(t.thread_id)}/reply`;
      const data = await postJSON(url, {
        style: reply.style.value,
        custom_style: s.customStyle,
        instruction: reply.instruction.value,
        signature: s.signature,
        names: s.myNames,
      });
      state.replies.set(key, {
        style: reply.style.value,
        instruction: reply.instruction.value,
        body: data.body,
        questions: data.questions,
        meta: `${data.model} ・ 入力 ${data.tokens.input} / 出力 ${data.tokens.output} トークン`,
      });
    } catch (e) {
      showError(reply.error, e.message);
    }
    if (state.selectedKey === key) renderReply(t);
  }

  // 編集した内容を覚えておく(他のメールを開いて戻っても消えない)
  reply.body.addEventListener("input", () => {
    const saved = state.replies.get(state.selectedKey);
    if (saved) saved.body = reply.body.value;
  });

  async function copyReply() {
    await navigator.clipboard.writeText(reply.body.value);
    reply.copy.textContent = "コピーしました";
    setTimeout(() => (reply.copy.textContent = "コピー"), 1500);
  }

  async function saveDraft(t) {
    reply.draft.disabled = true;
    reply.draft.textContent = "保存中…";
    showError(reply.error, "");
    try {
      const url = `/api/threads/${encodeURIComponent(t.account_id)}/${encodeURIComponent(t.thread_id)}/draft`;
      const data = await postJSON(url, { body: reply.body.value });
      reply.draft.textContent = "下書きに保存しました";
      reply.meta.textContent = `宛先: ${data.to.join(", ")} ・ Gmail で確認して送信してください`;
    } catch (e) {
      showError(reply.error, e.message);
      reply.draft.textContent = "Gmail の下書きに保存";
      reply.draft.disabled = false;
    }
  }

  function renderMessages(thread) {
    detail.messages.replaceChildren();
    thread.messages.forEach((m, i) => {
      const node = messageTpl.content.cloneNode(true);
      // 最新のメッセージだけ開いておく
      node.querySelector("details").open = i === thread.messages.length - 1;
      field(node, "from").textContent = `${m.sender.name} <${m.sender.email}>`;
      field(node, "me").hidden = !m.is_from_me;
      field(node, "date").textContent = formatDateTime(m.date);
      const to = m.to.map((a) => a.name).join(", ");
      const cc = m.cc.map((a) => a.name).join(", ");
      field(node, "to").textContent = `宛先: ${to}${cc ? ` / CC: ${cc}` : ""}`;
      field(node, "body").textContent = m.body_text || m.snippet;
      field(node, "attachments").textContent = m.attachments.length
        ? `添付: ${m.attachments.join(", ")}`
        : "";
      detail.messages.append(node);
    });
  }

  // ---- 操作 ----

  // ナビの切り替えはページを読み直さない(取得済みの一覧をそのまま使う)
  for (const a of document.querySelectorAll(".nav__item[data-view]")) {
    a.addEventListener("click", (event) => {
      event.preventDefault();
      state.view = a.dataset.view;
      history.replaceState(null, "", `?view=${state.view}`);
      render();
    });
  }

  fetchButton.addEventListener("click", fetchThreads);
  fetchThreads(); // 開いたときに自動で取得する(変化のあったメールだけ読み込む)
})();
