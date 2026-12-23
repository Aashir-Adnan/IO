// Thin client for the IO service. All calls are relative -> same origin (127.0.0.1).
export function Api(base = "") {
  const b = base.replace(/\/$/, "");
  const j = async (r) => {
    if (r.ok) return r.json();
    let detail = "";
    try { detail = (await r.json()).detail; } catch { /* no body */ }
    const err = new Error(detail ? `${r.status} ${detail}` : `${r.status} ${r.statusText}`);
    err.status = r.status;
    err.detail = typeof detail === "string" ? detail : "";
    err.data = detail && typeof detail === "object" ? detail : null;   // e.g. {candidates}
    throw err;
  };

  const jsonOpts = (method, body) => ({
    method, headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });

  return {
    async health() { return j(await fetch(`${b}/health`)); },
    // Stop the running turn (safe to call twice or after it finished)
    async stop() { return j(await fetch(`${b}/stop`, { method: "POST" })); },
    async voiceHealth() {
      try { return j(await fetch(`${b}/voice/health`)); }
      catch (e) { return { whisper: false, tts: false, voice: "?", reason: String(e) }; }
    },
    async standby() { return j(await fetch(`${b}/standby`)); },
    async sendText({ text, conversationId, confirmToken }) {
      return j(await fetch(`${b}/utterance`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({
          text, source: "text",
          conversation_id: conversationId ?? null,
          confirm_token: confirmToken ?? null,
        }),
      }));
    },
    async sendVoice(wavBlob, { conversationId, speak = true } = {}) {
      const fd = new FormData();
      fd.append("audio", wavBlob, "turn.wav");
      // true: audio in the reply; "stream": the client fetches the speech from /voice/speak
      fd.append("speak", speak === "stream" ? "stream" : speak ? "1" : "0");
      if (conversationId) fd.append("conversation_id", String(conversationId));
      return j(await fetch(`${b}/voice`, { method: "POST", body: fd }));
    },
    async conversation(id, before) {
      const q = new URLSearchParams();
      if (id) q.set("id", id);
      if (before) q.set("before", before);
      return j(await fetch(`${b}/conversation?${q}`));
    },
    async activeConversation() { return j(await fetch(`${b}/conversation/active`)); },
    async conversations() { return j(await fetch(`${b}/conversations`)); },
    async newConversation() { return j(await fetch(`${b}/conversation`, { method: "POST" })); },
    async entity(etype, id) { return j(await fetch(`${b}/entity/${etype}/${id}`)); },
    async deleteEntity(etype, id) {
      return j(await fetch(`${b}/entity/${etype}/${id}`, { method: "DELETE" }));
    },
    async records({ limit = 300, kind, domain } = {}) {
      const q = new URLSearchParams({ limit });
      if (kind) q.set("kind", kind);
      if (domain) q.set("domain", domain);
      return j(await fetch(`${b}/records?${q}`));
    },
    async galaxy() { return j(await fetch(`${b}/galaxy`)); },
    async galaxyTheme(id, theme) {
      return j(await fetch(`${b}/galaxy/theme/${id}`, {
        method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(theme),
      }));
    },
    async galaxyReset(id) { return j(await fetch(`${b}/galaxy/theme/${id}`, { method: "DELETE" })); },
    async collections() { return j(await fetch(`${b}/collections`)); },
    async editRecord(id, patch) {
      return j(await fetch(`${b}/record/${id}`, {
        method: "PATCH", headers: { "content-type": "application/json" },
        body: JSON.stringify(patch),
      }));
    },
    async deleteRecord(id) {
      return j(await fetch(`${b}/record/${id}`, { method: "DELETE" }));
    },

    async files() { return j(await fetch(`${b}/files`)); },
    async registerFile(path) {
      return j(await fetch(`${b}/files`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ path }),
      }));
    },
    async forgetFile(path) {
      return j(await fetch(`${b}/files`, {
        method: "DELETE", headers: { "content-type": "application/json" },
        body: JSON.stringify({ path }),
      }));
    },
    async reindexFiles(path) {
      return j(await fetch(`${b}/files/reindex`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ path: path || null }),
      }));
    },
    async tasks() { return j(await fetch(`${b}/tasks`)); },
    async alerts() { return j(await fetch(`${b}/alerts`)); },
    async widgets() { return j(await fetch(`${b}/widgets`)); },
    async saveWidgets(doc) {
      return j(await fetch(`${b}/widgets`, {
        method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(doc),
      }));
    },
    async uiPrefs() { return j(await fetch(`${b}/ui/prefs`)); },
    // PUT replaces the whole document, so merge the patch into what is saved
    async saveUiPrefs(patch) {
      let cur = {};
      try { cur = await j(await fetch(`${b}/ui/prefs`)); } catch { /* first write */ }
      return j(await fetch(`${b}/ui/prefs`, {
        method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ ...cur, ...patch }),
      }));
    },
    async weatherSearch(q) { return j(await fetch(`${b}/weather/search?q=` + encodeURIComponent(q))); },
    async weather(lat, lon) { return j(await fetch(`${b}/weather?lat=${lat}&lon=${lon}`)); },
    async codingJob(id) { return j(await fetch(`${b}/coding/jobs/${encodeURIComponent(id)}`)); },
    async codingCancel(id) { return j(await fetch(`${b}/coding/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" })); },
    async gmail() { return j(await fetch(`${b}/gmail`)); },
    async gmailConnect() { return j(await fetch(`${b}/gmail/connect`, { method: "POST" })); },
    async gmailDisconnect() { return j(await fetch(`${b}/gmail/disconnect`, { method: "POST" })); },
    async drive() { return j(await fetch(`${b}/drive`)); },
    async driveConnect() { return j(await fetch(`${b}/drive/connect`, { method: "POST" })); },
    async driveDisconnect() { return j(await fetch(`${b}/drive/disconnect`, { method: "POST" })); },
    async mailAttachmentDownload(it) {
      const r = await fetch(`${b}/mail/attachment/download`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ message_id: it.message_id, attachment_id: it.attachment_id, name: it.name }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
      return body;
    },
    async gmailImportant() { return j(await fetch(`${b}/gmail/important`)); },
    async sync() { return j(await fetch(`${b}/sync`)); },
    async syncNow() { return j(await fetch(`${b}/sync/now`, { method: "POST" })); },
    async syncSignIn() { return j(await fetch(`${b}/sync/signin`, { method: "POST" })); },
    async syncSignOut() { return j(await fetch(`${b}/sync/signout`, { method: "POST" })); },
    // Phone pairing (loopback-only on the server).
    async pair() { return j(await fetch(`${b}/pair`)); },
    async pairBind(address) {
      return j(await fetch(`${b}/pair/bind`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ address }),
      }));
    },
    async pairUnbind() { return j(await fetch(`${b}/pair/unbind`, { method: "POST" })); },
    async pairShow(address) {
      return j(await fetch(`${b}/pair/show`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ address }),
      }));
    },
    async pairStatus() { return j(await fetch(`${b}/pair/status`)); },
    async pairHide() { return j(await fetch(`${b}/pair/hide`, { method: "POST" })); },
    async pairRotate() { return j(await fetch(`${b}/pair/rotate`, { method: "POST" })); },
    // Voice studio (Settings → Voice)
    async voiceStudio() { return j(await fetch(`${b}/voice/studio`)); },
    async voiceStudioSave(settings) {
      return j(await fetch(`${b}/voice/studio`, {
        method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ settings }),
      }));
    },
    async kokoroDownload() {
      return j(await fetch(`${b}/voice/studio/kokoro/download`, { method: "POST" }));
    },
    async settingsConfig() { return j(await fetch(`${b}/settings/config`)); },
    async saveSettingsConfig(changes) {
      return j(await fetch(`${b}/settings/config`, {
        method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(changes),
      }));
    },
    async importHelp() { return j(await fetch(`${b}/import/help`)); },
    async imports() { return j(await fetch(`${b}/imports`)); },
    async importUpload(file) {
      const fd = new FormData();
      fd.append("file", file, file.name);
      return j(await fetch(`${b}/import`, { method: "POST", body: fd }));
    },
    async importText(text) {
      return j(await fetch(`${b}/import/text`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }),
      }));
    },
    async importPreview(id) { return j(await fetch(`${b}/import/${id}/preview`)); },
    async importCommit(id, body) {
      return j(await fetch(`${b}/import/${id}/commit`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      }));
    },
    async importCancel(id) { return j(await fetch(`${b}/import/${id}/cancel`, { method: "POST" })); },
    async importResume(id) { return j(await fetch(`${b}/import/${id}/resume`, { method: "POST" })); },
    async importUndo(id) { return j(await fetch(`${b}/import/${id}/undo`, { method: "POST" })); },
    async update(refresh = false) { return j(await fetch(`${b}/update${refresh ? "?refresh=1" : ""}`)); },
    async updateNotice() { return j(await fetch(`${b}/update/notice`)); },
    async applyUpdate() { return j(await fetch(`${b}/update/apply`, { method: "POST" })); },

    // People (offline face library)
    async facesStatus() { return j(await fetch(`${b}/faces/status`)); },
    async facesEnable(enabled) { return j(await fetch(`${b}/faces/enable`, jsonOpts("POST", { enabled }))); },
    async facesPause(paused) { return j(await fetch(`${b}/faces/pause`, jsonOpts("POST", { paused }))); },
    async facesDownload() { return j(await fetch(`${b}/faces/models/download`, { method: "POST" })); },
    async facesFolderAdd(path) { return j(await fetch(`${b}/faces/folders`, jsonOpts("POST", { path }))); },
    async facesFolderRemove(path) { return j(await fetch(`${b}/faces/folders`, jsonOpts("DELETE", { path }))); },
    async facesPeople() { return j(await fetch(`${b}/faces/people`)); },
    async facesCluster(id) { return j(await fetch(`${b}/faces/clusters/${id}`)); },
    async facesName(id, body) { return j(await fetch(`${b}/faces/clusters/${id}/name`, jsonOpts("POST", body))); },
    async facesMerge(id, into) { return j(await fetch(`${b}/faces/clusters/${id}/merge`, jsonOpts("POST", { into }))); },
    async facesHide(id, hidden) { return j(await fetch(`${b}/faces/clusters/${id}/hide`, jsonOpts("POST", { hidden }))); },
    async facesReject(faceId) { return j(await fetch(`${b}/faces/faces/${faceId}/reject`, { method: "POST" })); },
    async facesDeleteAll() { return j(await fetch(`${b}/faces`, jsonOpts("DELETE", { confirm: true }))); },

    async filesStatus() { return j(await fetch(`${b}/files/status`)); },
    async fileContent(path) {
      return j(await fetch(`${b}/files/content?path=` + encodeURIComponent(path)));
    },
    async fileText(path) {
      return j(await fetch(`${b}/files/text?path=` + encodeURIComponent(path)));
    },
    async openFolder({ path, phrase } = {}) {
      return j(await fetch(`${b}/files/open`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ path: path || null, phrase: phrase || null }),
      }));
    },
    async caption(path, text, source = "text") {
      return j(await fetch(`${b}/files/caption`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ path, text, source }),
      }));
    },
    async captionConfirm(pending_token) {
      return j(await fetch(`${b}/files/caption/confirm`, {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ pending_token }),
      }));
    },
    async transcribeAudio(wavBlob) {
      const fd = new FormData();
      fd.append("audio", wavBlob, "speech.wav");
      return j(await fetch(`${b}/voice/transcribe`, { method: "POST", body: fd }));
    },
    async sttMode() {
      try { return j(await fetch(`${b}/voice/stt`)); }
      catch { return { provider: "whisper", streaming: false }; }
    },
    async sttStreamToken() {
      return j(await fetch(`${b}/voice/stream-token`, { method: "POST" }));
    },

    connectWs(onFrame) {
      let ws, closed = false, backoff = 500;
      const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
      const open = () => {
        ws = new WebSocket(url);
        ws.onopen = () => { backoff = 500; onFrame({ type: "_open" }); };
        ws.onmessage = (e) => onFrame(JSON.parse(e.data));
        ws.onclose = () => {
          onFrame({ type: "_close" });
          if (!closed) setTimeout(open, backoff = Math.min(backoff * 2, 8000));
        };
        ws.onerror = () => onFrame({ type: "_error" });
      };
      open();
      return {
        send: (obj) => { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; } return false; },
        close: () => { closed = true; ws && ws.close(); },
      };
    },
  };
}
