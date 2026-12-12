/* Voiceforge 声音调试台：无构建、无外部依赖，同源调用 /v1/* 接口。 */

const state = {
  token: localStorage.getItem('voiceforge.token') || '',
  voices: [],
  edge: [],
  searchQuery: '',
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const esc = (value) =>
  String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

let toastTimer = 0;
function toast(message) {
  const box = $('#toast');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 4200);
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set('Authorization', `Bearer ${state.token}`);
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const data = await response.json();
      message = data?.error?.message || message;
      if (data?.error?.hint) message += `（${data.error.hint}）`;
    } catch (_) {
      /* 不是 JSON 就保留状态码 */
    }
    throw new Error(message);
  }
  return response;
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = label || '处理中…';
    button.disabled = true;
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.disabled = false;
  }
}

function attachAudio(audio, blob, download, filename) {
  if (audio.dataset.url) URL.revokeObjectURL(audio.dataset.url);
  const url = URL.createObjectURL(blob);
  audio.dataset.url = url;
  audio.src = url;
  audio.hidden = false;
  audio.play().catch(() => { /* 浏览器可能拦截自动播放，用户点一下即可 */ });
  if (download) {
    download.href = url;
    download.download = filename || 'audio.wav';
    download.classList.remove('disabled');
  }
}

function headerText(headers, name) {
  const raw = headers.get(name);
  if (!raw) return '';
  try { return decodeURIComponent(raw); } catch (_) { return raw; }
}

/* ---------- 状态与音色 ---------- */

function renderChips(health) {
  const box = $('#chips');
  const backends = health.backends || {};
  const speech = backends.speech || {};
  const chips = [
    { text: `后端 ${ (backends.chain || []).join(' → ') || '未知' }` },
    { text: `音色 ${health.voices ?? 0}`, cls: '' },
    { text: speech.ffmpeg ? 'ffmpeg 可用' : 'ffmpeg 缺失', cls: speech.ffmpeg ? '' : 'warn' },
    { text: backends.edge ? 'Edge TTS 可用' : 'Edge TTS 不可用', cls: backends.edge ? '' : 'warn' },
  ];
  const asr = health.asr || {};
  chips.push({ text: asr.reachable ? 'ASR 在线' : `ASR ${asr.enabled ? '未启动' : '未启用'}`, cls: asr.reachable ? '' : 'muted' });
  box.innerHTML = chips.map((item) => `<span class="chip ${item.cls || ''}">${esc(item.text)}</span>`).join('');
}

async function loadHealth() {
  try {
    const health = await (await api('/health')).json();
    renderChips(health);
    $('#asr-hint').textContent = health.asr?.reachable
      ? `本地识别在线：${health.asr.model}（${health.asr.url}）`
      : `识别服务未在线。启用：py -3.14 -m voiceforge asr enable --yes`;
  } catch (error) {
    $('#chips').innerHTML = `<span class="chip warn">${esc(error.message)}</span>`;
  }
}

function fillVoiceOptions(select, current) {
  const profiles = state.voices.map(
    (voice) => `<option value="${esc(voice.id)}">${esc(voice.name)} · ${esc(voice.kind || 'profile')}</option>`
  );
  const edge = state.edge.map(
    (voice) => `<option value="${esc(voice.id)}">${esc(voice.label)} · edge</option>`
  );
  select.innerHTML =
    '<option value="">默认音色（跟随服务端）</option>' +
    (profiles.length ? `<optgroup label="音色档案">${profiles.join('')}</optgroup>` : '') +
    (edge.length ? `<optgroup label="Edge 内置">${edge.join('')}</optgroup>` : '');
  if (current && Array.from(select.options).some((option) => option.value === current)) {
    select.value = current;
  }
}

function fillConvertOptions(current) {
  const select = $('#convert-voice');
  const usable = state.voices.filter((voice) => voice.kind === 'rvc' || voice.files?.model_pth);
  select.innerHTML =
    '<option value="">选择带 RVC 权重的音色</option>' +
    usable
      .map((voice) => `<option value="${esc(voice.id)}">${esc(voice.name)} · ${esc(voice.kind || 'rvc')}</option>`)
      .join('');
  if (current && Array.from(select.options).some((option) => option.value === current)) {
    select.value = current;
  }
}

