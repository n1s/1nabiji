/* Voice layer for /chat (app/voice/VOICE.md §4).
 *
 * Text stays the spine: mic -> Scribe STT (committed transcripts) -> POST
 * /api/chat (the existing text endpoint) -> reply text -> POST /api/voice/tts
 * -> <audio>. Voice never bypasses policy; on any failure we degrade to
 * typed-only chat silently (VOICE.md §2.6).
 *
 * Loaded from chat.html only when the server says voice is enabled.
 * No bundler: plain ES module, vendor-free. The Scribe WebSocket is opened
 * directly by the browser using a 15-minute single-use token from
 * /api/voice/stt-token — the API key never reaches this file.
 */

const TTS_URL = "/api/voice/tts";
const SCRIBE_TOKEN_URL = "/api/voice/stt-token";
const SCRIBE_WS_BASE = "wss://api.elevenlabs.io/v1/speech-to-text/realtime";
const SCRIBE_MODEL = window.ELEVENLABS_STT_MODEL || "scribe_v3_live";

const STATE = { idle: 0, listening: 1, thinking: 2, speaking: 3 };

class VoiceButton {
  constructor(chat) {
    this.chat = chat; // ChatUI instance (posts messages, renders log)
    this.state = STATE.idle;
    this.ws = null;
    this.audio = new Audio();
    this.audio.onended = () => this.set(STATE.listening); // auto-resume (AC §2)
    this.el = document.getElementById("mic-btn");
    if (!this.el) return;
    this.el.hidden = false;
    this.el.addEventListener("click", () => this.onClick());
    this.set(STATE.idle);
  }

  set(state) {
    this.state = state;
    const labels = {
      [STATE.idle]: "🎙 ისაუბრე",
      [STATE.listening]: "⏹ გაჩერება",
      [STATE.thinking]: "…",
      [STATE.speaking]: "⏹ გაჩერება",
    };
    this.el.textContent = labels[state];
    this.el.dataset.state = Object.keys(STATE)[state];
  }

  async onClick() {
    if (this.state === STATE.idle) {
      await this.start();
    } else {
      // Click while busy = stop everything (poor-man's barge-in).
      this.audio.pause();
      this.closeWs();
      this.set(STATE.idle);
    }
  }

  async start() {
    try {
      const token = await this.fetchToken();
      if (!token) {
        console.warn("voice: no token, staying text-only");
        return;
      }
      await this.openScribe(token);
      this.set(STATE.listening);
    } catch (err) {
      console.warn("voice: start failed, text-only", err);
      this.set(STATE.idle);
    }
  }

  async fetchToken() {
    const resp = await fetch(SCRIBE_TOKEN_URL);
    const data = await resp.json();
    return data.token || null; // {error: ...} -> null -> degrade
  }

  openScribe(token) {
    return new Promise((resolve, reject) => {
      const url = `${SCRIBE_WS_BASE}?model_id=${SCRIBE_MODEL}&token=${encodeURIComponent(token)}`;
      const ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      this._stream = null;
      ws.onerror = () => reject(new Error("scribe ws error"));
      ws.onopen = async () => {
        try {
          await this.pipeMic(ws);
          resolve();
        } catch (err) { reject(err); }
      };
      ws.onmessage = (ev) => this.onScribeMessage(ev);
    });
  }

  async pipeMic(ws) {
    // 16kHz mono PCM from the mic, chunked, base64-wrapped per protocol.
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    this._stream = stream;
    const ctx = new AudioContext({ sampleRate: 16000 });
    this._ctx = ctx;
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    src.connect(proc);
    proc.connect(ctx.destination);
    proc.onaudioprocess = (ev) => {
      if (ws.readyState !== WebSocket.OPEN) return;
      const pcm = floatTo16(ev.inputBuffer.getChannelData(0));
      ws.send(JSON.stringify({
        message_type: "input_audio_chunk",
        audio_base_64: base64FromBytes(pcm),
        commit: false,
        sample_rate: 16000,
      }));
    };
    this._proc = proc;
  }

  stopMic() {
    if (this._proc) { this._proc.disconnect(); this._proc = null; }
    if (this._stream) { this._stream.getTracks().forEach(t => t.stop()); this._stream = null; }
    if (this._ctx) { this._ctx.close(); this._ctx = null; }
  }

  closeWs() {
    if (this.ws) {
      try { this.ws.close(); } catch { /* already closed */ }
      this.ws = null;
    }
    this.stopMic();
  }

  onScribeMessage(ev) {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }

    // Verified protocol (2026-12-05): message_type committed_transcript /
    // partial_transcript. Committed only drives actions (AC §1).
    if (msg.message_type === "committed_transcript") {
      this.handleCommitted(msg.text);
    } else if (msg.message_type === "partial_transcript" && msg.text) {
      this.chat.showPartial(msg.text);
    }
  }

  async handleCommitted(text) {
    const said = (text || "").trim();
    if (!said) return;
    this.closeWs();
    this.chat.commitPartial(said); // render as a normal user message
    this.set(STATE.thinking);

    try {
      const reply = await this.chat.sendUserMessage(said); // existing text path
      await this.speak(reply);
    } catch (err) {
      console.warn("voice: chat failed", err);
      this.set(STATE.idle);
    }
  }

  async speak(text) {
    if (!text) { this.set(STATE.idle); return; }
    this.set(STATE.speaking);
    try {
      const resp = await fetch(TTS_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language: document.documentElement.lang || "ka" }),
      });
      if (!resp.ok || !resp.headers.get("content-type")?.includes("audio")) {
        throw new Error(`tts ${resp.status}`);
      }
      const blob = await resp.blob(); // no disk, no persistence (C §5)
      this.audio.src = URL.createObjectURL(blob);
      await this.audio.play();
    } catch (err) {
      console.warn("voice: tts failed, reply shown as text only", err);
      this.set(STATE.idle);
    }
  }
}

window.VoiceButton = VoiceButton;

// --- helpers (module scope) ---
function floatTo16(floats) {
  const out = new Int16Array(floats.length);
  for (let i = 0; i < floats.length; i++) {
    const s = Math.max(-1, Math.min(1, floats[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}
function base64FromBytes(int16arr) {
  const bytes = new Uint8Array(int16arr.buffer);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}
