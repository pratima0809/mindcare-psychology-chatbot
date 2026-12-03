const SESSION_KEY = "psychology_chat_session_id";
const AUTO_VOICE_KEY = "psychology_auto_voice";
const VOICE_PREF_KEY = "psychology_voice_name";
const THEME_KEY = "mindcare_theme";

const messagesEl = document.getElementById("chat-messages");
const welcomeCardEl = document.getElementById("welcome-card");
const topicPillsEl = document.getElementById("topic-pills");
const formEl = document.getElementById("chat-form");
const inputEl = document.getElementById("message-input");
const charCountEl = document.getElementById("char-count");
const sendBtn = document.getElementById("send-btn");
const newChatBtn = document.getElementById("new-chat-btn");
const autoVoiceBtn = document.getElementById("auto-voice-btn");
const autoVoiceLabel = document.getElementById("auto-voice-label");
const voiceSelectEl = document.getElementById("voice-select");
const themeToggleBtn = document.getElementById("theme-toggle-btn");
const themeToggleIcon = document.getElementById("theme-toggle-icon");
const themeToggleLabel = document.getElementById("theme-toggle-label");

const helplineModalEl = document.getElementById("helpline-modal");
const helplineTextBoxEl = document.getElementById("helpline-text-box");

let sessionId = sessionStorage.getItem(SESSION_KEY) || "";
let autoVoiceEnabled = localStorage.getItem(AUTO_VOICE_KEY) === "true";
let selectedVoice = localStorage.getItem(VOICE_PREF_KEY) || "en-US-AvaNeural";
let activeSpeakButton = null;
let activeAudio = null;
let speechRunId = 0;
const ttsCache = new Map();
const ttsInflight = new Map();

// ---------------------------------------------------------------------------
// Neural Voice Output (/api/tts -> MP3) with browser fallback
// ---------------------------------------------------------------------------
const speechSupported =
  "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";

const SPEAKER_ICON_SVG = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>`;
const STOP_ICON_SVG = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>`;