function renderVoiceList() {
  const list = $('#voice-list');
  $('#voice-count').textContent = state.voices.length
    ? `共 ${state.voices.length} 个音色档案`
    : '还没有音色档案，可先在上面用参考音频建一个';
  list.innerHTML = state.voices
    .map(
      (voice) => `
      <li>
        <span class="kind">${esc(voice.kind || 'profile')}</span>
        <div class="name">${esc(voice.name)}</div>
        <div class="sub">${esc(voice.character || '无描述')} · ${esc(voice.id)}</div>
        <div class="sub">${voice.ready ? '可用' : '未就绪'}${voice.files?.ref_audio ? ' · 有参考音频' : ''}${voice.files?.model_pth ? ' · 有 RVC 权重' : ''}</div>
      </li>`
    )
    .join('');
}

async function loadVoices() {
  try {
    const [voicesRes, edgeRes] = await Promise.all([
      api('/v1/voices'),
      api('/v1/edge-voices').catch(() => null),
    ]);
    const voices = await voicesRes.json();
    state.voices = voices.data || [];
    if (edgeRes) {
      const edge = await edgeRes.json();
      state.edge = edge.data || [];
    }
    renderVoiceList();
    fillVoiceOptions($('#synth-voice'), $('#synth-voice').value);
    fillConvertOptions($('#convert-voice').value);
  } catch (error) {
    toast(error.message);
  }
}

/* ---------- 语气与情绪参数 ---------- */

const emotionStyles = new Map();

async function loadSpeechOptions() {
  try {
    const [personasRes, emotionsRes] = await Promise.all([
      api('/v1/personas'),
      api('/v1/emotions'),
    ]);
    const personas = (await personasRes.json()).data || [];
    const emotions = (await emotionsRes.json()).data || [];

    const personaSelect = $('#synth-persona');
    const personaCurrent = personaSelect.value;
    personaSelect.innerHTML =
      '<option value="">跟随服务端</option>' +
      personas
        .map((item) => `<option value="${esc(item.key)}">${esc(item.key)} · ${esc(item.label)}</option>`)
        .join('');
    if (personaCurrent) personaSelect.value = personaCurrent;

    emotions.forEach((item) => emotionStyles.set(item.id, item));
    const emotionSelect = $('#synth-emotion');
    const emotionCurrent = emotionSelect.value;
    emotionSelect.innerHTML =
      '<option value="">自动检测</option>' +
      emotions
        .map((item) => `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.label)}</option>`)
        .join('');
    if (emotionCurrent) emotionSelect.value = emotionCurrent;
    renderEmotionMeta();
  } catch (_) {
    /* 读取失败时保留 HTML 里的静态选项 */
  }
}

function renderEmotionMeta() {
  const item = emotionStyles.get($('#synth-emotion').value);
  const box = $('#emotion-meta');
  if (!item) {
    box.innerHTML = '';
    return;
  }
  const sign = item.pitch > 0 ? '+' : '';
  box.innerHTML =
    `<span class="chip muted">情绪参数：语速 ×${item.speed} · 音量 ×${item.gain} · ` +
    `停顿 ×${item.pause} · 音高 ${sign}${item.pitch}</span>`;
}

/* ---------- 合成调试 ---------- */

function bindOutput(input, output, digits = 2) {
  const target = $(output);
  const sync = () => { target.textContent = Number(input.value).toFixed(digits); };
  input.addEventListener('input', sync);
  sync();
}