function cleanTextForSpeech(rawText) {
  return (rawText || "")
    .replace(/[\p{Extended_Pictographic}\u{FE0E}\u{FE0F}\u{200D}\u{20E3}\u{1F1E6}-\u{1F1FF}]/gu, " ")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/(^|\s)_([^_]+)_/g, "$1$2")
    .replace(/[#>*]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function resetSpeakButton(btn) {
  if (!btn) return;
  btn.classList.remove("speaking");
  btn.innerHTML = `${SPEAKER_ICON_SVG}<span>Listen</span>`;
  btn.setAttribute("aria-label", "Listen to response");
}

function stopSpeech() {
  speechRunId += 1;
  if (activeAudio) {
    activeAudio.onended = null;
    activeAudio.onerror = null;
    activeAudio.onplaying = null;
    activeAudio.pause();
    activeAudio.src = "";
    activeAudio = null;
  }
  if (speechSupported) {
    window.speechSynthesis.cancel();
  }
  if (activeSpeakButton) {
    resetSpeakButton(activeSpeakButton);
    activeSpeakButton = null;
  }
}

function splitIntoSpeechChunks(cleanText, maxChunkLen = 220) {
  const sentences = cleanText.match(/[^.!?]+[.!?]+(?:\s|$)|[^.!?]+$/g) || [cleanText];
  const chunks = [];
  let current = "";
  for (const s of sentences) {
    const trimmed = s.trim();
    if (!trimmed) continue;
    if (current && (current.length + 1 + trimmed.length) > maxChunkLen) {
      chunks.push(current);
      current = trimmed;
    } else {
      current = current ? `${current} ${trimmed}` : trimmed;
    }
  }
  if (current) chunks.push(current);
  return chunks.length ? chunks : [cleanText];
}

function fetchTtsBlobUrl(chunkText, voice) {
  const cacheKey = `${voice}::${chunkText}`;
  if (ttsCache.has(cacheKey)) {
    return Promise.resolve(ttsCache.get(cacheKey));
  }
  if (ttsInflight.has(cacheKey)) {
    return ttsInflight.get(cacheKey);
  }
  const promise = fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: chunkText, voice }),
  })
    .then(async (res) => {
      if (!res.ok) throw new Error(`TTS HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      ttsCache.set(cacheKey, url);
      return url;
    })
    .finally(() => {
      ttsInflight.delete(cacheKey);
    });
  ttsInflight.set(cacheKey, promise);
  return promise;
}

function fallbackBrowserSpeech(cleanText, btn) {
  if (!speechSupported) {
    resetSpeakButton(btn);
    if (activeSpeakButton === btn) activeSpeakButton = null;
    return;
  }
  const utterance = new SpeechSynthesisUtterance(cleanText);
  utterance.rate = 0.98;
  utterance.onend = () => {
    if (activeSpeakButton === btn) {
      resetSpeakButton(btn);
      activeSpeakButton = null;
    }
  };
  utterance.onerror = () => {
    if (activeSpeakButton === btn) {
      resetSpeakButton(btn);
      activeSpeakButton = null;
    }
  };
  window.speechSynthesis.speak(utterance);
}

async function speakResponse(rawText, btn) {
  if (activeSpeakButton === btn) {
    stopSpeech();
    return;
  }

  stopSpeech();
  const clean = cleanTextForSpeech(rawText);
  if (!clean) return;

  const runId = ++speechRunId;
  activeSpeakButton = btn;
  if (btn) {
    btn.classList.add("speaking");
    btn.innerHTML = `${STOP_ICON_SVG}<span>Starting...</span>`;
    btn.setAttribute("aria-label", "Stop voice playback");
  }

  const voice = selectedVoice;
  const chunks = splitIntoSpeechChunks(clean);

  try {
    for (let i = 0; i < chunks.length; i++) {
      if (runId !== speechRunId) return;

      // Prefetch the next chunk in parallel while playing the current one.
      if (i + 1 < chunks.length) {
        fetchTtsBlobUrl(chunks[i + 1], voice).catch(() => {});
      }

      const chunk = chunks[i];
      const cacheKey = `${voice}::${chunk}`;
      const cachedUrl = ttsCache.get(cacheKey);
      const srcUrl =
        cachedUrl ||
        (i === 0 && chunk.length <= 1200
          ? `/api/tts/stream?voice=${encodeURIComponent(voice)}&text=${encodeURIComponent(chunk)}`
          : await fetchTtsBlobUrl(chunk, voice));

      if (runId !== speechRunId) return;

      await new Promise((resolve, reject) => {
        const audio = new Audio(srcUrl);
        activeAudio = audio;
        audio.onplaying = () => {
          if (runId === speechRunId && btn) {
            btn.innerHTML = `${STOP_ICON_SVG}<span>Stop</span>`;
          }
        };
        audio.onended = () => {
          if (activeAudio === audio) activeAudio = null;
          resolve();
        };
        audio.onerror = () => {
          if (activeAudio === audio) activeAudio = null;
          reject(new Error("Audio playback failed"));
        };
        audio.play().catch(reject);
      });
    }

    if (runId === speechRunId && activeSpeakButton === btn) {
      resetSpeakButton(btn);
      activeSpeakButton = null;
    }
  } catch {
    if (runId === speechRunId && activeSpeakButton === btn) {
      if (btn) btn.innerHTML = `${STOP_ICON_SVG}<span>Stop</span>`;
      fallbackBrowserSpeech(clean, btn);
    }
  }
}

function syncAutoVoiceUI() {
  if (voiceSelectEl) {
    voiceSelectEl.value = selectedVoice;
  }
  if (!autoVoiceBtn) return;
  autoVoiceBtn.classList.toggle("active", autoVoiceEnabled);
  autoVoiceBtn.setAttribute("aria-pressed", String(autoVoiceEnabled));
  autoVoiceLabel.textContent = autoVoiceEnabled ? "Voice: On" : "Voice: Off";
}

// ---------------------------------------------------------------------------
// Safe Markdown Formatting & Message Rendering
// ---------------------------------------------------------------------------
function appendInlineFormatted(container, text) {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|(?<=^|\s)_[^_\s][^_]*_(?=$|\s|[.,!?;:]))/g;
  let lastIndex = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      container.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      const strong = document.createElement("strong");
      strong.textContent = token.slice(2, -2);
      container.appendChild(strong);
    } else if (token.startsWith("`") && token.endsWith("`")) {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      container.appendChild(code);
    } else if (token.startsWith("_") && token.endsWith("_")) {
      const em = document.createElement("em");
      em.textContent = token.slice(1, -1);
      container.appendChild(em);
    }
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < text.length) {
    container.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function renderFormattedText(container, rawText) {
  const lines = (rawText || "").split(/\r?\n/);
  let currentList = null;
  let currentListType = null;

  const flushList = () => {
    if (currentList) {
      container.appendChild(currentList);
      currentList = null;
      currentListType = null;
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      flushList();
      continue;
    }
    const orderedMatch = line.match(/^\d+\.\s+(.*)$/);
    const bulletMatch = line.match(/^[-*]\s+(.*)$/);

    if (orderedMatch) {
      if (currentListType !== "ol") {
        flushList();
        currentList = document.createElement("ol");
        currentListType = "ol";
      }
      const li = document.createElement("li");
      appendInlineFormatted(li, orderedMatch[1]);
      currentList.appendChild(li);
    } else if (bulletMatch) {
      if (currentListType !== "ul") {
        flushList();
        currentList = document.createElement("ul");
        currentListType = "ul";
      }
      const li = document.createElement("li");
      appendInlineFormatted(li, bulletMatch[1]);
      currentList.appendChild(li);
    } else {
      flushList();
      const p = document.createElement("p");
      appendInlineFormatted(p, line);
      container.appendChild(p);
    }
  }
  flushList();
}

function createAssistantAvatar() {
  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21s-7-4.35-9-9.5C1.2 6.8 5.2 3 9.2 4.6 10.6 5.2 11.5 6.3 12 7.4c.5-1.1 1.4-2.2 2.8-2.8C18.8 3 22.8 6.8 21 11.5 19 16.65 12 21 12 21z"/></svg>`;
  return avatar;
}

function hideWelcomeIfNeeded() {
  if (welcomeCardEl) {
    welcomeCardEl.style.display = "none";
  }
}

function appendUserMessage(text) {
  hideWelcomeIfNeeded();
  const row = document.createElement("div");
  row.className = "message-row user";

  const col = document.createElement("div");
  col.className = "message-col";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;

  col.appendChild(bubble);
  row.appendChild(col);
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function appendAssistantMessage(payload) {
  hideWelcomeIfNeeded();
  const row = document.createElement("div");
  let variantClass = "";
  if (payload.crisis_triggered) {
    variantClass = "crisis";
  }
  row.className = `message-row assistant ${variantClass}`.trim();

  row.appendChild(createAssistantAvatar());

  const col = document.createElement("div");
  col.className = "message-col";

  const cleanAnswer = payload.fallback_used
    ? (payload.answer || "").replace(
        /^Notice:\s*This response comes from a general AI assistant[^\n]*\n*/i,
        ""
      )
    : payload.answer;

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  renderFormattedText(bubble, cleanAnswer);
  col.appendChild(bubble);

  const metaBar = document.createElement("div");
  metaBar.className = "meta-bar";

  if (payload.crisis_triggered) {
    const badge = document.createElement("span");
    badge.className = "mode-badge badge-crisis";
    badge.textContent = "Support & Crisis Resources";
    metaBar.appendChild(badge);
  } else if (payload.matched_category) {
    const badge = document.createElement("span");
    badge.className = "mode-badge badge-doc";
    badge.textContent = `Verified Guide • ${payload.matched_category}`;
    metaBar.appendChild(badge);
  }

  const speakBtn = document.createElement("button");
  speakBtn.type = "button";
  speakBtn.className = "speak-btn";
  resetSpeakButton(speakBtn);
  speakBtn.addEventListener("click", () => speakResponse(cleanAnswer, speakBtn));
  metaBar.appendChild(speakBtn);

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "copy-btn";
  copyBtn.textContent = "Copy";
  copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(cleanAnswer);
      copyBtn.textContent = "Copied";
      setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1500);
    } catch {
      // Clipboard unavailable
    }
  });
  metaBar.appendChild(copyBtn);
  col.appendChild(metaBar);

  row.appendChild(col);
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return speakBtn;
}