async function synthesize() {
  const button = $('#synth-go');
  const text = $('#synth-text').value.trim();
  if (!text) return toast('先写一点要朗读的文本');

  const body = {
    input: text,
    response_format: $('#synth-format').value,
    speed: Number($('#synth-speed').value),
    emotion_strength: Number($('#synth-emotion-strength').value),
    oral: Number($('#synth-oral').value),
  };
  const voice = $('#synth-voice').value;
  const persona = $('#synth-persona').value;
  const emotion = $('#synth-emotion').value;
  const changer = $('#synth-changer').value;
  const pitch = Number($('#synth-pitch').value);
  const volume = Number($('#synth-volume').value);
  if (voice) body.voice = voice;
  if (persona) body.persona = persona;
  if (emotion) body.emotion = emotion;
  if (changer) body.voice_changer = changer;
  if (pitch) body.pitch_shift = pitch;
  if (Math.abs(volume - 1) > 0.001) body.volume = volume;

  setBusy(button, true, '合成中…');
  $('#synth-meta').innerHTML = '';
  try {
    const response = await api('/v1/audio/speech', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const blob = await response.blob();
    attachAudio($('#synth-audio'), blob, $('#synth-download'), `voiceforge.${$('#synth-format').value}`);
    const meta = [
      ['后端', headerText(response.headers, 'X-Voiceforge-Backend')],
      ['音色', headerText(response.headers, 'X-Voiceforge-Voice')],
      ['情绪', headerText(response.headers, 'X-Voiceforge-Emotion')],
      ['分句', headerText(response.headers, 'X-Voiceforge-Segments')],
      ['词级时间戳', headerText(response.headers, 'X-Voiceforge-Words')],
      ['说明', headerText(response.headers, 'X-Voiceforge-Note')],
    ].filter(([, value]) => value);
    $('#synth-meta').innerHTML = meta
      .map(([label, value]) => `<span class="chip muted">${esc(label)}：${esc(value)}</span>`)
      .join('');
  } catch (error) {
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 音色克隆 ---------- */

async function cloneSubmit(event) {
  event.preventDefault();
  const button = $('#clone-form button[type="submit"]');
  const name = $('#clone-name').value.trim();
  const file = $('#clone-audio').files[0];
  if (!name) return toast('音色名称必填');
  if (!file) return toast('请选择参考音频');
  if (!$('#clone-consent').checked) return toast('请先确认拥有该声音的使用权');

  const form = new FormData();
  form.append('name', name);
  form.append('character', $('#clone-character').value.trim());
  form.append('ref_text', $('#clone-ref-text').value.trim());
  form.append('consent', 'true');
  form.append('reference', file, file.name);
  const model = $('#clone-pth').files[0];
  if (model) {
    form.append('model', model, model.name);
    form.append('kind', 'rvc');
  } else {
    form.append('kind', 'reference');
  }
  const index = $('#clone-index').files[0];
  if (index) form.append('index', index, index.name);

  const box = $('#clone-result');
  box.className = 'result';
  box.textContent = '正在建立音色档案…';
  setBusy(button, true, '建立中…');
  try {
    const profile = await (await api('/v1/voices/import/upload', { method: 'POST', body: form })).json();
    box.className = 'result ok';
    box.textContent = `已建立音色：${profile.name}（${profile.id}），kind=${profile.kind}`;
    await loadVoices();
    $('#synth-voice').value = profile.id;
    if (profile.kind === 'rvc' || profile.files?.model_pth) $('#convert-voice').value = profile.id;
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
  } finally {
    setBusy(button, false);
  }
}

async function searchVoices() {
  const query = $('#search-q').value.trim();
  if (!query) return toast('输入角色名再检索');
  state.searchQuery = query;
  const list = $('#search-list');
  const box = $('#search-result');
  list.innerHTML = '<li class="sub">检索中…</li>';
  box.textContent = '';
  try {
    const data = await (await api(`/v1/voices/search?q=${encodeURIComponent(query)}`)).json();
    const candidates = data.candidates || [];
    if (!candidates.length) {
      list.innerHTML = '<li class="sub">没有找到候选，可以换关键词或用参考音频克隆。</li>';
      return;
    }
    list.innerHTML = candidates
      .slice(0, 12)
      .map(
        (item, index) => `
        <li>
          <div class="row">
            <div>
              <div class="name">${esc(item.title)}</div>
              <div class="sub">${esc(item.provider)} · 匹配度 ${esc(item.score)} · ${esc(item.detail || '')}</div>
            </div>
            <button class="ghost" type="button" data-candidate="${index}">建档</button>
          </div>
        </li>`
      )
      .join('');
  } catch (error) {
    list.innerHTML = '';
    box.className = 'result err';
    box.textContent = error.message;
  }
}

async function cloneCandidate(index, button) {
  if (!state.searchQuery) return;
  if (!confirm(`确认拥有「${state.searchQuery}」相关声音的使用权，并从候选 ${index + 1} 建档？`)) return;
  const box = $('#search-result');
  setBusy(button, true, '建档中…');
  try {
    const data = await (
      await api('/v1/voices/clone', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: state.searchQuery, candidate: index, accept_rights: true }),
      })
    ).json();
    box.className = 'result ok';
    box.textContent = `已建档：${data.profile.name}（${data.profile.id}）`;
    await loadVoices();
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 音色转换 ---------- */

async function convertSubmit(event) {
  event.preventDefault();
  const button = $('#convert-form button[type="submit"]');
  const file = $('#convert-file').files[0];
  if (!file) return toast('请选择源音频');
  const voice = $('#convert-voice').value;
  if (!voice) return toast('请选择目标音色（需要 RVC 权重）');

  const form = new FormData();
  form.append('file', file, file.name);
  form.append('voice', voice);
  form.append('pitch', $('#convert-pitch').value || '0');
  form.append('indexRate', $('#convert-index-rate').value || '0.75');
  form.append('protect', $('#convert-protect').value || '0.33');

  const box = $('#convert-result');
  box.className = 'result';
  box.textContent = '转换中，首次加载 RVC 模型会慢一些…';
  setBusy(button, true, '转换中…');
  try {
    const response = await api('/convert', { method: 'POST', body: form });
    const blob = await response.blob();
    attachAudio($('#convert-audio'), blob, $('#convert-download'), 'converted.wav');
    box.className = 'result ok';
    box.textContent = `转换完成：${(blob.size / 1024).toFixed(1)} KB，后端 ${headerText(response.headers, 'X-Voiceforge-Backend') || 'rvc'}`;
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message + '（RVC 未启动时：voiceforge services start --name rvc）';
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 语音识别 ---------- */

async function asrSubmit(event) {
  event.preventDefault();
  const button = $('#asr-form button[type="submit"]');
  const file = $('#asr-file').files[0];
  if (!file) return toast('请选择音频文件');

  const form = new FormData();
  form.append('file', file, file.name);
  const language = $('#asr-language').value;
  if (language) form.append('language', language);

  const box = $('#asr-result');
  box.className = 'result';
  box.textContent = '识别中…';
  setBusy(button, true, '识别中…');
  try {
    const data = await (await api('/v1/audio/transcriptions', { method: 'POST', body: form })).json();
    const text = data.text || '';
    $('#asr-text').value = text || '（识别结果为空）';
    box.className = 'result ok';
    box.textContent = `识别完成${data.language ? ` · 语言 ${data.language}` : ''}${data.duration ? ` · ${data.duration}s` : ''}`;
    $('#asr-audio').src = URL.createObjectURL(file);
    $('#asr-audio').hidden = false;
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
    $('#asr-text').value = '';
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 接入 AI 宠物 ---------- */

function copyButton(text, label = '复制配置') {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'ghost';
  button.textContent = label;
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = '已复制';
      setTimeout(() => { button.textContent = label; }, 1500);
    } catch (_) {
      toast('复制失败，请手动选中文本');
    }
  });
  return button;
}

function renderAdapters(payload) {
  const list = $('#pet-list');
  list.innerHTML = '';
  (payload.data || []).forEach((adapter) => {
    const card = document.createElement('article');
    card.className = 'pet-card';

    const header = document.createElement('header');
    const title = document.createElement('h3');
    title.textContent = adapter.name;
    header.appendChild(title);
    header.appendChild(copyButton(JSON.stringify(adapter.config, null, 2)));
    card.appendChild(header);

    const tags = document.createElement('div');
    tags.className = 'tags';
    (adapter.targets || []).forEach((target) => {
      const span = document.createElement('span');
      span.textContent = target;
      tags.appendChild(span);
    });
    card.appendChild(tags);

    const summary = document.createElement('p');
    summary.className = 'hint';
    summary.textContent = adapter.summary || '';
    card.appendChild(summary);

    const config = document.createElement('pre');
    config.className = 'code';
    config.textContent = JSON.stringify(adapter.config, null, 2);
    card.appendChild(config);

    (adapter.modes || []).forEach((mode) => {
      const box = document.createElement('div');
      box.className = 'mode';
      const heading = document.createElement('h4');
      heading.textContent = mode.name;
      box.appendChild(heading);
      const pre = document.createElement('pre');
      pre.className = 'code';
      pre.textContent = mode.example || JSON.stringify(mode.config, null, 2);
      box.appendChild(pre);
      const actions = document.createElement('div');
      actions.className = 'row-actions';
      actions.appendChild(copyButton(mode.example || JSON.stringify(mode.config, null, 2), '复制'));
      box.appendChild(actions);
      card.appendChild(box);
    });

    const endpoints = adapter.endpoints || {};
    const keys = Object.keys(endpoints);
    if (keys.length) {
      const details = document.createElement('details');
      const summaryEl = document.createElement('summary');
      summaryEl.textContent = '接口一览';
      details.appendChild(summaryEl);
      const pre = document.createElement('pre');
      pre.className = 'code';
      pre.textContent = keys
        .map((key) => `${key.padEnd(12)} ${endpoints[key].method} ${endpoints[key].url}`)
        .join('\n');
      details.appendChild(pre);
      card.appendChild(details);
    }

    list.appendChild(card);
  });
}

async function loadAdapters() {
  const list = $('#pet-list');
  list.innerHTML = '<p class="hint">正在读取接入方式…</p>';
  try {
    const data = await (await api('/v1/pet/adapters')).json();
    renderAdapters(data);
  } catch (error) {
    list.innerHTML = `<p class="result err">${esc(error.message)}</p>`;
  }
}

/* ---------- 初始化 ---------- */

function switchTab(name) {
  $$('.tab').forEach((tab) => tab.classList.toggle('active', tab.dataset.tab === name));
  $$('.panel').forEach((panel) => panel.classList.toggle('active', panel.id === `tab-${name}`));
  if (name === 'pet' && !$('#pet-list').dataset.loaded) {
    $('#pet-list').dataset.loaded = '1';
    loadAdapters();
  }
}

function init() {
  const tokenInput = $('#token');
  tokenInput.value = state.token;
  tokenInput.addEventListener('change', () => {
    state.token = tokenInput.value.trim();
    localStorage.setItem('voiceforge.token', state.token);
    loadHealth();
    loadVoices();
    $('#pet-list').dataset.loaded = '';
  });

  $$('.tab').forEach((tab) => tab.addEventListener('click', () => switchTab(tab.dataset.tab)));
  $('#refresh').addEventListener('click', () => { loadHealth(); loadVoices(); });
  $('#voices-reload').addEventListener('click', loadVoices);

  $('#base-url').textContent = `${location.origin}/v1`;

  bindOutput($('#synth-speed'), '#out-speed', 2);
  bindOutput($('#synth-pitch'), '#out-pitch', 0);
  bindOutput($('#synth-volume'), '#out-volume', 2);
  bindOutput($('#synth-emotion-strength'), '#out-emotion', 2);
  bindOutput($('#synth-oral'), '#out-oral', 2);

  $('#synth-go').addEventListener('click', synthesize);
  $('#synth-emotion').addEventListener('change', renderEmotionMeta);
  $('#clone-form').addEventListener('submit', cloneSubmit);
  $('#search-go').addEventListener('click', searchVoices);
  $('#search-q').addEventListener('keydown', (event) => { if (event.key === 'Enter') searchVoices(); });
  $('#search-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-candidate]');
    if (button) cloneCandidate(Number(button.dataset.candidate), button);
  });
  $('#convert-form').addEventListener('submit', convertSubmit);
  $('#asr-form').addEventListener('submit', asrSubmit);
  $('#asr-copy').addEventListener('click', async () => {
    const text = $('#asr-text').value.trim();
    if (!text) return toast('还没有识别结果');
    try { await navigator.clipboard.writeText(text); toast('已复制'); } catch (_) { toast('复制失败'); }
  });
  $('#asr-to-synth').addEventListener('click', () => {
    const text = $('#asr-text').value.trim();
    if (!text) return toast('还没有识别结果');
    $('#synth-text').value = text;
    switchTab('synth');
    toast('已送到合成调试');
  });
  $('#pet-reload').addEventListener('click', loadAdapters);

  api('/v1/voice-changers')
    .then((response) => response.json())
    .then((data) => {
      $('#synth-changer').innerHTML =
        '<option value="">跟随服务端</option>' +
        (data.data || [])
          .map((item) => `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.label)}</option>`)
          .join('');
      if (data.current) $('#synth-changer').value = data.current;
    })
    .catch(() => {});

  loadHealth();
  loadVoices();
  loadSpeechOptions();
}

init();