function appendLoadingBubble() {
  hideWelcomeIfNeeded();
  const row = document.createElement("div");
  row.className = "message-row assistant";
  row.appendChild(createAssistantAvatar());
  const col = document.createElement("div");
  col.className = "message-col";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.innerHTML = `<div class="typing-dots" aria-label="Thinking"><span></span><span></span><span></span></div>`;
  col.appendChild(bubble);
  row.appendChild(col);
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return row;
}

async function sendMessage(text) {
  const trimmed = text.trim();
  if (!trimmed) return;

  appendUserMessage(trimmed);
  inputEl.value = "";
  inputEl.style.height = "auto";
  charCountEl.textContent = "0/4000";
  inputEl.disabled = true;
  sendBtn.disabled = true;

  const loadingRow = appendLoadingBubble();

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: trimmed,
        session_id: sessionId || null,
      }),
    });
    if (!res.ok) {
      throw new Error(`Server returned ${res.status}`);
    }
    const data = await res.json();
    if (data.session_id) {
      sessionId = data.session_id;
      sessionStorage.setItem(SESSION_KEY, sessionId);
    }
    loadingRow.remove();
    const speakBtn = appendAssistantMessage(data);
    if (autoVoiceEnabled && speakBtn) {
      speakResponse(data.answer, speakBtn);
    } else if (data.answer) {
      // Pre-warm the opening chunk so clicking Listen starts almost instantly.
      const firstChunk = splitIntoSpeechChunks(cleanTextForSpeech(data.answer))[0];
      if (firstChunk) {
        fetchTtsBlobUrl(firstChunk, selectedVoice).catch(() => {});
      }
    }
  } catch (err) {
    loadingRow.remove();
    appendAssistantMessage({
      answer: `Sorry, I couldn't connect right now (${err.message}). Please try again.`,
      fallback_used: false,
      crisis_triggered: false,
      sources: [],
    });
  } finally {
    inputEl.disabled = false;
    sendBtn.disabled = false;
    inputEl.focus();
  }
}

async function loadPublicInfo() {
  try {
    const res = await fetch("/api/public/info");
    if (!res.ok) return;
    const info = await res.json();

    helplineTextBoxEl.textContent = info.helpline_text || "No helpline configured.";

    if (topicPillsEl) {
      topicPillsEl.innerHTML = "";
      for (const cat of info.categories || []) {
        const pill = document.createElement("button");
        pill.type = "button";
        pill.className = "topic-pill";
        pill.textContent = cat.name;
        pill.addEventListener("click", () => {
          inputEl.value = `I'm dealing with ${cat.name.toLowerCase()} and could use some supportive guidance.`;
          charCountEl.textContent = `${inputEl.value.length}/4000`;
          inputEl.focus();
        });
        topicPillsEl.appendChild(pill);
      }
    }
  } catch {
    // Non-blocking
  }
}

async function restoreHistory() {
  if (!sessionId) return;
  try {
    const res = await fetch(`/api/chat/history/${encodeURIComponent(sessionId)}`);
    if (!res.ok) return;
    const data = await res.json();
    if (Array.isArray(data.exchanges) && data.exchanges.length > 0) {
      for (const item of data.exchanges) {
        appendUserMessage(item.user_message);
        appendAssistantMessage(item);
      }
    }
  } catch {
    // Ignore restore failure
  }
}

function openHelplineModal() {
  helplineModalEl.classList.add("open");
}

document.getElementById("open-helpline-btn").addEventListener("click", openHelplineModal);
document.getElementById("footer-helpline-link").addEventListener("click", openHelplineModal);
document.getElementById("close-helpline-btn").addEventListener("click", () => {
  helplineModalEl.classList.remove("open");
});
helplineModalEl.addEventListener("click", (e) => {
  if (e.target === helplineModalEl) helplineModalEl.classList.remove("open");
});

formEl.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(inputEl.value);
});

inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage(inputEl.value);
  }
});

inputEl.addEventListener("input", () => {
  inputEl.style.height = "auto";
  inputEl.style.height = `${Math.min(inputEl.scrollHeight, 130)}px`;
  charCountEl.textContent = `${inputEl.value.length}/4000`;
});

document.querySelectorAll("[data-prompt]").forEach((el) => {
  el.addEventListener("click", () => {
    sendMessage(el.getAttribute("data-prompt") || "");
  });
});

if (voiceSelectEl) {
  voiceSelectEl.addEventListener("change", () => {
    selectedVoice = voiceSelectEl.value;
    localStorage.setItem(VOICE_PREF_KEY, selectedVoice);
    stopSpeech();
  });
}

if (autoVoiceBtn) {
  autoVoiceBtn.addEventListener("click", () => {
    autoVoiceEnabled = !autoVoiceEnabled;
    localStorage.setItem(AUTO_VOICE_KEY, String(autoVoiceEnabled));
    if (!autoVoiceEnabled) {
      stopSpeech();
    }
    syncAutoVoiceUI();
  });
}

newChatBtn.addEventListener("click", () => {
  stopSpeech();
  sessionId = "";
  sessionStorage.removeItem(SESSION_KEY);
  messagesEl.querySelectorAll(".message-row").forEach((el) => el.remove());
  if (welcomeCardEl) {
    welcomeCardEl.style.display = "block";
  }
  inputEl.focus();
});

window.addEventListener("beforeunload", stopSpeech);

// ---------------------------------------------------------------------------
// Light / Dark Theme Toggle
// ---------------------------------------------------------------------------
const MOON_ICON = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
const SUN_ICON = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>`;

function applyTheme(theme) {
  const active = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", active);
  localStorage.setItem(THEME_KEY, active);
  if (themeToggleIcon && themeToggleLabel) {
    themeToggleIcon.innerHTML = active === "dark" ? SUN_ICON : MOON_ICON;
    themeToggleLabel.textContent = active === "dark" ? "Light" : "Dark";
  }
}

if (themeToggleBtn) {
  themeToggleBtn.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current === "dark" ? "light" : "dark");
  });
}

applyTheme(localStorage.getItem(THEME_KEY) || "light");
syncAutoVoiceUI();
loadPublicInfo();
restoreHistory();
